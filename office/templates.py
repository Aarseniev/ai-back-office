"""The document types. To read a new type of document, add one block here: the reading, the form and the tables use it."""

from dataclasses import dataclass, field
from typing import Any

from . import config


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"  # text, date, money, number, choice, list
    hint: str = ""
    required: bool = False
    hidden: bool = False  # used for checks, not shown


@dataclass(frozen=True)
class Kind:
    name: str
    label: str
    group: str  # finance or people: who may see it
    about: str
    fields: list[Field]
    lines_label: str
    lines: list[Field] = field(default_factory=list)


CATEGORY = "what was bought, judged by the items and the seller. " + "; ".join(f"{k}: {v['about']}" for k, v in config.CATEGORIES.items() if v["about"])
DATE_HINT = "YYYY-MM-DD"

KINDS = {k.name: k for k in [
    Kind("invoice", "Invoice", "finance", "a bill from a supplier that has to be paid, also a credit note", [
        Field("supplier", "Supplier", hint="the company that sends the bill, as printed", required=True),
        Field("tax_id", "Tax ID", hint="VAT, EIN or tax number of the supplier"),
        Field("number", "Invoice number", required=True),
        Field("date", "Invoice date", "date", DATE_HINT, True),
        Field("date_printed", "", hint="the invoice date exactly as printed", hidden=True),
        Field("due_date", "Due date", "date", DATE_HINT + ", only if a due date is printed. If only terms are printed, leave empty"),
        Field("terms_days", "", hint="days to pay, if printed as terms like Net 30. Digits only", hidden=True),
        Field("po_number", "Order number", hint="purchase order or customer reference"),
        Field("category", "Category", "choice", CATEGORY, True),
        Field("currency", "Currency", hint="three-letter code", required=True),
        Field("subtotal", "Subtotal", "money", "net amount before discount, shipping and tax"),
        Field("discount", "Discount", "money", "positive number"),
        Field("shipping", "Shipping", "money"),
        Field("tax", "Tax", "money", "all tax together"),
        Field("total", "Total", "money", "the full amount of the invoice. Negative for a credit note", True),
    ], "Items", [
        Field("description", "Description", hint="without the quantity"), Field("quantity", "Qty", "number"),
        Field("unit_price", "Price", "money"), Field("amount", "Amount", "money"),
    ]),
    Kind("receipt", "Receipt", "finance", "proof of a purchase that is already paid, for example from a shop, restaurant or fuel station", [
        Field("supplier", "Shop", hint="as printed", required=True),
        Field("number", "Receipt number"),
        Field("date", "Date", "date", DATE_HINT, True),
        Field("date_printed", "", hint="the date exactly as printed", hidden=True),
        Field("payment", "Paid with", hint="cash or card, with the last 4 digits if printed"),
        Field("category", "Category", "choice", CATEGORY, True),
        Field("currency", "Currency", hint="three-letter code", required=True),
        Field("subtotal", "Subtotal", "money"),
        Field("discount", "Discount", "money", "positive number"),
        Field("tax", "Tax", "money", "all tax together"),
        Field("tip", "Tip", "money"),
        Field("total", "Total", "money", required=True),
    ], "Items", [Field("description", "Description", hint="without the quantity"), Field("quantity", "Qty", "number"), Field("amount", "Amount", "money", "for the whole row")]),
    Kind("cv", "CV", "people", "a resume of a job candidate", [
        Field("name", "Name", required=True), Field("email", "Email"), Field("phone", "Phone"),
        Field("location", "Location", hint="city and country or state, as printed"),
        Field("title", "Current role", hint="the newest job title, or the headline"),
        Field("skills", "Skills", "list", "separated by commas, as written"),
        Field("languages", "Languages", "list", "separated by commas, with the level in brackets if given"),
        Field("education", "Education", "list", "each entry as: degree, school, year. Entries separated by semicolons"),
    ], "Work history", [
        Field("role", "Role"), Field("company", "Company"), Field("start", "From", hint="YYYY-MM, or YYYY"), Field("end", "To", hint="YYYY-MM, YYYY or now"),
    ]),
    Kind("statement", "Bank statement", "finance", "a list of movements on a bank account", [
        Field("bank", "Bank", required=True),
        Field("account", "Account", hint="account number or IBAN as printed"),
        Field("currency", "Currency", hint="three-letter code", required=True),
        Field("start", "From", "date", DATE_HINT), Field("end", "To", "date", DATE_HINT),
        Field("opening", "Opening balance", "money", required=True), Field("closing", "Closing balance", "money", required=True),
    ], "Transactions", [
        Field("date", "Date", "date", DATE_HINT), Field("description", "Description"),
        Field("amount", "Amount", "money", "money out is negative"), Field("balance", "Balance", "money", "only if printed in this row"),
        Field("category", "Category", "choice", "what the movement was for"),
    ]),
]}

SPENDING = [c for c in config.CATEGORIES if c not in ("Salaries", "Customer payment", "Own transfer")]
CHOICES = {"invoice": SPENDING, "receipt": SPENDING, "statement": list(config.CATEGORIES), "cv": []}


def one(kind: str, f: Field) -> dict[str, Any]:
    if f.type == "choice":
        return {"type": "string", "enum": [*CHOICES[kind], ""], "description": f.hint}
    hint = f.hint
    if f.type in ("money", "number"):
        hint = (hint + ". " if hint else "") + "Digits with a point for decimals, no symbols"
    return {"type": "string", **({"description": hint} if hint else {})}


def obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def type_schema() -> dict[str, Any]:
    about = "; ".join(f"{k.name}: {k.about}" for k in KINDS.values())
    return obj({"kind": {"type": "string", "enum": [*KINDS, "other"], "description": about + "; other: anything else, or not readable at all"},
                "what": {"type": "string", "description": "what it is, in two to five simple words"}})


def schema(kind: str) -> dict[str, Any]:
    k = KINDS[kind]
    return obj({
        **{f.name: one(k.name, f) for f in k.fields},
        "lines": {"type": "array", "items": obj({f.name: one(k.name, f) for f in k.lines}), "description": k.lines_label},
        "unsure": {"type": "array", "items": {"type": "string"}, "description": "names of fields you could not read clearly or had to guess. Use lines for the rows"},
    })


def form(kind: str) -> dict[str, Any]:
    """What the review page needs to draw the form."""
    k = KINDS[kind]
    show = lambda fs: [{"name": f.name, "label": f.label, "type": f.type, "required": f.required} for f in fs if not f.hidden]  # noqa: E731
    return {"kind": kind, "label": k.label, "fields": show(k.fields), "lines_label": k.lines_label, "lines": show(k.lines), "choices": CHOICES[kind]}
