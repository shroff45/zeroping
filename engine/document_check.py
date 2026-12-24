# engine/document_check.py
# Are the papers for one late invoice complete, and do they agree with each
# other and with the ledger? Pure functions: no files, no database, no clock.

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from datetime import date

from core.money import format_inr, to_decimal
from core.recovery import CaseDocument, CaseFacts, DocumentCheck, DocumentKind, RecoveryCase

REQUIRED: tuple[DocumentKind, ...] = ("invoice", "purchase_order", "delivery_proof")

# Fields each type of document should show, in the words an owner would use.
_EXPECTED: dict[str, dict[str, str]] = {
    "invoice": {"invoice_no": "invoice number", "client": "client name", "amount": "total amount",
                "issue_date": "invoice date"},
    "purchase_order": {"po_no": "order number", "client": "client name", "amount": "total amount",
                       "po_date": "order date"},
    "delivery_proof": {"delivery_date": "date the goods were received or the work was finished"},
}
UNREAD = "Could not read the "

# Rounding to the rupee is normal on Indian invoices, so less than this is not a difference.
_ONE_RUPEE = to_decimal(1)
# Rates that can explain an order written before GST. They can change, so a match is
# only a warning for the owner to check, never proof.
_GST_RATES = (5, 12, 18, 28, 40)
_COMPANY_WORDS = {"pvt", "private", "p", "ltd", "limited", "llp", "opc", "co", "company", "inc"}


def unread_fields(kind: str, fields: Mapping) -> str | None:
    """A warning naming the fields this type of document should have but does not."""
    names = [label for key, label in _EXPECTED.get(kind, {}).items() if key not in fields]
    return f"{UNREAD}{', '.join(names)}. Please check the file yourself." if names else None


def show_date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _show_money(value) -> str:
    return format_inr(float(value), paise=True)


def _name_key(name: str) -> str:
    # Drop only punctuation and symbols: Hindi vowel signs must stay, or
    # two different names would look the same.
    text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
    text = re.sub(r"^\s*m/s\b\.?", "", text)
    words = "".join(" " if unicodedata.category(c)[0] in "PSZ" else c for c in text).split()
    core = list(words)
    while core and core[-1] in _COMPANY_WORDS:
        core.pop()
    return "".join(core or words)


def same_client(a: str, b: str) -> bool:
    """Same business name, ignoring case, punctuation and endings such as Pvt Ltd or LLP."""
    return _name_key(a) == _name_key(b)


def _number_key(number: object) -> str:
    key = re.sub(r"[^A-Z0-9]", "", str(number).upper())
    return re.sub(r"^PO(?=.)", "", key)          # "PO-118" and "118" are the same order


def _date(doc: CaseDocument, key: str) -> date | None:
    try:
        return date.fromisoformat(str(doc.fields[key]))
    except (KeyError, ValueError):
        return None


def _of_kind(case: RecoveryCase, kind: DocumentKind) -> list[CaseDocument]:
    return [d for d in case.documents if d.kind == kind]


def _ledger_problems(case: RecoveryCase, doc: CaseDocument) -> list[str]:
    """Where an invoice file disagrees with the invoice in the ledger."""
    ledger, f, out = case.invoice, doc.fields, []
    if "amount" in f and abs(to_decimal(f["amount"]) - to_decimal(ledger.amount)) >= _ONE_RUPEE:
        out.append(f"{doc.filename} shows an amount of {_show_money(f['amount'])}, "
                   f"but the ledger says {_show_money(ledger.amount)}.")
    if "client" in f and not same_client(str(f["client"]), ledger.client):
        out.append(f"{doc.filename} is billed to {f['client']}, but the ledger says {ledger.client}.")
    issued = _date(doc, "issue_date")
    if issued and issued != ledger.issue_date:
        out.append(f"{doc.filename} is dated {show_date(issued)}, "
                   f"but the ledger says {show_date(ledger.issue_date)}.")
    if "terms_days" in f and int(f["terms_days"]) != ledger.terms_days:
        out.append(f"{doc.filename} gives {f['terms_days']} days to pay, "
                   f"but the ledger says {ledger.terms_days} days.")
    return out


def _orders_for(doc: CaseDocument, orders: list[CaseDocument]) -> list[CaseDocument]:
    """The purchase orders this document names, or the only order if it names none."""
    if "po_no" not in doc.fields:
        return orders if len(orders) == 1 else []
    key = _number_key(doc.fields["po_no"])
    return [o for o in orders if "po_no" in o.fields and _number_key(o.fields["po_no"]) == key]


def _before_gst(order: CaseDocument, inv: CaseDocument) -> int | None:
    """The GST rate that would turn the order amount into the invoice amount, if any."""
    ordered, billed = to_decimal(order.fields["amount"]), to_decimal(inv.fields["amount"])
    return next((r for r in _GST_RATES if abs(ordered * (100 + r) / 100 - billed) < _ONE_RUPEE), None)


def _short_orders(case: RecoveryCase) -> list[tuple[CaseDocument, CaseDocument]]:
    """(order, invoice) pairs where the order is for less than the invoice."""
    orders = _of_kind(case, "purchase_order")
    return [(order, inv) for inv in _of_kind(case, "invoice") if "amount" in inv.fields
            for order in _orders_for(inv, orders) if "amount" in order.fields
            and to_decimal(inv.fields["amount"]) - to_decimal(order.fields["amount"]) >= _ONE_RUPEE]


