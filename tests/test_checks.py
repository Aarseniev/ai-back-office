"""The checks that need no AI: numbers, dates, sums, duplicates, files."""

import copy
import io
import pathlib
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from conftest import CV, INVOICE, STATEMENT, photo

from office import checks, files, outputs, store
from office.templates import KINDS, form, schema, type_schema

SPECIAL = pathlib.Path(__file__).parent.parent / "testset/special"
TODAY = date(2026, 12, 20)


def invoice(**change):
    return checks.clean("invoice", {**copy.deepcopy(INVOICE), **change})


@pytest.mark.parametrize(("text", "want"), [
    ("1,234.50", "1234.50"), ("1.234,50", "1234.50"), ("1 234,50 €", "1234.50"), ("$1,234", "1234"), ("1.234.567", "1234567"), ("12.5", "12.5"), ("(12.00)", "-12.00"), ("12.00-", "-12.00"), ("−3,20", "-3.20"), ("0.125", "0.125"),
    ("1'234.50", "1234.50"), ("", None), ("abc", None), ("-", None)])
def test_money(text, want):
    assert checks.money(text) == (None if want is None else Decimal(want))


def test_good_documents_have_no_marks():
    assert checks.check("invoice", invoice(), TODAY) == {}
    assert checks.check("cv", checks.clean("cv", CV), TODAY) == {}
    assert checks.check("statement", checks.clean("statement", STATEMENT), TODAY) == {}


def test_due_date_comes_from_the_terms():
    assert invoice()["due_date"] == "2026-09-01"
    assert invoice(due_date="2026-08-20")["due_date"] == "2026-08-20"


@pytest.mark.parametrize(("change", "field", "why"), [
    ({"total": "180.00"}, "total", "add up to 108.00"), ({"number": ""}, "number", "Missing"), ({"total": "abc"}, "total", "not a number"), ({"date": "2026-13-40"}, "date", "not a date"),
    ({"date": "2027-03-01"}, "date", "future"), ({"date": "2019-03-01"}, "date", "two years"), ({"due_date": "2026-07-01"}, "due_date", "before the invoice date"), ({"currency": "Dollar"}, "currency", "three-letter"),
    ({"tax": "80.00", "total": "180.00"}, "tax", "more than a third"), ({"subtotal": "90.00", "total": "98.00"}, "subtotal", "items add up to 100.00"),
    ({"lines": [{"description": "Tile", "quantity": "3", "unit_price": "25.00", "amount": "100.00"}]}, "lines.0.amount", "3 x 25.00 is 75.00"),
    ({"lines": [{"description": "Tile", "quantity": "", "unit_price": "", "amount": ""}]}, "lines.0.amount", "no amount")])
def test_invoice_marks(change, field, why):
    found = checks.check("invoice", invoice(**change), TODAY)
    assert why in " ".join(found.get(field, [])), found


def test_other_ways_to_add_up():
    assert not checks.check("invoice", invoice(discount="10.00", shipping="5.00", tax="7.60", total="102.60"), TODAY)
    assert not checks.check("invoice", invoice(tax="7.41", total="100.00"), TODAY)  # tax inside the prices
    minus = [{"description": "Tile back", "quantity": "-4", "unit_price": "25.00", "amount": "-100.00"}]
    assert not checks.check("invoice", invoice(subtotal="-100.00", tax="-8.00", total="-108.00", lines=minus), TODAY)


def test_statement_balances():
    s = checks.clean("statement", copy.deepcopy(STATEMENT))
    s["lines"][0]["amount"] = "-4.00"
    found = checks.check("statement", s, TODAY)
    assert "should be 96.00" in found["lines.0.amount"][0] and "add up to 96.00" in found["closing"][0]


def test_day_and_month():
    d = date(2026, 4, 7)
    assert checks.order("04/07/2026", d, "USD") == "" and "mixed up" in checks.order("04/07/2026", d, "GBP")
    assert checks.order("07.04.2026", d, "EUR") == "" and checks.order("April 7, 2026", d, "USD") == "" and checks.order("04/04/2026", d, "GBP") == ""


def test_invented_values_are_found():
    text = "Redfern Tile & Stone INV-1 08/02/2026 Tile 4 25.00 100.00 Subtotal 100.00 Tax 8.00 Total 108.00 Net 30"
    out, _ = checks.after_reading("invoice", invoice(), [], text, None)
    assert out == {}
    out, _ = checks.after_reading("invoice", invoice(total="999.00", number="INV-2"), [], text, None)
    assert set(out) == {"total", "number"} and "not in the text" in out["total"][0]


