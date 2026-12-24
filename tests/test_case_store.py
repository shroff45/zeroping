"""Recovery case storage, own buffer and GST months."""

from datetime import date

import pytest

import core.db as db
from core.case_store import (
    add_document, add_event, document_bytes, load_case, remove_document,
    save_enterprise, save_facts,
)
from core.ledger import delete_invoice, open_invoices
from core.pipeline import run_pipeline
from core.recovery import CaseFacts, Enterprise, ParsedDocument
from core.repository import load_snapshot, start_own_ledger, update_buffer
from core.schemas import make_fixture_snapshot


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ledgeai.db")
    monkeypatch.setattr(db, "_engine", None)
    db.reset_to_golden()
    with db.get_session() as session:
        yield session
    db._engine.dispose()


def test_case_round_trip(s):
    apex = open_invoices(s)[0].id
    doc = ParsedDocument(kind="purchase_order", text="PO", fields={"amount": 185000.0})
    assert add_document(s, apex, "po.pdf", b"x", doc)
    assert not add_document(s, apex, "copy.pdf", b"x", doc)       # same file again
    save_facts(s, apex, CaseFacts(delivery_date=date(2026, 5, 14), written_terms=True))
    save_enterprise(s, Enterprise(name="ignored", udyam_number="UDYAM-TN-00-0000001", size="micro"))
    add_event(s, apex, "reminder_approved", {"body": "नमस्ते"})
    case = load_case(s, apex)
    assert (case.as_of, case.invoice.client) == (date(2026, 7, 18), "Apex Builders")
    assert case.documents[0].fields == {"amount": 185000.0}
    assert case.facts.delivery_date == date(2026, 5, 14)
    assert case.enterprise.size == "micro" and case.enterprise.name == "Priya Designs"
    assert [e.kind for e in case.events] == ["document_added", "reminder_approved"]
    assert case.events[1].detail["body"] == "नमस्ते" and case.events[1].at.date() == case.as_of
    assert list(document_bytes(s, apex).values()) == [b"x"]


def test_invoice_with_documents_cannot_be_deleted(s):
    apex = open_invoices(s)[0].id
    add_document(s, apex, "a.pdf", b"x", ParsedDocument(kind="other", text=""))
    with pytest.raises(ValueError):
        delete_invoice(s, apex)
    remove_document(s, apex, load_case(s, apex).documents[0].id)
    delete_invoice(s, apex)
    assert apex not in {i.id for i in open_invoices(s)}


def test_own_ledger_clears_cases(s):
    apex = open_invoices(s)[0].id
    add_document(s, apex, "a.pdf", b"x", ParsedDocument(kind="other", text=""))
    start_own_ledger(s, "Asha", 100_000, [("Rent", 10_000, 1)])
    with pytest.raises(ValueError):
        load_case(s, apex)


def test_owner_can_set_the_buffer(s):
    update_buffer(s, 10_000)
    snap = load_snapshot(s)
    assert run_pipeline(snap).payments.spendable_now == snap.cash_balance - 10_000
    with pytest.raises(ValueError):
        update_buffer(s, -1)


@pytest.mark.parametrize("today,first,due", [
    (date(2026, 7, 18), "GSTR-3B for Jun 2026", date(2026, 7, 20)),
    (date(2027, 1, 5), "GSTR-3B for Dec 2026", date(2027, 1, 20)),
    (date(2026, 12, 21), "GSTR-3B for Dec 2026", date(2027, 1, 20)),
])
def test_gst_return_is_due_the_month_after_the_one_it_covers(today, first, due):
    event = run_pipeline(make_fixture_snapshot().model_copy(update={"as_of": today})).gst_calendar.next_due
    assert (event.description, event.due_date) == (first, due)
