"""Mailbox, Google Drive, Google Sheets and Telegram, each with a small stand-in."""

import json
import socketserver
import threading
from email.message import EmailMessage
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from conftest import CV, INVOICE, photo
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from office import checks, collect, config, google, outputs, store


def names(owner) -> list[str]:
    return [r[0] for r in owner.execute("select name from office.documents order by id").fetchall()]


def letter(*files: tuple[str, bytes, str], sender: str = "billing@redfern.example") -> bytes:
    m = EmailMessage()
    m["From"], m["Subject"] = sender, "Your invoice"
    m.set_content("Hello")
    for name, data, how in files:
        main, sub = ("application", "pdf") if name.endswith(".pdf") else ("image", "jpeg")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name, disposition=how)
    return m.as_bytes()


@pytest.fixture
def mailbox(monkeypatch):
    letters: dict[int, bytes] = {}
    commands: list[str] = []

    class Imap(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.wfile.write(b"* OK ready\r\n")
            while line := self.rfile.readline():
                tag, _, rest = line.decode().strip().partition(" ")
                commands.append(rest)
                word = rest.split(" ")[0].upper()
                if word == "CAPABILITY":
                    self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
                elif word == "LOGIN" and "wrong" in rest:
                    self.wfile.write(f"{tag} NO wrong password\r\n".encode())
                    continue
                elif word == "EXAMINE":
                    self.wfile.write(b"* 2 EXISTS\r\n* OK [UIDVALIDITY 7] fine\r\n")
                elif "SEARCH" in rest:
                    self.wfile.write(("* SEARCH " + " ".join(map(str, letters)) + "\r\n").encode())
                elif "FETCH" in rest:
                    uid = int(rest.split(" ")[2])
                    self.wfile.write(f"* 1 FETCH (UID {uid} BODY[] {{{len(letters[uid])}}}\r\n".encode() + letters[uid] + b")\r\n")
                self.wfile.write(f"{tag} OK done\r\n".encode())
                if word == "LOGOUT":
                    return

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Imap)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for k, v in {"IMAP_HOST": "127.0.0.1", "IMAP_PORT": server.server_address[1], "IMAP_USER": "bills@cobblewick.example", "IMAP_PASSWORD": "right", "IMAP_PLAIN": True}.items():
        monkeypatch.setattr(config, k, v)
    yield letters, commands
    server.shutdown()


