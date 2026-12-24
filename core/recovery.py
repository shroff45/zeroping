# core/recovery.py
# Shared types for recovering one late invoice: documents, legal check,
# interest, reminders and claim file. Data only: no I/O and no calculations.

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from core.schemas import _Frozen

DocumentKind = Literal["invoice", "purchase_order", "delivery_proof", "messages", "other"]
Language     = Literal["en", "hi"]
Stage        = Literal["polite", "firm", "final"]
EventKind    = Literal[
    "document_added", "reminder_approved", "reminder_sent", "reply_received",
    "claim_prepared", "note",
]


class Enterprise(_Frozen):
    """The supplier (our user). None means the owner has not said yet."""
    name: str
    udyam_number: str | None = None
    udyam_date: date | None = None
    size: Literal["micro", "small", "medium"] | None = None
    activity: Literal["manufacturing", "services", "trading"] | None = None


class CaseInvoice(_Frozen):
    id: int
    client: str
    amount: float = Field(gt=0)
    issue_date: date
    terms_days: int = 30


class ParsedDocument(_Frozen):
    """
    What was read from one file. `fields` uses these keys when found:
      invoice_no, po_no, client (str); amount (float);
      issue_date, delivery_date, po_date (ISO date str); terms_days (int)
    """
    kind: DocumentKind
    text: str
    fields: dict[str, str | float | int] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()


class CaseDocument(ParsedDocument):
    id: int
    filename: str
    sha256: str


class CaseEvent(_Frozen):
    at: datetime
    kind: EventKind
    detail: dict = Field(default_factory=dict)


class CaseFacts(_Frozen):
    """Answers only the owner can give. None means not answered."""
    delivery_date: date | None = None           # goods accepted or service completed
    written_terms: bool | None = None           # payment period agreed in writing?
    disputed: bool | None = None                # buyer objected in writing?


class DocumentCheck(_Frozen):
    present: tuple[DocumentKind, ...] = ()
    missing: tuple[DocumentKind, ...] = ()
    problems: tuple[str, ...] = ()              # contradictions that must be resolved
    warnings: tuple[str, ...] = ()              # could not be confirmed
    ready: bool = False                         # nothing missing and no problems


class Eligibility(_Frozen):
    status: Literal["appears_eligible", "needs_information", "appears_ineligible"]
    reasons: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()             # what the owner still has to answer
    pay_by: date | None = None                  # last day to pay under the rules
    rules_version: str = ""
    caveats: tuple[str, ...] = ()               # what a CA or lawyer must confirm


class InterestLine(_Frozen):
    start: date
    end: date
    opening: float
    annual_rate_pct: float
    interest: float


class InterestResult(_Frozen):
    principal: float
    from_date: date
    to_date: date
    lines: tuple[InterestLine, ...] = ()
    interest: float = 0.0
    total: float = 0.0
    caveats: tuple[str, ...] = ()


class ReminderDraft(_Frozen):
    stage: Stage
    language: Language
    subject: str
    body: str
    whatsapp: str
    source: Literal["template", "ai"] = "template"


class RecoveryCase(_Frozen):
    """Everything known about one late invoice, read once from the ledger."""
    as_of: date
    enterprise: Enterprise
    invoice: CaseInvoice
    facts: CaseFacts = CaseFacts()
    documents: tuple[CaseDocument, ...] = ()
    events: tuple[CaseEvent, ...] = ()
