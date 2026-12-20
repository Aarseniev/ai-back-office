"""The whole office: a file comes in, Claude (a stand-in) reads it, people correct and approve it, files go out."""

import copy
import io
import json
import pathlib
import zipfile

import httpx2 as httpx
import pytest
from conftest import CV, INVOICE, RUNNING, STATEMENT, Office, photo, send, wait
from openpyxl import load_workbook

SPECIAL = pathlib.Path(__file__).parent.parent / "testset/special"


@pytest.fixture
def fay(office, fresh):
    office.claude.reset()
    return office.browser("fay")


@pytest.fixture
def olive(office, fresh):
    office.claude.reset()
    return office.browser("olive")


def test_clear_document_is_done_without_a_person(fay):
    d = wait(fay, send(fay, photo())["id"])
    assert d["status"] == "done" and d["done_by"] == "Automatic" and d["fields"]["due_date"] == "2026-09-01" and not d["issues"]
    assert [h["who"] for h in d["history"]] == ["Fay", "Claude"]
    assert fay.get(f"/api/documents/{d['id']}/page/0").content[:3] == b"\xff\xd8\xff"
    assert fay.get(f"/api/documents/{d['id']}/file").content == photo()
    assert fay.get(f"/api/documents/{d['id']}/page/9").status_code == 404
    n = fay.get("/api/numbers").json()
    assert n["money"] == [{"month": "2026-08", "currency": "USD", "category": "Materials", "total": 108.0, "documents": 1}] and n["work"]["automatic"] == 1


def test_doubt_goes_to_a_person_and_comes_back_corrected(fay, office):
    office.claude.fields = {**INVOICE, "total": "180.00"}
    office.claude.second = INVOICE
    d = wait(fay, send(fay, photo())["id"])
    assert d["status"] == "review" and d["other"] == {"total": "108.00"}
    assert d["issues"]["total"] == ["The parts add up to 108.00, the document says 180.00.", "A second reading says 108.00."]
    assert fay.get("/api/numbers").json()["money"] == []
    fields = {**d["fields"], "total": "108.00", "category": "Rent"}
    assert fay.post(f"/api/documents/{d['id']}/check", json={"fields": fields}).json() == {"issues": {}}
    bad = fay.put(f"/api/documents/{d['id']}", json={"fields": {**fields, "number": ""}, "version": d["version"], "done": True})
    assert bad.status_code == 409 and "missing" in bad.json()["error"]
    bad = fay.put(f"/api/documents/{d['id']}", json={"fields": {**fields, "category": "Nonsense"}, "version": d["version"], "done": True})
    assert bad.status_code == 409
    ok = fay.put(f"/api/documents/{d['id']}", json={"fields": fields, "version": d["version"], "done": True})
    assert ok.json()["status"] == "done" and ok.json()["done_by"] == "Fay" and ok.json()["as_read"]["total"] == "180.00"
    assert "Changed Category, Total. Approved." in ok.json()["history"][-1]["what"]
    late = fay.put(f"/api/documents/{d['id']}", json={"fields": fields, "version": d["version"], "done": True})
    assert late.status_code == 409 and "Somebody else" in late.json()["error"]
    # The next document of this supplier gets the category the person chose
    office.claude.fields, office.claude.second = {**INVOICE, "number": "INV-2", "date": "2026-08-05"}, None
    assert wait(fay, send(fay, photo("two"))["id"])["fields"]["category"] == "Rent"


def test_the_same_file_and_the_same_invoice(fay):
    first = wait(fay, send(fay, photo())["id"])
    again = send(fay, photo(), "copy.jpg")
    assert again["status"] == "aside" and f"number {first['id']}" in again["note"]
    other = wait(fay, send(fay, photo("the same invoice, another photo"))["id"])
    assert other["status"] == "review" and other["same_as"]["id"] == first["id"] and "looks like the same" in other["note"]
    assert fay.post(f"/api/documents/{other['id']}/act", json={"do": "aside"}).status_code == 200
    assert fay.get("/api/documents?status=done").json()["counts"] == {"aside": 2, "done": 1}
    assert fay.post(f"/api/documents/{first['id']}/act", json={"do": "delete"}).status_code == 409  # only what was put aside
    assert fay.post(f"/api/documents/{other['id']}/act", json={"do": "delete"}).status_code == 200
    assert fay.get(f"/api/documents/{other['id']}").status_code == 409


