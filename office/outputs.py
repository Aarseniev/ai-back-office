"""Where approved documents go: Excel, CSV, QuickBooks files, Google Sheets. And the Telegram alert."""

import csv
import io
import logging
import re
import zipfile
from collections.abc import Iterable
from datetime import date
from typing import Any

import httpx2 as httpx
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from . import config, db, google, store
from .checks import day, money
from .templates import KINDS

log = logging.getLogger("office")
TABS = {"invoice": "Invoices", "receipt": "Receipts", "cv": "Candidates", "statement": "Bank"}
Row = list[Any]


def table(kind: str, docs: Iterable[dict[str, Any]]) -> tuple[list[str], list[Row]]:
    """One row for each document. Bank statements: one row for each transaction."""
    k = KINDS[kind]
    shown = [f for f in k.fields if not f.hidden]

    def cell(f: Any, v: str) -> Any:
        if f.type in ("money", "number"):
            n = money(v)
            return None if n is None else float(n)
        return day(v) or v if f.type == "date" else v

    if kind == "statement":
        head = ["No.", "Bank", "Account", "Currency", *[f.label for f in k.lines]]
        return head, [[d["id"], d["fields"]["bank"], d["fields"]["account"], d["fields"]["currency"], *[cell(f, r.get(f.name, "")) for f in k.lines]] for d in docs for r in d["fields"]["lines"]]
    tail = "Work history" if kind == "cv" else "Items"
    lines = lambda d: "; ".join(line_text(kind, r) for r in d["fields"]["lines"])  # noqa: E731
    return ["No.", *[f.label for f in shown], tail], [[d["id"], *[cell(f, d["fields"].get(f.name, "")) for f in shown], lines(d)] for d in docs]


def line_text(kind: str, r: dict[str, str]) -> str:
    if kind == "cv":
        return f"{r['role']}, {r['company']} ({r['start']} to {r['end']})"
    q = r.get("quantity", "")
    return (f"{q} x " if q not in ("", "1") else "") + r["description"]


def safe(v: Any) -> Any:
    """Excel runs text that starts like a formula. A document from outside must not be able to do that."""
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    return v


