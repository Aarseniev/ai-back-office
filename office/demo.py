"""The public demo. Every visitor gets a private copy of an office with fictional documents. Off unless DEMO=1.
The copy comes from the workspace "template". The documents a visitor can let Claude read are in "samples"."""

import logging
import secrets
import time
from typing import Any

from . import config, db, store

log = logging.getLogger("office")
reads: dict[str, list[float]] = {}
starts: dict[str, list[float]] = {}
RESTING = "Live reading is resting for today. Everything that is already here works."


def fresh(book: dict[str, list[float]], ip: str) -> list[float]:
    now = time.time()
    for k in [k for k, v in book.items() if v[-1] < now - 3600]:
        del book[k]
    return [t for t in book.get(ip, []) if t > now - 3600]


def left(ip: str) -> int:
    return max(0, config.DEMO_READS_PER_HOUR - len(fresh(reads, ip)))


def count(ip: str, ws: str) -> None:
    """Counts one live reading, or says why not."""
    if not left(ip):
        raise store.Refused(f"That were {config.DEMO_READS_PER_HOUR} live readings in one hour. Please come back later. Everything that is already here works.")
    if not store.budget_left():
        raise store.Refused(RESTING)
    if db.row("select count(*) as n from office.documents where workspace <> 'main' and status in ('queued', 'reading')")["n"] > 12:
        raise store.Refused("Many people are trying this right now. Please try again in a minute.")
    reads[ip] = [*fresh(reads, ip), time.time()]


def start(ip: str) -> str:
    mine = fresh(starts, ip)
    if len(mine) >= 15:
        raise store.Refused("That were many new offices in one hour. Please come back later.")
    starts[ip] = [*mine, time.time()]
    ws = "demo-" + secrets.token_hex(6)
    cols = "sha, name, source, sender, status, kind, pages, fields, as_read, issues, other, note, key1, key2, read_at, seconds, usd, done_by, version, alerted"
    with db.pool().connection() as c:
        twins = {}
        for d in c.execute("select * from office.documents where workspace = 'template' and status in ('review', 'done') order by id").fetchall():
            new = c.execute(f"""insert into office.documents (workspace, {cols}, done_at, same_as) select %s, {cols}, case when status = 'done' then now() end, %s from office.documents where id = %s returning id""",
                            (ws, twins.get(d["same_as"]), d["id"])).fetchone()["id"]
            twins[d["id"]] = new
            if d["same_as"] in twins:
                c.execute("update office.documents set note = %s where id = %s", (store.twin_text(twins[d["same_as"]]), new))
            c.execute("insert into office.history (document_id, at, who, what) select %s, now(), who, what from office.history where document_id = %s order by id", (new, d["id"]))
    return ws


def sample(ip: str, user: dict[str, Any], name: str) -> dict[str, Any]:
    """Adds one document that nobody has read yet, so Claude reads it live."""
    ws = user["workspace"]
    s = db.row("""select name, data from office.documents d join office.files f using (sha) where workspace = 'samples' and (%s = '' or name = %s)
        and not exists (select from office.documents x where x.workspace = %s and x.sha = d.sha) order by d.id limit 1""", (name, name, ws))
    if not s:
        raise store.Refused("You have read all samples. You can add a file of your own.")
    count(ip, ws)
    return store.add(s["data"], s["name"], "sample", "", ws, user)
