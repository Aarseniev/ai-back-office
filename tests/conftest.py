"""Starts the real office on an empty database: TEST_DATABASE_URL=postgresql://postgres:...  (its tables are deleted first).
Claude, Google, Telegram and the mailbox are small stand-ins, so the tests cost nothing and need no keys."""

import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import httpx2 as httpx
import psycopg
import pytest
from PIL import Image, ImageDraw

ROOT = pathlib.Path(__file__).parent.parent
OWNER = os.environ["TEST_DATABASE_URL"]
_u = urlsplit(OWNER)
# Two databases: one for the running office, one for tests that do the work step by step themselves
RUNNING = f"postgresql://office:office-test@{_u.hostname}:{_u.port or 5432}{_u.path}"
os.environ.update(DATABASE_URL=RUNNING + "_steps", ANTHROPIC_API_KEY="test", ANTHROPIC_BASE_URL="http://127.0.0.1:9", TELEGRAM_CHAT="1", TELEGRAM_TOKEN="t0ken")

INVOICE = {"supplier": "Redfern Tile & Stone", "tax_id": "", "number": "INV-1", "date": "2026-08-02", "date_printed": "08/02/2026", "due_date": "", "terms_days": "30", "po_number": "", "category": "Materials", "currency": "USD",
           "subtotal": "100.00", "discount": "", "shipping": "", "tax": "8.00", "total": "108.00", "unsure": [],
           "lines": [{"description": "Tile", "quantity": "4", "unit_price": "25.00", "amount": "100.00"}]}
CV = {"name": "Priscilla Yarnton", "email": "p@yarnton.example", "phone": "", "location": "", "title": "Joiner", "skills": "", "languages": "", "education": "", "unsure": [],
      "lines": [{"role": "Joiner", "company": "Oak Ltd", "start": "2020-01", "end": "now"}]}
STATEMENT = {"bank": "Cedar Trust", "account": "4603315537", "currency": "USD", "start": "2026-01-01", "end": "2026-01-31", "opening": "100.00", "closing": "60.00", "unsure": [],
             "lines": [{"date": "2026-01-05", "description": "Fuel, Pike*Road", "amount": "-40.00", "balance": "60.00", "category": "Vehicle and fuel"}]}


def tables(c: psycopg.Connection) -> psycopg.Connection:
    c.execute("drop schema if exists office cascade")
    sql = (ROOT / "db/schema.sql").read_text(encoding="utf-8")
    c.execute(sql)
    c.execute(sql)  # running it again must be fine
    c.execute("alter role office password 'office-test'")
    return c


@pytest.fixture(scope="session")
def owner():
    with psycopg.connect(OWNER, autocommit=True) as c:
        yield tables(c)


@pytest.fixture(scope="session")
def steps(owner):
    name = _u.path.strip("/") + "_steps"
    owner.execute(f"drop database if exists {name} with (force)")
    owner.execute(f"create database {name}")
    with psycopg.connect(OWNER + "_steps", autocommit=True) as c:
        yield tables(c)
    from office import db

    db.close()


@pytest.fixture
def clean(steps):
    """An empty database without a running office."""
    empty(steps)
    return steps


@pytest.fixture
def fresh(owner):
    """Empties the running office."""
    empty(owner)
    return owner


def empty(c: psycopg.Connection) -> None:
    c.execute("truncate office.documents, office.files, office.suppliers, office.collected, office.spend, office.health, office.history")


