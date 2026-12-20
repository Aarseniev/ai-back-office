"""The office in the browser: pages and the JSON behind them."""

import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlsplit

from anyio.to_thread import run_sync
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import checks, config, db, demo, files, outputs, store
from .templates import KINDS, form

log = logging.getLogger("office")
PATH = urlsplit(config.PUBLIC_URL).path or "/"
SECURE = config.PUBLIC_URL.startswith("https")
COOKIE = "office"
DAYS = 14
tries: dict[str, list[float]] = {}
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
}


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_password(password: str, stored: str | None) -> bool:
    salt, _, want = (stored or "00" * 16 + ":" + "00" * 64).partition(":")
    got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    return hmac.compare_digest(got, want) and stored is not None


def place(request: Request) -> str:
    return request.client.host if request.client else "?"


def too_many(*keys: tuple[str, int]) -> bool:
    now = time.time()
    for k in [k for k, v in tries.items() if v[-1] < now - 900]:
        del tries[k]
    return any(len([t for t in tries.get(k, []) if t > now - 900]) >= most for k, most in keys)


def session(user_id: int | None, ws: str, hours: int) -> str:
    secret = secrets.token_urlsafe(32)
    db.rows("insert into office.sessions values (%s, %s, %s, %s)", (digest(secret), user_id, ws, datetime.now(UTC) + timedelta(hours=hours)))
    return secret


def with_cookie(r: Response, secret: str, hours: int) -> Response:
    r.set_cookie(COOKIE, secret, max_age=hours * 3600, path=PATH, secure=SECURE, httponly=True, samesite="lax")
    return r


def who(request: Request) -> dict[str, Any] | None:
    s = db.row("""select s.user_id, s.workspace, u.name, u.sees, u.blocked from office.sessions s left join office.users u on u.id = s.user_id
        where s.hash = %s and s.expires_at > now()""", (digest(request.cookies.get(COOKIE, "")),))
    if not s or s["blocked"] or (s["workspace"] == "main" and not s["user_id"]):
        return None
    return {"id": s["user_id"], "name": s["name"] or "You", "sees": s["sees"] or "all", "workspace": s["workspace"]}


def api(path: str, method: str, fn: Callable[..., Any], signed_in: bool = True) -> Route:
    """Wraps a plain function: sign-in, errors in plain words, and work outside the event loop."""

    async def run(request: Request) -> Response:
        # A header that other websites cannot send without our permission
        if method != "GET" and request.headers.get("x-office") != "1":
            return JSONResponse({"error": "Please use the office page."}, 403)
        user = await run_sync(who, request) if signed_in else None
        if signed_in and not user:
            return JSONResponse({"error": "Please sign in."}, 401)
        body: Any = {}
        if method != "GET" and "json" in request.headers.get("content-type", ""):
            if int(request.headers.get("content-length") or 10**9) > 1_000_000:
                return JSONResponse({"error": "That is too long."}, 413)
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return JSONResponse({"error": "That did not work."}, 400)
        try:
            r = await run_sync(lambda: fn(request, user, body))
        except store.Refused as e:
            return JSONResponse({"error": str(e)}, 409)
        return r if isinstance(r, Response) else answer(r)

    return Route(path, run, methods=[method])


def answer(data: Any, status: int = 200) -> Response:
    return Response(json.dumps(data, default=str, ensure_ascii=False), status, media_type="application/json", headers={"Cache-Control": "no-store"})


# Sign-in

def login(request: Request, _: None, body: dict[str, Any]) -> Response:
    email, ip = str(body.get("email", "")).strip().lower()[:200], place(request)
    keys = ((f"{email}|{ip}", 5), (ip, 20), (email, 50))
    if too_many(*keys):
        return answer({"error": "Too many tries. Please wait 15 minutes."}, 429)
    u = db.row("select id, password_hash, blocked from office.users where email = %s", (email,))
    if not check_password(str(body.get("password", ""))[:200], u["password_hash"] if u else None) or not u or u["blocked"]:
        for k, _most in keys:
            tries.setdefault(k, []).append(time.time())
        return answer({"error": "Email or password is wrong."}, 401)
    return with_cookie(answer({"ok": True}), session(u["id"], "main", DAYS * 24), DAYS * 24)