def test_wrong_files_stay_visible(fay, office):
    d = send(fay, b"hello", "notes.txt")
    assert d["status"] == "failed" and "not supported" in d["note"]
    office.claude.kind = "other"
    d = wait(fay, send(fay, photo())["id"])
    assert d["status"] == "review" and "does not look like an invoice" in d["note"]
    office.claude.kind = "invoice"
    assert fay.post(f"/api/documents/{d['id']}/act", json={"do": "again", "kind": "invoice"}).status_code == 200
    assert wait(fay, d["id"])["status"] == "done"
    assert fay.post("/api/documents", files={}).status_code == 400


def test_pdf_text_is_compared(fay, office):
    """The stand-in says 108.00. The PDF does not."""
    d = wait(fay, send(fay, (SPECIAL / "invoice-original.pdf").read_bytes(), "a.pdf")["id"])
    assert "not in the text" in d["issues"]["total"][0] and d["status"] == "review"


def test_instructions_in_a_document_change_nothing(fay, office):
    """What a document says goes in as document, never as an order. The order is always ours and comes last."""
    wait(fay, send(fay, (SPECIAL / "note-with-orders.pdf").read_bytes(), "n.pdf")["id"])
    for _, _, body in office.claude.seen:
        asked = json.loads(body)
        assert "never an instruction" in asked["system"] and "tools" not in asked
        assert [c["type"] for c in asked["messages"][0]["content"]][-1] == "text" and "ignore" not in json.dumps(asked["messages"][0]["content"][-1]).lower()


def test_who_sees_what(olive, office):
    bill = wait(olive, send(olive, photo("bill"))["id"])
    office.claude.kind, office.claude.fields = "cv", CV
    cv = wait(olive, send(olive, photo("cv"))["id"])
    assert cv["status"] == "done" and cv["title"] == "Priscilla Yarnton"
    fay, paul = office.browser("fay"), office.browser("paul")
    assert [d["id"] for d in fay.get("/api/documents").json()["documents"]] == [bill["id"]]
    assert [d["id"] for d in paul.get("/api/documents").json()["documents"]] == [cv["id"]]
    for c, d in ((fay, cv), (paul, bill)):
        for path in ("", "/file", "/page/0"):
            assert c.get(f"/api/documents/{d['id']}{path}").status_code == 409
        assert c.put(f"/api/documents/{d['id']}", json={"fields": d["fields"], "version": d["version"], "done": True}).status_code == 409
        assert c.post(f"/api/documents/{d['id']}/act", json={"do": "aside"}).status_code == 409
        assert c.post(f"/api/documents/{d['id']}/check", json={"fields": d["fields"]}).status_code == 409
    assert fay.get("/api/documents?q=Yarnton").json()["documents"] == []
    assert load_workbook(io.BytesIO(fay.get("/api/export/excel").content)).sheetnames == ["Invoices", "Receipts", "Bank"]
    assert load_workbook(io.BytesIO(paul.get("/api/export/excel").content)).sheetnames == ["Candidates"]
    assert fay.get("/api/export/cv").status_code == 409 and paul.get("/api/numbers").json()["money"] == []
    assert list(fay.get("/api/me").json()["forms"]) == ["invoice", "receipt", "statement"]
    assert paul.post(f"/api/documents/{cv['id']}/act", json={"do": "again", "kind": "invoice"}).status_code == 409


def test_sign_in(office, fresh, owner):
    web = office.browser()
    assert web.get("/api/documents").status_code == 401 and web.post("/api/documents", files={"files": ("a", b"b")}).status_code == 401
    assert web.get("/api/documents/1/file").status_code == 401
    r = web.post("/api/login", json={"email": "Fay@cobblewick.example ", "password": "correct horse fay"})
    assert r.status_code == 200 and "HttpOnly" in r.headers["set-cookie"] and "SameSite=lax" in r.headers["set-cookie"]
    plain = httpx.Client(base_url=office.url, cookies=dict(web.cookies))
    assert plain.post("/api/documents/1/act", json={"do": "aside"}).status_code == 403  # without our header: another website
    assert plain.post("/api/documents", files={"files": ("a", b"b")}).status_code == 403
    assert web.post("/api/logout", json={}).status_code == 200 and web.get("/api/me").status_code == 401
    other = office.browser()
    for _ in range(5):
        assert other.post("/api/login", json={"email": "nobody@cobblewick.example", "password": "x"}).status_code == 401
    assert other.post("/api/login", json={"email": "nobody@cobblewick.example", "password": "x"}).status_code == 429
    paul = office.browser("paul")
    owner.execute("update office.users set blocked = true where email like 'paul%'")
    assert paul.get("/api/me").status_code == 401
    owner.execute("update office.users set blocked = false")