class Fake:
    """A stand-in for an outside service. answer(method, path, body) -> (status, json or bytes)"""

    def __init__(self, at: tuple[str, int] = ("127.0.0.1", 0)) -> None:
        fake, self.seen, self.answer = self, [], lambda *a: (200, {})

        class Handler(BaseHTTPRequestHandler):
            def work(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode("utf-8", "replace")
                fake.seen.append((self.command, self.path, body))
                status, out = fake.answer(self.command, self.path, body)
                data = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                self.send_header("content-type", "text/event-stream" if data.startswith(b"event:") else "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = work

            def log_message(self, *a: object) -> None:
                pass

        self.server = ThreadingHTTPServer(at, Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = Fake()
    yield f
    f.server.shutdown()


class Claude(Fake):
    """Answers like the Claude API: first the kind, then the fields. second: what it says about the grey version of a picture."""

    def __init__(self, at: tuple[str, int] = ("127.0.0.1", 0)) -> None:
        super().__init__(at)
        self.reset()

    def reset(self) -> None:
        self.kind, self.fields, self.second, self.status, self.stop, self.seen[:] = "invoice", INVOICE, None, 200, "end_turn", []
        self.answer = self.speak

    def speak(self, method: str, path: str, body: str) -> tuple[int, object]:
        if self.status != 200:
            return self.status, {"type": "error", "error": {"type": "x", "message": "no"}}
        asked = json.loads(body)
        form = asked["output_config"]["format"]["schema"]["properties"]
        pictures = [c["source"]["data"] for c in asked["messages"][0]["content"] if c["type"] == "image"]
        grey = bool(pictures) and grey_picture(pictures[0])
        out = {"kind": self.kind, "what": "a test"} if "kind" in form else self.second if self.second and grey else self.fields
        events = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 2000, "output_tokens": 1}}}),
                  ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                  ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": json.dumps(out)}}), ("content_block_stop", {"index": 0}),
                  ("message_delta", {"delta": {"stop_reason": self.stop, "stop_sequence": None}, "usage": {"output_tokens": 400}}), ("message_stop", {})]
        return 200, "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n" for n, d in events).encode()


def grey_picture(b64: str) -> bool:
    import base64

    r, _, b = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB").getpixel((3, 3))
    return abs(r - b) < 6


@pytest.fixture
def claude(monkeypatch):
    c = Claude()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", c.url)
    yield c
    c.server.shutdown()


def photo(text: str = "one") -> bytes:
    """A coloured picture, so the grey second version can be told apart."""
    img = Image.new("RGB", (400, 500), (250, 225, 170))
    ImageDraw.Draw(img).text((40, 40), text, fill=(20, 20, 60))
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Office:
    def __init__(self, **extra: str) -> None:
        port = free_port()
        self.url = f"http://127.0.0.1:{port}"
        env = {**os.environ, "PUBLIC_URL": self.url, "PORT": str(port), "PYTHONPATH": str(ROOT), "DATABASE_URL": RUNNING, "TELEGRAM_TOKEN": "", **extra}
        self.process = subprocess.Popen([sys.executable, "-m", "office.app"], env=env, cwd=ROOT)
        for _ in range(150):
            try:
                if httpx.get(self.url + "/healthz", timeout=20).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise RuntimeError("the office did not start")

    def browser(self, who: str = "") -> httpx.Client:
        c = httpx.Client(base_url=self.url, headers={"X-Office": "1"}, timeout=30)
        if who:
            r = c.post("/api/login", json={"email": f"{who}@cobblewick.example", "password": f"correct horse {who}"})
            assert r.status_code == 200, r.text
        return c


@pytest.fixture(scope="session")
def office(owner):
    """The office with a stand-in for Claude and three people: fay sees finance, paul sees CVs, olive sees all."""
    from office.web import hash_password

    owner.execute("truncate office.users cascade")
    for who, sees in (("fay", "finance"), ("paul", "people"), ("olive", "all")):
        owner.execute("insert into office.users (email, name, sees, password_hash) values (%s, %s, %s, %s)", (f"{who}@cobblewick.example", who.title(), sees, hash_password("correct horse " + who)))
    c = Claude()
    o = Office(ANTHROPIC_BASE_URL=c.url)
    o.claude = c
    yield o
    o.process.terminate()


def wait(client: httpx.Client, doc_id: int) -> dict:
    for _ in range(150):
        d = client.get(f"/api/documents/{doc_id}").json()
        if d.get("status") not in ("queued", "reading"):
            return d
        time.sleep(0.1)
    raise AssertionError(f"still waiting: {d}")


def send(client: httpx.Client, data: bytes, name: str = "scan.jpg") -> dict:
    r = client.post("/api/documents", files={"files": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()["added"][0]
