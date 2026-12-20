"""Checks that do not use AI: dates, sums, missing values, and whether a value is really printed in the document.
A field is "sure" only if nothing here speaks against it. Everything else goes to a person, with the reason in plain words."""

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from .files import tight
from .templates import KINDS

CENT = Decimal("0.02")
Doc = dict[str, Any]


def money(text: Any) -> Decimal | None:
    """Reads 1,234.50 and 1.234,50 and (12.00) and 12.00-"""
    s = re.sub(r"[^\d.,()\-−]", "", str(text or "")).replace("−", "-")
    if not re.search(r"\d", s):
        return None
    minus = "-" in s or s.startswith("(")
    s = re.sub(r"[()\-]", "", s).strip(".,")
    cut = max(s.rfind("."), s.rfind(","))
    if cut >= 0:
        tail, mark = s[cut + 1:], s[cut]
        thousands = len(tail) == 3 and (s.count(mark) > 1 or mark == ",")
        s = re.sub(r"[.,]", "", s) if thousands else re.sub(r"[.,]", "", s[:cut]) + "." + tail
    try:
        return -Decimal(s) if minus else Decimal(s)
    except InvalidOperation:
        return None


def day(text: Any) -> date | None:
    try:
        return date.fromisoformat(str(text or "").strip())
    except ValueError:
        return None


def clean(kind: str, raw: Doc) -> Doc:
    """Brings the values into one form. Never changes what they mean."""
    k = KINDS[kind]

    def value(f: Any, v: Any) -> str:
        v = re.sub(r"\s+", " ", str(v or "")).strip()[:400 if f.type != "list" else 2000]
        if v.lower() in ("null", "none", "n/a", "-"):
            return ""
        if f.type in ("money", "number") and v:
            n = money(v)
            return v if n is None else (f"{n:.2f}" if f.type == "money" and n == round(n, 2) else f"{n.normalize():f}")
        return v.upper() if f.name == "currency" else v

    out: Doc = {f.name: value(f, raw.get(f.name)) for f in k.fields}
    rows = raw.get("lines") if isinstance(raw.get("lines"), list) else []
    out["lines"] = [r for r in ({f.name: value(f, row.get(f.name)) for f in k.lines} for row in rows[:1000] if isinstance(row, dict)) if any(r.values())]
    if kind == "invoice" and not out["due_date"] and out["terms_days"].isdigit() and int(out["terms_days"]) <= 365 and (d := day(out["date"])):
        out["due_date"] = str(d + timedelta(days=int(out["terms_days"])))
    return out


class Issues(dict[str, list[str]]):
    def add(self, name: str, why: str) -> None:
        if why not in self.setdefault(name, []):
            self[name].append(why)


def check(kind: str, doc: Doc, today: date | None = None) -> Issues:
    """The checks that also run while a person edits the form."""
    k, out, today = KINDS[kind], Issues(), today or date.today()
    for f in k.fields:
        v = doc.get(f.name, "")
        if not v:
            if f.required:
                out.add(f.name, "Missing.")
        elif f.type == "money" and money(v) is None:
            out.add(f.name, "This is not a number.")
        elif f.type == "date" and day(v) is None:
            out.add(f.name, "This is not a date.")
    if doc.get("currency") and not re.fullmatch(r"[A-Z]{3}", doc["currency"]):
        out.add("currency", "Please use a three-letter code, like USD.")
    if kind in ("invoice", "receipt"):
        d, due = day(doc.get("date")), day(doc.get("due_date"))
        if d and d > today + timedelta(days=1):
            out.add("date", "This date is in the future.")
        if d and d < today - timedelta(days=730):
            out.add("date", "This date is more than two years ago.")
        if d and due and due < d:
            out.add("due_date", "This is before the invoice date.")
        sums(doc, out)
    if kind == "statement":
        balances(doc, out)
    return out


