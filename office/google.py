"""A small client for Google Drive and Google Sheets with a service account."""

import base64
import json
import threading
import time
from typing import Any
from urllib.parse import quote

import httpx2 as httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from . import config

SCOPES = "https://www.googleapis.com/auth/drive.readonly https://www.googleapis.com/auth/spreadsheets"
_lock = threading.Lock()
_token: dict[str, Any] = {"value": "", "until": 0.0}


class GoogleError(Exception):
    """The message is for people."""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token() -> str:
    with _lock:
        if time.time() < _token["until"]:
            return _token["value"]
        try:
            key = json.loads(open(config.GOOGLE_KEY_FILE, encoding="utf-8").read())
            private: Any = serialization.load_pem_private_key(key["private_key"].encode(), None)
        except (OSError, ValueError, KeyError) as e:
            raise GoogleError("The Google key file is missing or damaged.") from e
        now = int(time.time())
        head = b64(b'{"alg":"RS256","typ":"JWT"}') + "." + b64(json.dumps({"iss": key["client_email"], "scope": SCOPES, "aud": key["token_uri"], "iat": now, "exp": now + 3600}).encode())
        signed = head + "." + b64(private.sign(head.encode(), padding.PKCS1v15(), hashes.SHA256()))
        r = httpx.post(key["token_uri"], data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed}, timeout=15)
        if r.status_code != 200:
            raise GoogleError("Google refused the key of the service account.")
        _token.update(value=r.json()["access_token"], until=now + 3000)
        return _token["value"]


def call(method: str, url: str, **kw: Any) -> httpx.Response:
    for wait in (1, 4, None):
        try:
            r = httpx.request(method, url, headers={"Authorization": f"Bearer {token()}"}, timeout=60, **kw)
        except httpx.HTTPError as e:
            # A write may have arrived, so it is not repeated here. The sender looks for the row first when it tries again.
            if wait is None or method != "GET":
                raise GoogleError("Google did not answer.") from e
        else:
            if r.status_code < 400:
                return r
            if r.status_code in (403, 404):
                raise GoogleError("Google says no. Check that the folder and the sheet are shared with the service account.")
            if wait is None or (method != "GET" and r.status_code != 429):
                raise GoogleError(f"Google answered with error {r.status_code}.")
        time.sleep(wait)
    raise GoogleError("Google did not answer.")


def drive_files() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page = ""
    while True:
        r = call("GET", f"{config.GOOGLE_API}/drive/v3/files", params={
            "q": f"'{config.DRIVE_FOLDER_ID}' in parents and trashed = false", "fields": "nextPageToken, files(id, name, mimeType, size, md5Checksum)",
            "pageSize": "200", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", **({"pageToken": page} if page else {})}).json()
        out += r.get("files", [])
        page = r.get("nextPageToken", "")
        if not page:
            return out


def drive_file(file_id: str) -> bytes:
    return call("GET", f"{config.GOOGLE_API}/drive/v3/files/{quote(file_id, safe='')}", params={"alt": "media", "supportsAllDrives": "true"}).content


def sheet(method: str, cells: str, body: Any = None, **params: str) -> dict[str, Any]:
    return call(method, f"{config.SHEETS_API}/v4/spreadsheets/{config.SHEET_ID}/values/{quote(cells, safe='')}" + (":append" if method == "POST" else ""), params=params, **({"json": body} if body else {})).json()