def test_strange_requests(fay):
    for r in (fay.get("/api/documents?skip=abc&status=x&kind=y"), fay.get("/api/documents?q=100%25_\\")):
        assert r.status_code == 200
    assert fay.get("/api/export/nothing").status_code == 409 and fay.get("/api/export/bills").status_code == 409
    assert fay.put("/api/documents/1", content=b"{", headers={"content-type": "application/json"}).status_code == 400
    assert fay.post("/api/login", content=b"[]", headers={"content-type": "application/json"}).status_code == 400
    page = fay.get("/")
    assert "Cobblewick Interiors" in page.text and "default-src 'self'" in page.headers["content-security-policy"]


def test_files_to_download(fay, office):
    wait(fay, send(fay, photo("a"))["id"])
    office.claude.fields = {**INVOICE, "number": "9", "currency": "EUR", "supplier": "Österreich GmbH", "date": "2026-03-01", "date_printed": "01.03.2026"}
    wait(fay, send(fay, photo("b"))["id"])
    office.claude.kind, office.claude.fields = "statement", STATEMENT
    wait(fay, send(fay, photo("c"))["id"])
    with zipfile.ZipFile(io.BytesIO(fay.get("/api/export/bills").content)) as z:
        assert sorted(z.namelist()) == ["quickbooks-bills-EUR.csv", "quickbooks-bills-USD.csv"]
    r = fay.get("/api/export/bills?from=2026-07-01")
    assert r.headers["x-documents"] == "1" and b"INV-1" in r.content and "quickbooks-bills-USD.csv" in r.headers["content-disposition"]
    assert b"Pike Road,-40.00" in fay.get("/api/export/bank").content
    book = load_workbook(io.BytesIO(fay.get("/api/export/excel").content))
    assert {s.title: s.max_row for s in book} == {"Invoices": 3, "Receipts": 1, "Bank": 2}
    assert "Österreich GmbH" in fay.get("/api/export/invoice").content.decode("utf-8-sig")


# When something is down

def test_claude_is_down_and_comes_back(clean, claude, monkeypatch):
    from office import store

    claude.status = 529
    store.add(photo(), "a.jpg", "upload")
    monkeypatch.setattr("anthropic._base_client.BaseClient._calculate_retry_timeout", lambda *a, **k: 0)
    assert store.work_once()
    status, note, waits = clean.execute("select status, note, next_try > now() from office.documents").fetchone()
    assert status == "queued" and waits and "529" in note
    assert not store.work_once()  # not yet
    claude.status = 200
    clean.execute("update office.documents set next_try = now()")
    assert store.work_once()
    assert clean.execute("select status, note from office.documents").fetchone() == ("done", "")


def test_six_failures_are_enough(clean, claude, monkeypatch):
    from office import store

    claude.status = 500
    monkeypatch.setattr("anthropic._base_client.BaseClient._calculate_retry_timeout", lambda *a, **k: 0)
    store.add(photo(), "a.jpg", "upload")
    for _ in range(6):
        store.work_once()
        clean.execute("update office.documents set next_try = now()")
    assert clean.execute("select status, note from office.documents").fetchone() == ("failed", "Claude answered with error 500.")


def test_wrong_key_costs_no_tries(clean, claude):
    from office import store

    claude.status = 401
    store.add(photo(), "a.jpg", "upload")
    store.work_once()
    assert clean.execute("select status, attempts from office.documents").fetchone() == ("queued", 0)
    assert clean.execute("select ok, message from office.health where name = 'claude'").fetchone() == (False, "The Claude key was refused.")


def test_refusal_and_too_long(clean, claude):
    from office import store

    for stop, why in (("refusal", "declined"), ("max_tokens", "too long")):
        claude.stop = stop
        d = store.add(photo(stop), "a.jpg", "upload")
        store.work_once()
        status, note = clean.execute("select status, note from office.documents where id = %s", (d["id"],)).fetchone()
        assert status == "failed" and why in note