def to_csv(head: list[str], rows: list[Row]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(head)
    w.writerows([["" if v is None else f"{v:.2f}" if isinstance(v, float) else safe(v) for v in r] for r in rows])
    return out.getvalue().encode("utf-8-sig")


def to_excel(tabs: list[tuple[str, list[str], list[Row]]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for title, head, rows in tabs:
        s = book.create_sheet(title)
        s.append(head)
        for r in rows:
            s.append([safe(v) for v in r])
        for c in s[1]:
            c.font = Font(bold=True)
        s.freeze_panes = "A2"
        s.auto_filter.ref = s.dimensions
        for i, name in enumerate(head, 1):
            values = [r[i - 1] for r in rows]
            s.column_dimensions[get_column_letter(i)].width = min(max([len(name), *[10 if isinstance(v, date) else len(str(v or "")) for v in values]]) + 2, 60)
            for c in s[get_column_letter(i)][1:]:
                if isinstance(c.value, float):
                    c.number_format = "#,##0.00"
                elif isinstance(c.value, date):
                    c.number_format = "yyyy-mm-dd"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def account(category: str) -> str:
    return config.CATEGORIES.get(category, config.CATEGORIES["Other"])["account"]


def day_for(currency: str, v: str) -> str:
    d = day(v)
    return "" if not d else f"{d:%m/%d/%Y}" if currency == "USD" else f"{d:%d/%m/%Y}"


def quickbooks_bills(docs: list[dict[str, Any]]) -> list[tuple[str, bytes]]:
    """For Import data > Bills. QuickBooks takes at most 100 bills in one file and needs one currency. Credit notes cannot be imported as bills."""
    head = ["Bill no.", "Supplier", "Bill Date", "Due Date", "Account", "Line Description", "Line Amount", "Line Tax Amount", "Currency"]
    by_currency: dict[str, list[Row]] = {}
    for d in docs:
        f = d["fields"]
        total, tax, cur = money(f["total"]) or 0, money(f["tax"]) or 0, f["currency"]
        if total <= 0:
            continue
        # In the US sales tax is part of the cost. Elsewhere it is claimed back, so it stands alone.
        net, apart = (total, None) if cur == "USD" else (total - tax, float(tax))
        about = "; ".join(r["description"] for r in f["lines"])[:200]
        by_currency.setdefault(cur, []).append([f["number"], f["supplier"], day_for(cur, f["date"]), day_for(cur, f["due_date"] or f["date"]), account(f["category"]), about, float(net), apart, cur])
    out = []
    for cur, rows in by_currency.items():
        for i in range(0, len(rows), 100):
            out.append((f"quickbooks-bills-{cur}" + (f"-{i // 100 + 1}" if len(rows) > 100 else "") + ".csv", to_csv(head, rows[i:i + 100])))
    return out


def quickbooks_bank(docs: list[dict[str, Any]]) -> list[tuple[str, bytes]]:
    """For Bank transactions > Upload from file. Three columns, one file for each statement."""
    out = []
    for d in docs:
        f = d["fields"]
        rows: list[Row] = [[day_for(f["currency"], r["date"]), re.sub(r"[^\w\s./-]", " ", r["description"]).strip(), float(money(r["amount"]) or 0)] for r in f["lines"]]
        out.append((f"quickbooks-bank-{re.sub(r'[^0-9A-Za-z]', '', f['account'])[-4:] or d['id']}-{f['end'] or d['id']}.csv", to_csv(["Date", "Description", "Amount"], rows)))
    return out


def export(user: dict[str, Any], what: str, start: str = "", end: str = "", one: int = 0) -> tuple[str, bytes, int]:
    """File name, content, number of documents."""
    where, args = store.may_see(user)
    kinds = {"excel": list(KINDS), "bills": ["invoice"], "bank": ["statement"]}.get(what) or [k for k in KINDS if k == what]
    if not kinds:
        raise store.Refused("There is no such file.")
    if one:
        where, args = where + " and id = %s", [*args, one]
    docs = db.rows(f"select id, kind, fields from office.documents where {where} and status = 'done' and kind = any(%s) order by coalesce(fields->>'date', fields->>'end', ''), id", (*args, kinds))
    a, b = day(start), day(end)
    key = lambda d: day(d["fields"].get("date") or d["fields"].get("end"))  # noqa: E731
    docs = [d for d in docs if d["kind"] == "cv" or not (k := key(d)) or ((not a or k >= a) and (not b or k <= b))]
    if what == "excel":
        tabs = [(TABS[k], *table(k, [d for d in docs if d["kind"] == k])) for k in KINDS if user["sees"] in ("all", KINDS[k].group)]
        return "documents.xlsx", to_excel(tabs), len(docs)
    if what in KINDS:
        return f"{TABS[what].lower()}.csv", to_csv(*table(what, docs)), len(docs)
    made = quickbooks_bills(docs) if what == "bills" else quickbooks_bank(docs)
    if len(made) == 1:
        return *made[0], len(docs)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in dict(made).items():
            z.writestr(name, data)
    return f"quickbooks-{what}.zip", out.getvalue(), len(docs)


# Google Sheets

def send_to_sheet() -> None:
    """Sends approved documents. RAW: Google never runs the text as a formula. Looks for the number in column A first, so a repeated or corrected document never makes a second row."""
    for d in db.rows("select id, kind, fields, version, sheet_tries from office.documents where sheet_state = 'waiting' and workspace = 'main' and status = 'done' and next_try <= now() order by id limit 50"):
        try:
            tab = TABS[d["kind"]]
            head, rows = table(d["kind"], [d])
            rows = [[v.isoformat() if isinstance(v, date) else "" if v is None else v for v in r] for r in rows]
            have = [str((r or [""])[0]) for r in google.sheet("GET", f"{tab}!A:A").get("values", [])]
            last = get_column_letter(len(head))
            if not have:
                google.sheet("PUT", f"{tab}!A1", {"values": [head]}, valueInputOption="RAW")
            places = [i + 1 for i, v in enumerate(have) if v == str(d["id"])]
            for i, r in enumerate(rows[:len(places)]):
                google.sheet("PUT", f"{tab}!A{places[i]}:{last}{places[i]}", {"values": [r]}, valueInputOption="RAW")
            if rows[len(places):]:
                google.sheet("POST", f"{tab}!A1", {"values": rows[len(places):]}, valueInputOption="RAW", insertDataOption="INSERT_ROWS")
            for p in places[len(rows):]:  # rows that were removed in a correction
                google.sheet("PUT", f"{tab}!A{p}:{last}{p}", {"values": [[d["id"], "removed", *[""] * (len(head) - 2)]]}, valueInputOption="RAW")
        except google.GoogleError as e:
            store.health("sheets", False, str(e))
            db.rows("update office.documents set sheet_tries = sheet_tries + 1, next_try = now() + least(power(2, sheet_tries), 60) * interval '1 minute' where id = %s", (d["id"],))
            return
        # Changed while it was sent? Then it stays in line and goes again.
        db.rows("update office.documents set sheet_state = 'sent' where id = %s and version = %s", (d["id"], d["version"]))
        store.health("sheets", True)


# Telegram

def alert() -> None:
    """One message for everything new, so ten letters do not make the phone ring ten times."""
    docs = db.rows("""select id, name, status, kind, note, fields->>'supplier' as supplier, fields->>'total' as total, fields->>'currency' as currency from office.documents
        where workspace = 'main' and not alerted and status in ('review', 'failed') order by id limit 200""")
    broken = db.rows("select name, message from office.health where not ok and not alerted and name <> 'telegram'")
    if not docs and not broken:
        return
    lines = []
    if docs:
        lines.append(f"{len(docs)} {'document needs' if len(docs) == 1 else 'documents need'} a look:")
    for d in docs[:8]:
        # Names of candidates stay out of the chat
        title = "A CV" if d["kind"] == "cv" else " ".join(filter(None, [d["supplier"] or d["name"], d["total"], d["currency"]]))
        lines.append(f"{title}" + (f". {d['note']}" if d["note"] else "") + f"\n{config.PUBLIC_URL}/#/doc/{d['id']}")
    if len(docs) > 8:
        lines.append(f"and {len(docs) - 8} more: {config.PUBLIC_URL}/")
    lines += [f"Problem with {b['name']}: {b['message']}" for b in broken]
    try:
        r = httpx.post(f"{config.TELEGRAM_API}/bot{config.TELEGRAM_TOKEN}/sendMessage", timeout=15,
                       json={"chat_id": config.TELEGRAM_CHAT, "text": "\n\n".join(lines)[:4000], "link_preview_options": {"is_disabled": True}})
        ok = r.status_code == 200
    except httpx.HTTPError:
        ok = False
    if not ok:  # never log the address, it contains the token
        store.health("telegram", False, "Telegram did not take the message. Check the token and the chat number.")
        return
    store.health("telegram", True)
    db.rows("update office.documents set alerted = true where id = any(%s)", ([d["id"] for d in docs],))
    db.rows("update office.health set alerted = true where name = any(%s)", ([b["name"] for b in broken],))
