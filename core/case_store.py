# core/case_store.py
# Saves and loads recovery cases. One case per open or paid receivable.
# Events are append-only: they are the record of what the owner approved.

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.recovery import (
    CaseDocument, CaseEvent, CaseFacts, CaseInvoice, Enterprise, EventKind,
    ParsedDocument, RecoveryCase,
)
from core.repository import company_as_of


def load_enterprise(session: Session) -> Enterprise:
    r = session.execute(sa.text(
        "SELECT name, udyam_number, udyam_date, size, activity FROM company WHERE id = 1"
    )).one()
    return Enterprise(name=r[0], udyam_number=r[1], udyam_date=r[2], size=r[3], activity=r[4])


def save_enterprise(session: Session, e: Enterprise) -> None:
    session.execute(
        sa.text("UPDATE company SET udyam_number = :n, udyam_date = :d, size = :s, activity = :a WHERE id = 1"),
        {"n": e.udyam_number, "d": e.udyam_date and e.udyam_date.isoformat(), "s": e.size, "a": e.activity},
    )
    session.commit()


def load_case(session: Session, invoice_id: int, today: date | None = None) -> RecoveryCase:
    inv = session.execute(sa.text(
        "SELECT r.id, c.name, r.amount, r.issue_date, r.terms_days FROM receivables r "
        "JOIN clients c ON c.id = r.client_id WHERE r.id = :i"
    ), {"i": invoice_id}).fetchone()
    if inv is None:
        raise ValueError("That invoice is not in the ledger.")
    facts = session.execute(
        sa.text("SELECT facts FROM case_facts WHERE receivable_id = :i"), {"i": invoice_id}
    ).scalar()
    docs = session.execute(sa.text(
        "SELECT id, filename, sha256, parsed FROM case_documents WHERE receivable_id = :i ORDER BY id"
    ), {"i": invoice_id}).fetchall()
    events = session.execute(sa.text(
        "SELECT at, kind, detail FROM case_events WHERE receivable_id = :i ORDER BY id"
    ), {"i": invoice_id}).fetchall()
    return RecoveryCase(
        as_of=company_as_of(session, today),
        enterprise=load_enterprise(session),
        invoice=CaseInvoice(id=inv[0], client=inv[1], amount=float(inv[2]),
                            issue_date=inv[3], terms_days=inv[4]),
        facts=CaseFacts.model_validate_json(facts) if facts else CaseFacts(),
        documents=tuple(CaseDocument(id=d[0], filename=d[1], sha256=d[2], **json.loads(d[3])) for d in docs),
        events=tuple(CaseEvent(at=e[0], kind=e[1], detail=json.loads(e[2])) for e in events),
    )


def save_facts(session: Session, invoice_id: int, facts: CaseFacts) -> None:
    session.execute(
        sa.text("INSERT INTO case_facts (receivable_id, facts) VALUES (:i, :f) "
                "ON CONFLICT(receivable_id) DO UPDATE SET facts = excluded.facts"),
        {"i": invoice_id, "f": facts.model_dump_json()},
    )
    session.commit()


def add_document(session: Session, invoice_id: int, filename: str, data: bytes, parsed: ParsedDocument) -> bool:
    """Store a file with what was read from it. False if this file is already in the case."""
    digest = hashlib.sha256(data).hexdigest()
    if session.execute(
        sa.text("SELECT 1 FROM case_documents WHERE receivable_id = :i AND sha256 = :h"),
        {"i": invoice_id, "h": digest},
    ).scalar():
        return False
    session.execute(
        sa.text("INSERT INTO case_documents (receivable_id, filename, sha256, data, parsed) "
                "VALUES (:i, :n, :h, :d, :p)"),
        {"i": invoice_id, "n": filename, "h": digest, "d": data,
         "p": ParsedDocument(**parsed.model_dump(include=set(ParsedDocument.model_fields))).model_dump_json()},
    )
    add_event(session, invoice_id, "document_added", {"filename": filename, "kind": parsed.kind, "sha256": digest})
    return True


def remove_document(session: Session, invoice_id: int, document_id: int) -> None:
    name = session.execute(
        sa.text("SELECT filename FROM case_documents WHERE id = :d AND receivable_id = :i"),
        {"d": document_id, "i": invoice_id},
    ).scalar()
    if name is None:
        raise ValueError("That document is not in this case.")
    session.execute(sa.text("DELETE FROM case_documents WHERE id = :d"), {"d": document_id})
    add_event(session, invoice_id, "note", {"text": f"Removed document {name}"})


def document_bytes(session: Session, invoice_id: int) -> dict[int, bytes]:
    """Original files by document id, for the claim file."""
    return {r[0]: r[1] for r in session.execute(
        sa.text("SELECT id, data FROM case_documents WHERE receivable_id = :i"), {"i": invoice_id})}


def add_event(session: Session, invoice_id: int, kind: EventKind, detail: dict, at: datetime | None = None) -> None:
    """Record something that happened. Dated by the ledger, so the demo stays on its own date."""
    if at is None:
        at = datetime.combine(company_as_of(session), datetime.now().time().replace(microsecond=0))
    event = CaseEvent(at=at, kind=kind, detail=detail)
    session.execute(
        sa.text("INSERT INTO case_events (receivable_id, at, kind, detail) VALUES (:i, :a, :k, :d)"),
        {"i": invoice_id, "a": event.at.isoformat(), "k": event.kind,
         "d": json.dumps(event.detail, ensure_ascii=False, default=str)},
    )
    session.commit()