def sums(doc: Doc, out: Issues) -> None:
    get = lambda name: money(doc.get(name)) or Decimal(0)  # noqa: E731
    total, lines = money(doc.get("total")), [(i, r, money(r.get("amount"))) for i, r in enumerate(doc["lines"])]
    for i, r, amount in lines:
        q, p = money(r.get("quantity")), money(r.get("unit_price"))
        if amount is None and (r.get("description") or q or p):
            out.add(f"lines.{i}.amount", "This row has no amount.")
        # Suppliers round prices, so a small difference on large quantities is fine
        elif q is not None and p is not None and amount is not None and abs(q * p - amount) > CENT + abs(q) * Decimal("0.005"):
            out.add(f"lines.{i}.amount", f"{q.normalize():f} x {p} is {q * p:.2f}, not {amount}.")
    if total is None:
        return
    items = sum((a for _, _, a in lines if a is not None), Decimal(0))
    sub, extra = money(doc.get("subtotal")), get("shipping") + get("tip") - get("discount")
    net = items if sub is None else sub
    fits = [net + extra + get("tax"), net + extra]  # the second: tax is already inside the prices
    if sub is not None or lines:
        if not any(abs(f - total) <= CENT for f in fits):
            out.add("total", f"The parts add up to {fits[0]:.2f}, the document says {total:.2f}.")
    if sub is not None and lines and not any(abs(items - s) <= CENT for s in (sub, sub - get("discount"), sub + get("tax"), total, total - get("tip"))):
        out.add("subtotal", f"The items add up to {items:.2f}, the document says {sub:.2f}.")
    if get("tax") and abs(get("tax")) > abs(total) / 3:
        out.add("tax", "The tax is more than a third of the total.")


def balances(doc: Doc, out: Issues) -> None:
    opening, closing = money(doc.get("opening")), money(doc.get("closing"))
    run = opening
    for i, r in enumerate(doc["lines"]):
        amount, shown, d = money(r.get("amount")), money(r.get("balance")), day(r.get("date"))
        if amount is None:
            out.add(f"lines.{i}.amount", "This row has no amount.")
        if d is None:
            out.add(f"lines.{i}.date", "This is not a date.")
        elif (s := day(doc.get("start"))) and (e := day(doc.get("end"))) and not s - timedelta(days=5) <= d <= e + timedelta(days=5):
            out.add(f"lines.{i}.date", "This date is outside the period of the statement.")
        if run is not None and amount is not None:
            run += amount
            if shown is not None and abs(shown - run) > CENT:
                out.add(f"lines.{i}.amount", f"The balance after this row should be {run:.2f}, the document says {shown:.2f}.")
                run = shown
    moved = sum((money(r.get("amount")) or Decimal(0) for r in doc["lines"]), Decimal(0))
    if opening is not None and closing is not None and abs(opening + moved - closing) > CENT:
        out.add("closing", f"Opening balance and all rows add up to {opening + moved:.2f}, the document says {closing:.2f}.")


# Checks of the reading itself. They run once, right after the AI.

def order(printed: str, iso: date, currency: str) -> str:
    """Is 04/07 April or July? Returns a warning when the reading does not fit the habits of the country."""
    m = re.fullmatch(r"\s*(\d{1,2})[./\- ](\d{1,2})[./\- ](\d{2}|\d{4})\s*", printed)
    if not m:
        return ""
    a, b = int(m[1]), int(m[2])
    if a == b or a > 12 or b > 12:
        return ""
    month = a if currency == "USD" and "." not in printed else b
    return "" if iso.month == month else f"Printed as {printed}. Day and month could be mixed up."


def ways(f: Any, v: str, printed: str = "") -> list[str]:
    """How a value can look on paper."""
    if f.type == "date":
        d = day(v)
        months = [d.strftime("%B"), d.strftime("%b")] if d else []
        return [printed, v] + ([f"{d:%d%m%Y}", f"{d:%m%d%Y}", f"{d.day}{d.month}{d.year}", f"{d.month}{d.day}{d.year}", f"{d:%d%m%y}", f"{d:%m%d%y}"]
                               + [w for m in months for w in (f"{d.day}{m}{d.year}", f"{d:%d}{m}{d.year}", f"{m}{d.day}{d.year}", f"{m}{d:%d}{d.year}")] if d else [])
    if f.type in ("money", "number"):
        n = money(v)
        return [] if n is None else list(dict.fromkeys([f"{abs(n):.2f}", f"{abs(n).normalize():f}"]))
    return [v]


