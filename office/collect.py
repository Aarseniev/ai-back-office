"""Collects new documents from a mailbox and a Google Drive folder. Both are only read, never changed."""

import email
import email.policy
import imaplib
import logging
import ssl
from datetime import date, timedelta
from email.message import EmailMessage
from typing import Any

from . import config, db, google, store

log = logging.getLogger("office")
DOCUMENTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".docx", ".heic")


def new(source: str, ref: str) -> bool:
    return not db.row("select 1 from office.collected where source = %s and ref = %s", (source, ref))


def seen(source: str, ref: str) -> None:
    db.rows("insert into office.collected (source, ref) values (%s, %s) on conflict do nothing", (source, ref))


def mail() -> int:
    count = 0
    try:
        if config.IMAP_PLAIN:
            box: imaplib.IMAP4 = imaplib.IMAP4(config.IMAP_HOST, config.IMAP_PORT, timeout=30)
        else:
            box = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT, ssl_context=ssl.create_default_context(), timeout=30)
        with box:
            box.login(config.IMAP_USER, config.IMAP_PASSWORD)
            ok, _ = box.select(f'"{config.IMAP_FOLDER}"', readonly=True)
            if ok != "OK":
                raise imaplib.IMAP4.error(f"no folder {config.IMAP_FOLDER}")
            era = (box.response("UIDVALIDITY")[1] or [b""])[0] or b""
            since = date.today() - timedelta(days=14)
            month = "JanFebMarAprMayJunJulAugSepOctNovDec"[since.month * 3 - 3:since.month * 3]
            found = box.uid("SEARCH", "SINCE", f"{since.day}-{month}-{since.year}")[1][0] or b""
            for uid in found.split():
                ref = f"{config.IMAP_USER}|{config.IMAP_FOLDER}|{era.decode()}|{uid.decode()}"
                if not new("mail", ref):
                    continue
                parts: Any = box.uid("FETCH", uid.decode(), "(BODY.PEEK[])")[1]
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
                if raw:
                    count += letter(email.message_from_bytes(raw, policy=email.policy.default), ref)  # type: ignore[arg-type]
                    seen("mail", ref)
    except (imaplib.IMAP4.error, OSError) as e:
        log.warning("mailbox: %s", type(e).__name__)
        store.health("mail", False, "The mailbox could not be opened. Check the address, the app password and the folder name.")
    else:
        store.health("mail", True)
    return count


def letter(m: EmailMessage, ref: str) -> int:
    n, sender = 0, str(m.get("From", ""))[:200]
    for i, part in enumerate(m.walk()):
        name = part.get_filename() or ""
        if part.is_multipart() or not (name.lower().endswith(DOCUMENTS) or part.get_content_type() == "application/pdf"):
            continue
        data = part.get_payload(decode=True) or b""
        # Small pictures inside a letter are logos and signatures
        if part.get_content_maintype() == "image" and (len(data) < 25_000 or part.get_content_disposition() == "inline"):
            continue
        if not new("part", f"{ref}|{i}"):
            continue
        store.add(bytes(data), name or "attachment.pdf", "mail", sender)  # type: ignore[arg-type]
        seen("part", f"{ref}|{i}")  # so a letter that was interrupted halfway does not bring its first files twice
        n += 1
    return n


def drive() -> int:
    n = 0
    try:
        for f in google.drive_files():
            ref = f"{f['id']}|{f.get('md5Checksum', '')}"
            if f["mimeType"] == "application/vnd.google-apps.folder" or not new("drive", ref):
                continue
            if f["mimeType"].startswith("application/vnd.google-apps") or int(f.get("size") or 0) > config.MAX_MB * 1_000_000:
                store.add(b"" if f["mimeType"].startswith("application/vnd") else b"x" * (config.MAX_MB * 1_000_000 + 1), f["name"], "drive")
            else:
                store.add(google.drive_file(f["id"]), f["name"], "drive")
            seen("drive", ref)
            n += 1
    except google.GoogleError as e:
        store.health("drive", False, str(e))
    else:
        store.health("drive", True)
    return n