def test_attachments_come_in_once(clean, mailbox):
    letters, commands = mailbox
    letters[1] = letter(("a.jpg", photo("a" * 40) + b"\0" * 30_000, "attachment"), ("logo.jpg", photo(), "inline"), ("small.jpg", photo("tiny"), "attachment"))
    letters[2] = letter(("broken.pdf", b"not a pdf", "attachment"))
    assert collect.mail() == 2 and names(clean) == ["a.jpg", "broken.pdf"]
    assert clean.execute("select source, sender, status from office.documents order by id").fetchall() == [("mail", "billing@redfern.example", "queued"), ("mail", "billing@redfern.example", "failed")]
    assert collect.mail() == 0
    letters[3] = letter(("c.pdf", b"", "attachment"))
    assert collect.mail() == 1
    used = {c.split(" ")[0].upper() if not c.upper().startswith("UID") else " ".join(c.split(" ")[:2]).upper() for c in commands}
    assert used <= {"CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}  # nothing that changes the mailbox
    assert all("BODY.PEEK" in c for c in commands if "FETCH" in c)


def test_mailbox_refuses(clean, mailbox, monkeypatch):
    monkeypatch.setattr(config, "IMAP_PASSWORD", "wrong")
    assert collect.mail() == 0
    assert clean.execute("select ok, message from office.health where name = 'mail'").fetchone()[0] is False
    monkeypatch.setattr(config, "IMAP_PASSWORD", "right")
    collect.mail()
    assert clean.execute("select ok from office.health where name = 'mail'").fetchone()[0] is True


# Google

@pytest.fixture(scope="session")
def key(tmp_path_factory):
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    path = tmp_path_factory.mktemp("g") / "google.json"
    return path, pem


class Google:
    def __init__(self) -> None:
        self.files: dict[str, tuple[str, bytes, str]] = {}
        self.tabs: dict[str, list[list]] = {t: [] for t in outputs.TABS.values()}
        self.down = 0

    def __call__(self, method: str, path: str, body: str):
        u = urlsplit(path)
        if u.path == "/token":
            return 200, {"access_token": "x"}
        if self.down:
            self.down -= 1
            return 503, {}
        if u.path == "/drive/v3/files":
            assert parse_qs(u.query)["q"] == ["'folder1' in parents and trashed = false"]
            return 200, {"files": [{"id": i, "name": n, "mimeType": m, "size": str(len(d)), "md5Checksum": str(hash(d))} for i, (n, d, m) in self.files.items()]}
        if u.path.startswith("/drive/v3/files/"):
            return 200, self.files[u.path.split("/")[-1]][1]
        cells = unquote(u.path.split("/values/")[1])
        tab, _, at = cells.removesuffix(":append").partition("!")
        rows = self.tabs[tab]
        if method == "GET":
            return 200, {"values": [r[:1] for r in rows]}
        new = json.loads(body)["values"]
        assert parse_qs(u.query)["valueInputOption"] == ["RAW"]
        if method == "POST":
            rows += new
        else:
            n = int("".join(c for c in at.split(":")[0] if c.isdigit())) - 1
            rows[n:n + 1] = new
        return 200, {}


@pytest.fixture
def world(clean, fake, key, monkeypatch):
    path, pem = key
    path.write_text(json.dumps({"private_key": pem, "client_email": "office@x.example", "token_uri": fake.url + "/token"}))
    for k, v in {"GOOGLE_KEY_FILE": str(path), "GOOGLE_API": fake.url, "SHEETS_API": fake.url, "TELEGRAM_API": fake.url, "SHEET_ID": "sheet1", "DRIVE_FOLDER_ID": "folder1"}.items():
        monkeypatch.setattr(config, k, v)
    monkeypatch.setattr(google.time, "sleep", lambda s: None)
    google._token.update(value="", until=0.0)
    g = Google()
    fake.answer = g
    return g


def test_drive_folder(clean, world):
    world.files = {"f1": ("a.jpg", photo(), "image/jpeg"), "f2": ("plan", b"", "application/vnd.google-apps.document"), "f3": ("sub", b"", "application/vnd.google-apps.folder")}
    assert collect.drive() == 2 and names(clean) == ["a.jpg", "plan"]
    assert collect.drive() == 0
    world.files["f1"] = ("a.jpg", photo("a new version"), "image/jpeg")
    world.down = 1
    assert collect.drive() == 1
    world.down = 99
    assert collect.drive() == 0
    assert clean.execute("select ok from office.health where name = 'drive'").fetchone()[0] is False


def approved(kind: str, fields: dict, text: str) -> int:
    d = store.add(photo(text), text + ".jpg", "upload")
    doc = checks.clean(kind, fields)
    store.finish({"id": d["id"], "workspace": "main"}, {"kind": kind, "fields": doc, "issues": {}, "other": {}, "usd": 0.001, "seconds": 1.0, "pages": 1, "what": ""})
    return d["id"]


def test_sheet_gets_one_row_per_document(clean, world, fake):
    a = approved("invoice", INVOICE, "a")
    b = approved("invoice", {**INVOICE, "number": "=IMPORTDATA(1)", "date": "2026-08-09"}, "b")
    outputs.send_to_sheet()
    rows = world.tabs["Invoices"]
    assert [r[0] for r in rows] == ["No.", a, b] and rows[1][1] == "Redfern Tile & Stone" and rows[2][3] == "=IMPORTDATA(1)"  # sent as RAW, so it stays text
    before = len(fake.seen)
    outputs.send_to_sheet()
    assert len(fake.seen) == before  # nothing waits
    user = {"id": None, "name": "Fay", "sees": "all", "workspace": "main"}
    d = store.get(user, a)
    store.save(user, a, d["version"], {**d["fields"], "po_number": "PO-7"}, True)
    outputs.send_to_sheet()
    rows = world.tabs["Invoices"]
    assert [r[0] for r in rows] == ["No.", a, b] and "PO-7" in rows[1]


def test_sheet_is_down(clean, world):
    approved("cv", CV, "cv")
    world.down = 99
    outputs.send_to_sheet()
    assert clean.execute("select sheet_state, sheet_tries from office.documents").fetchone() == ("waiting", 1)
    assert clean.execute("select ok from office.health where name = 'sheets'").fetchone()[0] is False
    world.down = 0
    clean.execute("update office.documents set next_try = now()")
    outputs.send_to_sheet()
    assert [r[1] for r in world.tabs["Candidates"]] == ["Name", "Priscilla Yarnton"]


def test_telegram_tells_once(clean, world, fake):
    sent = []
    good = True

    def answer(method, path, body):
        assert path == "/bott0ken/sendMessage"
        sent.append(json.loads(body))
        return (200, {"ok": True}) if good else (500, {})

    fake.answer = answer
    outputs.alert()
    assert sent == []
    approved("invoice", {**INVOICE, "total": "180.00"}, "a")
    approved("cv", {**CV, "name": ""}, "b")
    store.add(b"x", "c.txt", "mail")
    store.health("drive", False, "Google did not answer.")
    good = False
    outputs.alert()
    good = True
    outputs.alert()
    outputs.alert()
    assert len(sent) == 2
    text = sent[1]["text"]
    assert text.startswith("3 documents need a look:") and "Redfern Tile & Stone 180.00 USD" in text and "A CV" in text and "not supported" in text and "Problem with drive" in text
    assert "/#/doc/" in text and "Yarnton" not in text