def test_two_readings():
    out, other = checks.after_reading("invoice", invoice(), ["tax", "unknown thing"], "", invoice(total="103.00", supplier="Redfern Tile & Stone Inc"))
    assert out == {"total": ["A second reading says 103.00."], "tax": ["Hard to read in the document."]} and other == {"total": "103.00"}
    out, _ = checks.after_reading("invoice", invoice(), [], "", invoice(lines=[]))
    assert "found 1 rows, the second 0" in out["lines"][0]


def test_same_document():
    a, b = store.identity("invoice", invoice()), store.identity("invoice", invoice(number="inv 1", supplier="REDFERN TILE & STONE"))
    assert a == b
    assert store.identity("invoice", invoice(number=""))[1] == a[1]
    assert store.identity("invoice", invoice(total="1.00", number="X"))[1] != a[1]


def test_forms_are_valid_for_claude():
    for s in [type_schema(), *(schema(k) for k in KINDS)]:
        assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    assert not any(f["name"].endswith("_printed") for f in form("invoice")["fields"])


# Files

def test_files_are_opened():
    f = files.open_file((SPECIAL / "invoice-original.pdf").read_bytes())
    assert (f.type, f.pages) == ("pdf", 1) and "Penhallow" in f.text
    assert files.open_file(photo()).type == "jpg"


@pytest.mark.parametrize(("data", "why"), [
    (b"", "empty"), (b"hello", "not supported"), (b"%PDF-1.7 broken", "damaged"), (b"\xff\xd8\xffbroken", "damaged"), (b"....ftypheic....", "HEIC"), (b"x" * 15_000_001, "larger than 15 MB")])
def test_bad_files_say_why(data, why):
    with pytest.raises(files.BadFile, match=why):
        files.open_file(data)


def word(xml: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", xml)
    return out.getvalue()


def test_word_files():
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    assert files.open_file(word(f"<w:document {w}><w:p><w:t>Ann</w:t></w:p></w:document>")).text == "Ann"
    with pytest.raises(files.BadFile):
        files.open_file(word('<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'))


def test_value_is_found_on_the_page():
    data = (SPECIAL / "wrong-total.pdf").read_bytes()
    hit = files.find("x", data, 1, {"total": ["1759.60"], "number": ["INV-7205"], "nothing": ["zzz"]})
    assert set(hit) == {"total", "number"} and hit["total"]["page"] == 0
    x, y, w, h = hit["total"]["box"]
    assert 50 < x < 100 and 0 < y < 100 and 0 < w < 30 and 0 < h < 10


# Files that go out

def doc(kind, fields, i=1):
    return {"id": i, "kind": kind, "fields": checks.clean(kind, copy.deepcopy(fields))}


def test_bills_for_quickbooks():
    docs = [doc("invoice", INVOICE), doc("invoice", {**INVOICE, "currency": "GBP", "number": "=1+1", "category": "Rent"}, 2), doc("invoice", {**INVOICE, "total": "-5.00"}, 3)]
    made = dict(outputs.quickbooks_bills(docs))
    usd, gbp = (made[f"quickbooks-bills-{c}.csv"].decode("utf-8-sig").splitlines() for c in ("USD", "GBP"))
    assert usd[0] == "Bill no.,Supplier,Bill Date,Due Date,Account,Line Description,Line Amount,Line Tax Amount,Currency"
    assert usd[1:] == ["INV-1,Redfern Tile & Stone,08/02/2026,09/01/2026,Job Materials,Tile,108.00,,USD"]
    assert gbp[1] == "'=1+1,Redfern Tile & Stone,02/08/2026,01/09/2026,Rent or Lease,Tile,100.00,8.00,GBP"
    assert len(outputs.quickbooks_bills([doc("invoice", INVOICE, i) for i in range(101)])) == 2


def test_bank_rows_for_quickbooks():
    [(name, data)] = outputs.quickbooks_bank([doc("statement", STATEMENT)])
    assert name == "quickbooks-bank-5537-2026-01-31.csv"
    assert data.decode("utf-8-sig").splitlines() == ["Date,Description,Amount", "01/05/2026,Fuel  Pike Road,-40.00"]


def test_excel_is_safe():
    from openpyxl import load_workbook

    head, rows = outputs.table("invoice", [doc("invoice", {**INVOICE, "supplier": '=HYPERLINK("http://x.example")'})])
    s = load_workbook(io.BytesIO(outputs.to_excel([("Invoices", head, rows)])))["Invoices"]
    line = dict(zip([c.value for c in s[1]], s[2], strict=True))
    assert line["Supplier"].value.startswith("'=") and line["Supplier"].data_type == "s"
    assert line["Total"].value == 108.0 and line["Invoice date"].value.date() == date(2026, 8, 2)
