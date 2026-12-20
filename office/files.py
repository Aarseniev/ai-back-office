"""Opens the files people send: PDF, photos and Word CVs. Everything here treats the file as untrusted."""

import io
import re
import threading
import zipfile
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from . import config

Image.MAX_IMAGE_PIXELS = 60_000_000
PDFIUM = threading.RLock()  # PDFium may only be used by one thread at a time
TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


class BadFile(Exception):
    """The file cannot be read. The message is for the person who sent it."""


@dataclass
class Opened:
    type: str
    pages: int
    text: str  # the text inside the file. Empty for scans and photos


def sniff(data: bytes) -> str:
    """The type from the content. The file name is not trusted."""
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"PK\x03\x04" and b"word/" in data:
        return "docx"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        raise BadFile("This is an iPhone HEIC photo. Please send it as JPG or PDF.")
    raise BadFile("This file type is not supported. Please send a PDF, JPG, PNG or a Word CV.")


def open_file(data: bytes) -> Opened:
    if not data:
        raise BadFile("The file is empty.")
    if len(data) > config.MAX_MB * 1_000_000:
        raise BadFile(f"The file is larger than {config.MAX_MB} MB.")
    kind = sniff(data)
    if kind == "docx":
        return Opened(kind, 1, docx_text(data))
    if kind != "pdf":
        picture(data)
        return Opened(kind, 1, "")
    with PDFIUM:
        pdf = load(data)
        try:
            n = len(pdf)
            if not n:
                raise BadFile("The PDF has no pages.")
            if n > config.MAX_PAGES:
                raise BadFile(f"The PDF has {n} pages. The limit is {config.MAX_PAGES}.")
            text = "\n".join(page.get_textpage().get_text_bounded() for page in pdf)
        except pdfium.PdfiumError as e:
            raise BadFile("The PDF is damaged and could not be opened.") from e
        finally:
            pdf.close()
    return Opened(kind, n, text if len(re.sub(r"\W", "", text)) > 40 else "")


def load(data: bytes) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise BadFile("The PDF is locked with a password. Please send it without one.") from e
        raise BadFile("The PDF is damaged and could not be opened.") from e


def picture(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"])
        img.load()
        return ImageOps.exif_transpose(img).convert("RGB")
    except Exception as e:
        raise BadFile("The picture is damaged and could not be opened.") from e


def docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("word/document.xml").file_size > 5_000_000:
                raise BadFile("The Word file is too long.")
            xml = z.read("word/document.xml")
        if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
            raise BadFile("The Word file is damaged and could not be opened.")
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        lines = []
        root = ElementTree.fromstring(xml)  # noqa: S314  (no DOCTYPE, so no entities)
        for p in root.iter(w + "p"):
            lines.append("".join(t.text or "" if t.tag == w + "t" else "\t" for t in p.iter() if t.tag in (w + "t", w + "tab")))
        text = "\n".join(lines).strip()
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError) as e:
        raise BadFile("The Word file is damaged and could not be opened.") from e
    if not text:
        raise BadFile("The Word file has no text.")
    return text[:60_000]


def jpeg(img: Image.Image, longest: int, quality: int = 85) -> bytes:
    img.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality)
    return out.getvalue()


def page_image(data: bytes, kind: str, page: int, longest: int = 1600) -> bytes:
    if kind == "pdf":
        with PDFIUM:
            pdf = load(data)
            try:
                p = pdf[page]
                img = p.render(scale=min(longest / max(p.get_size()), 4)).to_pil().convert("RGB")
            finally:
                pdf.close()
    else:
        img = picture(data)
    return jpeg(img, longest)


def clear_image(data: bytes, kind: str, page: int) -> bytes:
    """A second version of the same page for the second reading: grey, stronger contrast, another size."""
    img = picture(page_image(data, kind, page, 2200))
    return jpeg(ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1).convert("RGB"), 1400, 90)


def tight(text: str) -> str:
    return re.sub(r"[^\w]", "", text).lower()


Words = list[tuple[str, list[float]]]
seen: dict[tuple[str, int], Words] = {}


def words(sha: str, data: bytes, page: int) -> Words:
    """Words of a PDF page with their place in percent of the page."""
    if (sha, page) in seen:
        return seen[sha, page]
    out: Words = []
    with PDFIUM:
        pdf = load(data)
        try:
            p = pdf[page]
            wide, high = p.get_size()
            tp = p.get_textpage()
            text, start = tp.get_text_range(), None
            for i in range(min(len(text), tp.count_chars()) + 1):
                if i < len(text) and not text[i].isspace():
                    start = i if start is None else start
                elif start is not None:
                    boxes = [tp.get_charbox(j) for j in range(start, i)]
                    x0, y0, x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
                    out.append((text[start:i], [round(v, 2) for v in (x0 / wide * 100, (1 - y1 / high) * 100, (x1 - x0) / wide * 100, (y1 - y0) / high * 100)]))
                    start = None
        finally:
            pdf.close()
    while len(seen) > 100:
        seen.pop(next(iter(seen)), None)
    seen[sha, page] = out
    return out


def find(sha: str, data: bytes, pages: int, values: dict[str, list[str]]) -> dict[str, Any]:
    """Where each value is printed, so the review page can mark it. values: field -> ways it can be written."""
    found: dict[str, Any] = {}
    for page in range(min(pages, 5)):
        items = words(sha, data, page)
        plain = [tight(w) for w, _ in items]
        for name, ways in values.items():
            if name in found:
                continue
            for want in filter(None, map(tight, ways)):
                if hit := match(plain, want):
                    boxes = [items[i][1] for i in hit]
                    x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
                    found[name] = {"page": page, "box": [x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y]}
                    break
    return found


def match(plain: list[str], want: str) -> list[int]:
    """The last place where these words stand together. Totals are usually at the bottom."""
    for start in range(len(plain) - 1, -1, -1):
        joined, i = "", start
        while i < len(plain) and len(joined) < len(want) and i - start < 12:
            joined += plain[i]
            i += 1
        if plain[start] and joined == want:
            return list(range(start, i))
    return []