def printed_there(kind: str, doc: Doc, text: str, out: Issues) -> None:
    """For files with text inside: every value must really be there. This catches invented values."""
    whole = tight(text)
    for f in KINDS[kind].fields:
        v = doc.get(f.name, "")
        if not v or f.hidden or f.type == "choice" or f.name in ("currency", "title", "due_date" if doc.get("terms_days") else ""):
            continue
        if f.name == "payment":
            v = re.sub(r"\D", "", v)[-4:]
            if not v:
                continue
        if f.name == "tax_id":
            v = re.sub(r"^(EIN|VAT)\W*", "", v, flags=re.I)
        if f.type == "list":
            parts = [p for p in re.split(r"[,;()]", v) if tight(p)]
            if sum(tight(p) not in whole for p in parts) > len(parts) * 0.2:
                out.add(f.name, "Some of this is not in the text of the document.")
        elif not any(tight(w) in whole for w in ways(f, v, doc.get(f"{f.name}_printed", "")) if tight(w)):
            if f.name in ("subtotal", "discount", "tax", "start", "end"):  # often added up or written in words
                if f.name in ("start", "end") or money(v) == 0:
                    continue
            out.add(f.name, "This value is not in the text of the document.")
    for i, r in enumerate(doc["lines"]):
        if (n := money(r.get("amount"))) is not None and not any(tight(w) in whole for w in ways(KINDS["invoice"].lines[3], str(n))):
            out.add(f"lines.{i}.amount", "This amount is not in the text of the document.")


def same(f: Any, a: str, b: str) -> bool:
    if f.name == "payment":  # "card 1234" and "VISA ****1234" are the same
        return re.sub(r"\D", "", a)[-4:] == re.sub(r"\D", "", b)[-4:] and bool(a) == bool(b)
    if f.name == "tax_id":
        a, b = (re.sub(r"^(EIN|VAT|USt-IdNr\.?)\W*", "", v, flags=re.I) for v in (a, b))
    if f.type in ("money", "number"):
        return (money(a) or 0) == (money(b) or 0)
    x, y = tight(a), tight(b)
    if f.type == "list":
        one, two = ({tight(p) for p in re.split(r"[,;()]", v) if tight(p)} for v in (a, b))
        return len(one ^ two) <= 0.2 * max(len(one | two), 1)
    return x == y or (f.type == "text" and min(len(x), len(y)) >= 5 and (x in y or y in x) and f.name not in ("number", "account", "tax_id", "email", "phone"))


def compare(kind: str, a: Doc, b: Doc, out: Issues) -> dict[str, str]:
    """Two separate readings of a scan. Where they differ, a person decides. Returns the other values."""
    k, other = KINDS[kind], {}
    for f in k.fields:
        if not f.hidden and f.name != "category" and not same(f, a[f.name], b[f.name]):
            out.add(f.name, f"A second reading says {b[f.name]}." if b[f.name] else "A second reading found nothing here.")
            other[f.name] = b[f.name]
    if len(a["lines"]) != len(b["lines"]):
        out.add("lines", f"The first reading found {len(a['lines'])} rows, the second {len(b['lines'])}.")
        return other
    for i, (x, y) in enumerate(zip(a["lines"], b["lines"], strict=True)):
        for f in k.lines:
            if f.type in ("money", "date") and not same(f, x[f.name], y[f.name]):
                out.add(f"lines.{i}.{f.name}", f"A second reading says {y[f.name] or 'nothing'}.")
                other[f"lines.{i}.{f.name}"] = y[f.name]
    return other


def after_reading(kind: str, doc: Doc, unsure: list[str], text: str, second: Doc | None) -> tuple[Issues, dict[str, str]]:
    out, other = Issues(), {}
    if text:
        printed_there(kind, doc, text, out)
    if second:
        other = compare(kind, doc, second, out)
    names = {f.name for f in KINDS[kind].fields if not f.hidden} | {"lines"}
    for name in unsure:
        name = re.split(r"[.\[]", str(name))[0].removesuffix("_printed")
        if name in names and (name == "lines" or doc.get(name)):
            out.add(name, "Hard to read in the document.")
    if (d := day(doc.get("date"))) and (warn := order(doc.get("date_printed", ""), d, doc.get("currency", ""))):
        out.add("date", warn)
    return out, other