def _order_problems(case: RecoveryCase) -> list[str]:
    invoices, orders, out = _of_kind(case, "invoice"), _of_kind(case, "purchase_order"), []
    numbered = [o for o in orders if "po_no" in o.fields]
    for doc in [*invoices, *_of_kind(case, "delivery_proof")]:
        if "po_no" in doc.fields and numbered and len(numbered) == len(orders) and not _orders_for(doc, orders):
            theirs = ", ".join(f"{o.filename} is order {o.fields['po_no']}" for o in numbered)
            out.append(f"{doc.filename} mentions order {doc.fields['po_no']}, but {theirs}.")
    for order, inv in _short_orders(case):
        if _before_gst(order, inv) is None:
            out.append(f"{order.filename} is for {_show_money(order.fields['amount'])}, which is less than "
                       f"{_show_money(inv.fields['amount'])} on {inv.filename}. "
                       "Check if GST or extra work was left out of the order.")
    for order in orders:
        if "client" in order.fields and not same_client(str(order.fields["client"]), case.invoice.client):
            out.append(f"{order.filename} is from {order.fields['client']}, "
                       f"but the ledger says {case.invoice.client}.")
    return out


def _delivery_problems(case: RecoveryCase) -> list[str]:
    orders, out = _of_kind(case, "purchase_order"), []
    invoices = [d for d in _of_kind(case, "invoice") if "invoice_no" in d.fields]
    for doc in _of_kind(case, "delivery_proof"):
        if "invoice_no" in doc.fields and invoices and _number_key(doc.fields["invoice_no"]) not in {
                _number_key(i.fields["invoice_no"]) for i in invoices}:
            theirs = ", ".join(f"{i.filename} is invoice {i.fields['invoice_no']}" for i in invoices)
            out.append(f"{doc.filename} is for invoice {doc.fields['invoice_no']}, but {theirs}.")
        delivered = _date(doc, "delivery_date")
        if delivered is None:
            continue
        if delivered > case.as_of:
            out.append(f"{doc.filename} shows delivery on {show_date(delivered)}, "
                       f"which is after today ({show_date(case.as_of)}).")
        for order in _orders_for(doc, orders):
            ordered = _date(order, "po_date")
            if ordered and delivered < ordered:
                out.append(f"{doc.filename} shows delivery on {show_date(delivered)}, "
                           f"before the order in {order.filename} dated {show_date(ordered)}.")
    return out


def _warnings(case: RecoveryCase) -> list[str]:
    out = []
    for doc in case.documents:
        # The unread list is worked out again here, because the owner may have changed the type.
        notes = [w for w in doc.warnings if not w.startswith(UNREAD)]
        unread = unread_fields(doc.kind, doc.fields)
        if unread:
            notes.append(unread)
        if doc.kind == "other" and not notes:
            notes.append("The type of this document is not known, so it is not counted.")
        out += [f"{doc.filename}: {note}" for note in notes]
    for doc in _of_kind(case, "delivery_proof"):
        # Goods are often sent to a site or a contractor, so this alone is not a contradiction.
        if "client" in doc.fields and not same_client(str(doc.fields["client"]), case.invoice.client):
            out.append(f"{doc.filename} was delivered to {doc.fields['client']}, "
                       f"but the ledger says {case.invoice.client}.")
        delivered, confirmed = _date(doc, "delivery_date"), case.facts.delivery_date
        if delivered and confirmed and delivered != confirmed:
            out.append(f"You confirmed delivery on {show_date(confirmed)}, "
                       f"but {doc.filename} shows {show_date(delivered)}.")
    for order, inv in _short_orders(case):
        if rate := _before_gst(order, inv):
            out.append(f"{order.filename} is for {_show_money(order.fields['amount'])} and {inv.filename} for "
                       f"{_show_money(inv.fields['amount'])}. The difference matches {rate}% GST. Please check.")
    if not _of_kind(case, "messages"):
        out.append("No messages with the client were added. They are not required, but they help.")
    return out


def check_documents(case: RecoveryCase) -> DocumentCheck:
    """What is there, what is missing, and what does not agree."""
    kinds = {d.kind for d in case.documents}
    missing = tuple(k for k in REQUIRED if k not in kinds)
    problems = [p for doc in _of_kind(case, "invoice") for p in _ledger_problems(case, doc)]
    problems += _order_problems(case) + _delivery_problems(case)
    return DocumentCheck(
        present=tuple(k for k in (*REQUIRED, "messages") if k in kinds),
        missing=missing,
        problems=tuple(problems),
        warnings=tuple(_warnings(case)),
        ready=not missing and not problems,
    )


def suggest_facts(case: RecoveryCase) -> CaseFacts:
    """
    The delivery date, if the delivery papers leave no doubt. Only a suggestion:
    the legal due date depends on it, so the owner must confirm it.
    """
    dates = {_date(d, "delivery_date") for d in _of_kind(case, "delivery_proof")}
    if len(dates) != 1 or _delivery_problems(case):
        return CaseFacts()
    return CaseFacts(delivery_date=dates.pop())
