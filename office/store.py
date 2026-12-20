"""Everything that happens to a document after it arrives: the queue, the reading, duplicates, corrections."""

import hashlib
import logging
from datetime import timedelta
from typing import Any

from . import checks, config, db, files, reader
from .files import tight
from .templates import CHOICES, KINDS

log = logging.getLogger("office")
WAITS = [1, 5, 15, 60, 180]  # minutes between tries


class Refused(Exception):
    """The message is for the person."""


def note(c: Any, doc_id: int, who: str, what: str) -> None:
    c.execute("insert into office.history (document_id, who, what) values (%s, %s, %s)", (doc_id, who, what[:500]))


def add(data: bytes, name: str, source: str, sender: str = "", ws: str = "main", user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Takes a file in. A file that cannot be read is kept in the list too, so nothing disappears without a trace."""
    name, who = (name or "file").replace("\\", "/").split("/")[-1][:150], user["name"] if user else source
    sha, problem, kind, pages = hashlib.sha256(data).hexdigest(), "", "", 0
    try:
        opened = files.open_file(data)
        kind, pages = opened.type, opened.pages
    except files.BadFile as e:
        problem = str(e)
    with db.pool().connection() as c:
        if not problem:
            c.execute("insert into office.files (sha, type, data) values (%s, %s, %s) on conflict do nothing", (sha, kind, data))
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (ws,))
        twin = None if problem else c.execute("select id from office.documents where workspace = %s and sha = %s and status <> 'aside' order by id limit 1", (ws, sha)).fetchone()
        status = "failed" if problem else "aside" if twin else "queued"
        why = problem or (f"The same file is already here as number {twin['id']}." if twin else "")
        d = c.execute("""insert into office.documents (workspace, sha, name, source, sender, added_by, status, pages, note, same_as)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, status, note""",
            (ws, None if problem else sha, name, source, sender[:200], user.get("id") if user else None, status, pages, why, twin and twin["id"])).fetchone()
        note(c, d["id"], who, "Received" + (f" from {sender}" if sender else "") + (". " + why if why else ""))
    return d


# Reading

def budget_left() -> bool:
    s = db.row("select usd from office.spend where day = current_date")
    return not s or s["usd"] < config.DAILY_BUDGET_USD


def claim() -> dict[str, Any] | None:
    """Takes the next document. One that was left in the middle, for example by a restart, is taken again after ten minutes."""
    return db.row("""update office.documents set status = 'reading', attempts = attempts + 1, next_try = now() + interval '10 minutes'
        where id = (select id from office.documents where status in ('queued', 'reading') and next_try <= now() order by next_try, id for update skip locked limit 1)
        returning *""")


def work_once() -> bool:
    if not budget_left():
        health("claude", False, f"The daily limit of ${config.DAILY_BUDGET_USD:g} is used up. Reading goes on tomorrow.")
        return False
    d = claim()
    if not d:
        return False
    if d["attempts"] > len(WAITS) + 1:  # it stopped the program again and again
        fail(d, "Reading this file failed several times.")
        return True
    try:
        data = db.row("select data from office.files where sha = %s", (d["sha"],))["data"]
        got = reader.read(data, d["as_kind"])
    except (reader.Unreadable, files.BadFile) as e:
        fail(d, str(e))
    except reader.KeyRefused as e:
        health("claude", False, str(e))
        db.rows("update office.documents set status = 'queued', attempts = attempts - 1, next_try = now() + interval '10 minutes' where id = %s", (d["id"],))
    except reader.Later as e:
        if d["attempts"] > len(WAITS):
            fail(d, str(e))
        else:
            log.warning("document %s waits: %s", d["id"], e)
            db.rows("update office.documents set status = 'queued', note = %s, next_try = now() + %s where id = %s",
                    (f"{e} Trying again soon.", timedelta(minutes=WAITS[d["attempts"] - 1]), d["id"]))
    except Exception as e:
        log.exception("document %s", d["id"])
        fail(d, f"Something went wrong while reading ({type(e).__name__}).")
    else:
        health("claude", True)
        finish(d, got)
        log.info("document %s: %s, %d marks, %.1f s", d["id"], got["kind"], len(got["issues"]), got["seconds"])
    return True


def fail(d: dict[str, Any], why: str) -> None:
    with db.pool().connection() as c:
        c.execute("update office.documents set status = 'failed', note = %s, alerted = false where id = %s", (why, d["id"]))
        note(c, d["id"], "Office", why)


def finish(d: dict[str, Any], got: dict[str, Any]) -> None:
    kind, doc, issues = got["kind"], got["fields"], dict(got["issues"])
    with db.pool().connection() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (d["workspace"],))
        c.execute("insert into office.spend values (current_date, %s) on conflict (day) do update set usd = office.spend.usd + excluded.usd", (got["usd"],))
        keys, text = (None, None), ""
        if kind == "other":
            text = f"This does not look like an invoice, receipt, CV or bank statement ({got['what'] or 'unknown'})."
        else:
            if doc.get("supplier") and (known := c.execute("select category from office.suppliers where workspace = %s and supplier = %s", (d["workspace"], tight(doc["supplier"]))).fetchone()):
                doc["category"] = known["category"]
                issues.pop("category", None)
            keys = identity(kind, doc)
        twin = find_twin(c, d["workspace"], d["id"], kind, keys)
        marks = merge(checks.check(kind, doc), issues) if kind in KINDS else {}
        status = "review" if marks or twin or kind == "other" or config.REVIEW_ALL else "done"
        c.execute("""update office.documents set status = %s, kind = %s, fields = %s, as_read = %s, issues = %s, other = %s, note = %s, same_as = %s, key1 = %s, key2 = %s, pages = %s,
            read_at = now(), seconds = %s, usd = usd + %s, done_by = %s, done_at = case when %s then now() end, version = version + 1, sheet_state = %s, alerted = false where id = %s""",
            (status, kind, db.js(doc), db.js(doc), db.js(issues), db.js(got["other"]), text or twin_text(twin), twin, *keys, got["pages"], got["seconds"], got["usd"],
             "Automatic" if status == "done" else None, status == "done", "waiting" if status == "done" else "", d["id"]))
        n = len(marks)
        note(c, d["id"], "Claude", text or f"Read in {got['seconds']:.1f} seconds. " + (f"{n} {'value needs' if n == 1 else 'values need'} a look." if n else "All checks passed." if status == "done" else "No marks."))


def identity(kind: str, doc: checks.Doc) -> tuple[str | None, str | None]:
    """Two ways to recognise the same document: by its number, and by its amount and date."""
    t = lambda *names: "|".join(tight(doc.get(n, "")) for n in names)  # noqa: E731
    if kind == "invoice":
        return (f"i|{t('supplier', 'number')}" if doc.get("number") and doc.get("supplier") else None), (f"i|{t('supplier', 'date')}|{doc['total']}" if doc.get("total") and doc.get("date") else None)
    if kind == "receipt":
        return None, f"r|{t('supplier', 'date', 'number')}|{doc['total']}" if doc.get("total") and doc.get("date") else None
    if kind == "cv":
        return (f"c|{t('email')}" if doc.get("email") else None), None
    return (f"s|{t('bank', 'account', 'start', 'end')}" if doc.get("start") else None), None


def find_twin(c: Any, ws: str, doc_id: int, kind: str, keys: tuple[str | None, str | None]) -> int | None:
    twin = c.execute("""select id from office.documents where workspace = %s and id <> %s and kind = %s and status in ('review', 'done') and (key1 = %s or key2 = %s) order by id limit 1""",
                     (ws, doc_id, kind, *keys)).fetchone()
    return twin["id"] if twin else None


def twin_text(twin: int | None) -> str:
    return f"This looks like the same document as number {twin}." if twin else ""


def merge(*parts: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for p in parts:
        for k, v in p.items():
            out[k] = list(dict.fromkeys([*out.get(k, []), *v]))
    return out


# What people do

def may_see(user: dict[str, Any]) -> tuple[str, list[Any]]:
    """The part of every query that keeps CVs away from finance people, and invoices away from recruiters."""
    if user["sees"] == "all":
        return "workspace = %s", [user["workspace"]]
    kinds = [k.name for k in KINDS.values() if k.group == user["sees"]]
    return "workspace = %s and (kind = any(%s) or ((kind is null or kind = 'other') and added_by = %s))", [user["workspace"], kinds, user["id"]]


def get(user: dict[str, Any], doc_id: int) -> dict[str, Any]:
    where, args = may_see(user)
    d = db.row(f"select * from office.documents where id = %s and {where}", (doc_id, *args))
    if not d:
        raise Refused("This document does not exist, or you may not see it.")
    return d


def marks(d: dict[str, Any]) -> dict[str, list[str]]:
    """Live checks plus the doubts from the reading, as long as the value is still the one that was read."""
    if d["kind"] not in KINDS:
        return {}
    left = {}
    for k, v in d["issues"].items():
        if at(d["fields"], k) == at(d["as_read"], k):
            left[k] = v
    return merge(checks.check(d["kind"], d["fields"]), left)


def at(doc: checks.Doc, path: str) -> Any:
    if not path.startswith("lines."):
        return doc.get(path)
    _, i, name = path.split(".")
    rows = doc.get("lines", [])
    return rows[int(i)].get(name) if int(i) < len(rows) else None


def save(user: dict[str, Any], doc_id: int, version: int, fields: dict[str, Any], done: bool) -> None:
    d = get(user, doc_id)
    if d["kind"] not in KINDS or d["status"] not in ("review", "done"):
        raise Refused("This document has nothing to save yet.")
    kind = d["kind"]
    doc = checks.clean(kind, {**fields, **{f.name: d["fields"].get(f.name, "") for f in KINDS[kind].fields if f.hidden}})
    for f in KINDS[kind].fields:
        if f.type == "choice" and doc[f.name] not in (*CHOICES[kind], ""):
            raise Refused("Please choose a category from the list.")
    if "due_date" in doc and not fields.get("due_date"):
        doc["due_date"] = ""
    bad = checks.check(kind, doc)
    stop = {k: v for k, v in bad.items() if any(w in ("This is not a number.", "This is not a date.", "Missing.", "This row has no amount.") for w in v)}
    if done and stop:
        raise Refused("Some values are missing or not valid. They are marked in the form.")
    changed = [f.label for f in KINDS[kind].fields if doc[f.name] != d["fields"].get(f.name, "")] + (["rows"] if doc["lines"] != d["fields"].get("lines") else [])
    with db.pool().connection() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (d["workspace"],))
        keys = identity(kind, doc)
        ok = c.execute("""update office.documents set fields = %s, key1 = %s, key2 = %s, version = version + 1, status = %s, done_by = %s, done_at = case when %s then now() end,
            sheet_state = case when %s then 'waiting' else sheet_state end, sheet_tries = 0, note = '' where id = %s and version = %s returning id""",
            (db.js(doc), *keys, "done" if done else "review", user["name"] if done else None, done, done, doc_id, version)).fetchone()
        if not ok:
            raise Refused("Somebody else changed this document in the meantime. Please open it again.")
        if done and doc.get("supplier") and doc.get("category") and doc["category"] != d["fields"].get("category"):
            c.execute("insert into office.suppliers values (%s, %s, %s) on conflict (workspace, supplier) do update set category = excluded.category", (d["workspace"], tight(doc["supplier"]), doc["category"]))
        note(c, doc_id, user["name"], ("Changed " + ", ".join(changed) + ". " if changed else "") + ("Approved." if done else "Saved, not approved yet."))


def act(user: dict[str, Any], doc_id: int, do: str, kind: str = "") -> None:
    d = get(user, doc_id)
    if do == "again" and d["sha"] and d["status"] in ("failed", "review", "aside", "done") and (not kind or kind in KINDS):
        if kind and user["sees"] not in ("all", KINDS[kind].group):
            raise Refused("You may not add documents of this type.")
        sql, text = "status = 'queued', as_kind = %s, attempts = 0, next_try = now(), note = '', same_as = null, sheet_state = ''", "Sent to be read again" + (f" as {KINDS[kind].label}" if kind else "")
        args: list[Any] = [kind or None]
    elif do == "aside" and d["status"] != "reading":
        sql, text, args = "status = 'aside', sheet_state = ''", "Put aside", []
    elif do == "back" and d["status"] == "aside":
        if not d["kind"]:
            return act(user, doc_id, "again")
        sql, text, args = "status = 'review', note = '', same_as = null", "Taken back", []
    elif do == "delete" and d["status"] in ("aside", "failed"):
        with db.pool().connection() as c:
            c.execute("delete from office.documents where id = %s", (doc_id,))
        log.info("document %s deleted by a person", doc_id)
        return None
    else:
        raise Refused("That is not possible for this document now.")
    with db.pool().connection() as c:
        c.execute(f"update office.documents set {sql}, version = version + 1 where id = %s", (*args, doc_id))
        note(c, doc_id, user["name"], text + ".")
    return None


# State of the connections

def health(name: str, ok: bool, message: str = "") -> None:
    db.rows("""insert into office.health (name, ok, message) values (%s, %s, %s)
        on conflict (name) do update set alerted = case when office.health.ok = excluded.ok then office.health.alerted else false end, ok = excluded.ok, message = excluded.message, at = now()""", (name, ok, message))


def clean_up() -> None:
    db.rows("delete from office.sessions where expires_at < now()")
    db.rows("delete from office.documents where kind = 'cv' and workspace = 'main' and added_at < now() - %s", (timedelta(days=config.CV_KEEP_DAYS),))
    if config.DEMO:
        db.rows("delete from office.documents where workspace like 'demo-%%' and added_at < now() - %s", (timedelta(hours=config.DEMO_HOURS),))
        db.rows("delete from office.suppliers s where workspace like 'demo-%%' and not exists (select from office.documents d where d.workspace = s.workspace)", ())
    db.rows("delete from office.files f where not exists (select from office.documents d where d.sha = f.sha)")