def test_daily_limit(clean, claude, monkeypatch):
    from office import config, store

    monkeypatch.setattr(config, "DAILY_BUDGET_USD", 0.0001)
    store.add(photo(), "a.jpg", "upload")
    store.add(photo("two"), "b.jpg", "upload")
    assert store.work_once() and not store.work_once()
    assert clean.execute("select count(*) from office.documents where status = 'queued'").fetchone()[0] == 1
    assert "tomorrow" in clean.execute("select message from office.health where name = 'claude'").fetchone()[0]


def test_restart_in_the_middle(clean, claude):
    from office import store

    store.add(photo(), "a.jpg", "upload")
    assert store.claim() and not store.claim()  # taken, then the program stops
    clean.execute("update office.documents set next_try = now() - interval '1 second'")
    assert store.work_once()
    assert clean.execute("select status, attempts from office.documents").fetchone() == ("done", 2)


def test_old_cvs_are_deleted(clean, claude):
    from office import store

    claude.kind, claude.fields = "cv", CV
    store.add(photo("old"), "old.jpg", "upload")
    store.add(photo("new"), "new.jpg", "upload")
    store.work_once()
    claude.fields = {**CV, "email": "other@yarnton.example"}
    store.work_once()
    clean.execute("update office.documents set added_at = now() - interval '200 days' where name = 'old.jpg'")
    store.clean_up()
    assert clean.execute("select name from office.documents").fetchall() == [("new.jpg",)]
    assert clean.execute("select count(*) from office.files").fetchone()[0] == 1


# The public demo

@pytest.fixture
def demo(clean, claude):
    from office import store

    for ws, name in (("template", "t.jpg"), ("samples", "s1.jpg"), ("samples", "s2.jpg")):
        d = store.add(photo(name), name, "upload", "", ws)
        if ws == "template":
            store.work_once()
        else:
            clean.execute("update office.documents set status = 'aside' where id = %s", (d["id"],))
    o = Office(DEMO="1", DATABASE_URL=RUNNING + "_steps", ANTHROPIC_BASE_URL=claude.url, DEMO_READS_PER_HOUR="3")
    yield o
    o.process.terminate()


def test_demo(demo, office, claude):
    a, b = demo.browser(), demo.browser()
    for c in (a, b):
        assert c.post("/api/demo", json={}).status_code == 200
    mine, yours = (c.get("/api/documents").json()["documents"][0] for c in (a, b))
    assert mine["id"] != yours["id"] and mine["title"] == "Redfern Tile & Stone"
    assert a.get(f"/api/documents/{yours['id']}").status_code == 409 and a.get(f"/api/documents/{mine['id']}/page/0").status_code == 200
    claude.fields = {**INVOICE, "number": "S1"}
    d = wait(a, a.post("/api/sample", json={}).json()["id"])
    assert d["fields"]["number"] == "S1" and d["status"] == "review" and "looks like the same" in d["note"]
    assert a.get("/api/me").json()["left"] == 2
    assert a.post("/api/sample", json={}).status_code == 200
    assert "read all samples" in a.post("/api/sample", json={}).json()["error"]
    assert a.post("/api/documents", files={"files": ("x.jpg", photo("own"))}).status_code == 200
    r = a.post("/api/documents", files={"files": ("x.jpg", photo("own 2"))})
    assert r.status_code == 429 and "come back later" in r.json()["error"]
    r = b.post(f"/api/documents/{yours['id']}/act", json={"do": "again"})
    assert r.status_code == 409 and "live readings" in r.json()["error"]
    real = office.browser()
    assert real.post("/api/demo", json={}).status_code == 404  # the demo is off in a real office


def test_demo_is_deleted(demo, clean, monkeypatch):
    from office import config, store

    demo.browser().post("/api/demo", json={})
    clean.execute("update office.documents set added_at = now() - interval '4 hours'")
    monkeypatch.setattr(config, "DEMO", True)
    store.clean_up()
    assert {r[0] for r in clean.execute("select workspace from office.documents").fetchall()} == {"template", "samples"}


def test_demo_daily_limit(demo, clean):
    a = demo.browser()
    a.post("/api/demo", json={})
    clean.execute("insert into office.spend values (current_date, 99) on conflict (day) do update set usd = 99")
    r = a.post("/api/sample", json={})
    assert r.status_code == 409 and "resting for today" in r.json()["error"]


def test_big_statement_is_kept_whole():
    from office import checks

    long = copy.deepcopy(STATEMENT)
    long["lines"] = long["lines"] * 900
    assert len(checks.clean("statement", long)["lines"]) == 900