def logout(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Response:
    db.rows("delete from office.sessions where hash = %s", (digest(request.cookies.get(COOKIE, "")),))
    r = answer({"ok": True})
    r.delete_cookie(COOKIE, path=PATH)
    return r


def demo_start(request: Request, _: None, body: dict[str, Any]) -> Response:
    ws = demo.start(place(request))
    return with_cookie(answer({"ok": True}), session(None, ws, config.DEMO_HOURS), config.DEMO_HOURS)


def me(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    kinds = [k for k in KINDS if user["sees"] in ("all", KINDS[k].group)]
    broken = [] if user["workspace"] != "main" else db.rows("select name, message from office.health where not ok order by name")
    return {"name": user["name"], "company": config.COMPANY, "forms": {k: form(k) for k in kinds}, "demo": config.DEMO, "left": demo.left(place(request)) if config.DEMO else None,
            "max_mb": config.MAX_MB, "broken": broken, "sources": {"mail": config.IMAP_USER if config.IMAP_HOST else "", "drive": bool(config.DRIVE_FOLDER_ID)}}


# Documents

LIST = "id, name, source, sender, added_at, status, kind, pages, note, done_by, seconds, fields, as_read, issues"


def brief(d: dict[str, Any]) -> dict[str, Any]:
    f = d["fields"]
    title = f.get("supplier") or f.get("name") or f.get("bank") or d["name"]
    return {**{k: d[k] for k in ("id", "name", "source", "sender", "added_at", "status", "kind", "pages", "note", "done_by", "seconds")}, "title": title,
            "detail": f.get("number") or f.get("title") or f.get("account") or "", "date": f.get("date") or f.get("end") or "", "total": f.get("total") or f.get("closing") or "", "currency": f.get("currency", ""),
            "category": f.get("category", ""), "marks": len(store.marks(d))}


def documents(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    where, args = store.may_see(user)
    counts = {r["status"]: r["n"] for r in db.rows(f"select status, count(*) as n from office.documents where {where} group by status", args)}
    q = request.query_params
    more = ""
    if q.get("status"):
        more, args = more + " and status = any(%s)", [*args, q["status"].split(",")]
    if q.get("kind"):
        more, args = more + " and kind = %s", [*args, q["kind"]]
    if text := q.get("q", "").strip()[:100]:
        like = "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"
        more, args = more + " and (name ilike %s or fields::text ilike %s or id::text = %s)", [*args, like, like, text.lstrip("#")]
    try:
        skip = max(0, int(q.get("skip", "0")))
    except ValueError:
        skip = 0
    found = db.rows(f"select {LIST} from office.documents where {where}{more} order by id desc limit 51 offset %s", [*args, skip])
    return {"counts": counts, "documents": [brief(d) for d in found[:50]], "more": len(found) > 50}


async def upload(request: Request) -> Response:
    if request.headers.get("x-office") != "1":
        return JSONResponse({"error": "Please use the office page."}, 403)
    user = await run_sync(who, request)
    if not user:
        return JSONResponse({"error": "Please sign in."}, 401)
    most = (4 if user["workspace"] != "main" else config.MAX_MB) * 1_000_000
    if int(request.headers.get("content-length") or 10**12) > most * 10:
        return JSONResponse({"error": "That is too much at once. Please send fewer files."}, 413)
    out = []
    async with request.form(max_files=50, max_part_size=1000) as sent:
        for f in sent.getlist("files"):
            if isinstance(f, str):
                continue
            data = await f.read(most + 1)
            try:
                if user["workspace"] != "main":
                    if len(data) > most:
                        raise store.Refused("In this demo a file can have up to 4 MB.")
                    await run_sync(demo.count, place(request), user["workspace"])
                out.append(await run_sync(lambda d=data, n=f.filename: store.add(d, n or "file", "upload", "", user["workspace"], user)))
            except store.Refused as e:
                return answer({"error": str(e), "added": out}, 429)
    return answer({"added": out}) if out else JSONResponse({"error": "There was no file."}, 400)


def sample(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    if user["workspace"] == "main":
        raise store.Refused("Samples are only in the demo.")
    return demo.sample(place(request), user, str(body.get("name", "")))


def document(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    d = store.get(user, request.path_params["id"])
    marks, places = store.marks(d), {}
    data = file_of(d) if d["sha"] else None
    if data and data["type"] == "pdf" and d["kind"] in KINDS:
        k = KINDS[d["kind"]]
        want = {f.name: checks.ways(f, d["as_read"].get(f.name, ""), d["as_read"].get(f"{f.name}_printed", "")) for f in k.fields if not f.hidden and f.type not in ("choice", "list")}
        places = files.find(d["sha"], data["data"], d["pages"], want)
    see, args = store.may_see(user)
    twin = db.row(f"select {LIST} from office.documents where id = %s and {see}", (d["same_as"], *args)) if d["same_as"] else None
    nxt = db.row(f"select id from office.documents where {see} and status = 'review' and id <> %s order by id limit 1", (*args, d["id"]))
    return {**brief(d), "version": d["version"], "fields": d["fields"], "as_read": d["as_read"], "issues": marks, "other": d["other"], "places": places, "same_as": brief(twin) if twin else None, "next": nxt and nxt["id"],
            "has_file": bool(data), "usd": d["usd"], "history": db.rows("select at, who, what from office.history where document_id = %s order by id", (d["id"],))}


def file_of(d: dict[str, Any]) -> dict[str, Any]:
    found = db.row("select type, data from office.files where sha = %s", (d["sha"],))
    if not found:
        raise store.Refused("The file of this document is not here.")
    return found


def page(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Response:
    d, n = store.get(user, request.path_params["id"]), request.path_params["page"]
    f = file_of(d)
    if f["type"] == "docx":
        return Response(files.docx_text(f["data"]), media_type="text/plain")
    if not 0 <= n < d["pages"]:
        return Response(status_code=404)
    return Response(files.page_image(f["data"], f["type"], n, 1500), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


def download(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Response:
    d = store.get(user, request.path_params["id"])
    return attachment(d["name"], file_of(d)["data"], "application/octet-stream")


def attachment(name: str, data: bytes, media: str) -> Response:
    return Response(data, media_type=media, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})


def save(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    fields = body.get("fields")
    if not isinstance(fields, dict):
        raise store.Refused("That did not work.")
    store.save(user, request.path_params["id"], int(body.get("version") or 0), fields, body.get("done") is True)
    return document(request, user, body)


def look(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    """The same checks, while a person is still typing."""
    d = store.get(user, request.path_params["id"])
    if d["kind"] not in KINDS or not isinstance(body.get("fields"), dict):
        return {"issues": {}}
    d["fields"] = checks.clean(d["kind"], body["fields"])
    return {"issues": store.marks(d)}


def act(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    do = str(body.get("do", ""))
    if do == "again" and user["workspace"] != "main":
        demo.count(place(request), user["workspace"])
    store.act(user, request.path_params["id"], do, str(body.get("kind") or ""))
    return {"ok": True}


# Numbers and files

def numbers(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Any:
    where, args = store.may_see(user)
    money = db.rows(f"""select left(fields->>'date', 7) as month, fields->>'currency' as currency, coalesce(nullif(fields->>'category', ''), 'Other') as category, sum((fields->>'total')::numeric) as total, count(*) as documents
        from office.documents where {where} and status = 'done' and kind in ('invoice', 'receipt') and fields->>'date' ~ '^\\d{{4}}-\\d\\d' and fields->>'total' ~ '^-?[0-9.]+$' group by 1, 2, 3 order by 1""", args)
    due = db.rows(f"""select id, fields->>'supplier' as supplier, fields->>'number' as number, fields->>'due_date' as due_date, fields->>'total' as total, fields->>'currency' as currency
        from office.documents where {where} and status = 'done' and kind = 'invoice' and fields->>'due_date' >= to_char(current_date, 'YYYY-MM-DD') order by fields->>'due_date' limit 8""", args)
    work = db.row(f"""select count(*) filter (where read_at is not null) as read, count(*) filter (where done_by = 'Automatic') as automatic, count(*) filter (where done_by <> 'Automatic') as by_person,
        percentile_cont(0.5) within group (order by seconds) as seconds, sum(usd) as usd from office.documents where {where}""", args)
    return {"money": money, "due": due, "work": work}


def export(request: Request, user: dict[str, Any], body: dict[str, Any]) -> Response:
    q = request.query_params
    one = q.get("one", "")
    name, data, n = outputs.export(user, request.path_params["what"], q.get("from", ""), q.get("to", ""), int(one) if one.isdigit() else 0)
    if not n:
        raise store.Refused("There are no approved documents for this file yet.")
    r = attachment(name, data, "application/octet-stream")
    r.headers["X-Documents"] = str(n)
    return r


def ready(request: Request) -> Response:
    try:
        db.row("select 1")
        return JSONResponse({"ok": True})
    except Exception:
        return JSONResponse({"ok": False}, 503)


async def home(request: Request) -> Response:
    return Response((config.ROOT / "static" / "index.html").read_text(encoding="utf-8").replace("{{COMPANY}}", config.COMPANY), media_type="text/html", headers={"Cache-Control": "no-cache"})


async def oops(request: Request, e: Exception) -> Response:
    log.exception("%s %s", request.method, request.url.path, exc_info=e)
    return JSONResponse({"error": "Something went wrong. Please try again."}, 500)


ROUTES = [
    Route("/", home), Route("/healthz", ready),
    api("/api/login", "POST", login, False), api("/api/logout", "POST", logout), api("/api/me", "GET", me),
    api("/api/documents", "GET", documents), Route("/api/documents", upload, methods=["POST"]),
    api("/api/documents/{id:int}", "GET", document), api("/api/documents/{id:int}", "PUT", save),
    api("/api/documents/{id:int}/check", "POST", look), api("/api/documents/{id:int}/act", "POST", act),
    api("/api/documents/{id:int}/page/{page:int}", "GET", page), api("/api/documents/{id:int}/file", "GET", download),
    api("/api/numbers", "GET", numbers), api("/api/export/{what}", "GET", export),
    *([api("/api/demo", "POST", demo_start, False), api("/api/sample", "POST", sample)] if config.DEMO else []),
    Mount("/static", StaticFiles(directory=config.ROOT / "static")),
]


class Guard:
    """Adds the security headers to every answer."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def out(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)

        await self.app(scope, receive, out if scope["type"] == "http" else send)


def build(lifespan: Any = None) -> Any:
    return Guard(Starlette(routes=ROUTES, lifespan=lifespan, exception_handlers={Exception: oops}))
