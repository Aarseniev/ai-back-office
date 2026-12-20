"""Uses the installed office like a person does: python check.py all|read|empty|blocked"""

import io
import os
import sys
import time

import httpx2 as httpx
from PIL import Image, ImageDraw

what = sys.argv[1]
web = httpx.Client(base_url="https://localhost", verify=False, headers={"X-Office": "1"}, timeout=30)
r = web.post("/api/login", json={"email": "dana@cobblewick.example", "password": os.environ["PASSWORD"]})
if what == "blocked":
    assert r.status_code == 401, r.text
    sys.exit(print("ok, blocked"))
assert r.status_code == 200, r.text
if what == "all":
    img = Image.new("RGB", (400, 500), (250, 225, 170))
    ImageDraw.Draw(img).text((40, 40), "Invoice", fill=(20, 20, 60))
    out = io.BytesIO()
    img.save(out, "JPEG")
    d = web.post("/api/documents", files={"files": ("a.jpg", out.getvalue())}).json()["added"][0]
    for _ in range(60):
        d = web.get(f"/api/documents/{d['id']}").json()
        if d["status"] not in ("queued", "reading"):
            break
        time.sleep(1)
    assert d["status"] == "done", d
    saved = web.put(f"/api/documents/{d['id']}", json={"fields": {**d["fields"], "po_number": "PO-7"}, "version": d["version"], "done": True})
    assert saved.status_code == 200, saved.text
    assert web.get("/api/export/excel").content[:2] == b"PK"
docs = web.get("/api/documents").json()["documents"]
assert len(docs) == (0 if what == "empty" else 1), docs
if docs:
    assert b"PO-7" in web.get("/api/export/invoice").content
    assert web.get(f"/api/documents/{docs[0]['id']}/page/0").content[:2] == b"\xff\xd8"
print("ok,", what)
