# agent/demo_story.py
# The guided demo: one made-up late invoice, from first warning to claim file.
# It uses the app's real rules, checks and claim builder on a copy in memory.
# It never opens the owner's ledger, and it saves and sends nothing.

from __future__ import annotations

import hashlib
import time
from datetime import date, datetime, time as clock

import sqlalchemy as sa
from sqlalchemy.orm import Session

from agent.planner import Plan, allowed_moves, make_plan
from agent.recovery_agent import AgentRun, run
from core import db
from core.case_store import load_case
from core.pipeline import run_pipeline
from core.recovery import CaseDocument, CaseEvent, CaseFacts, RecoveryCase, ReminderDraft
from core.repository import load_snapshot
from core.schemas import AnalysisResult
from data.documents import read_document
from data.sample_case import sample_documents, sample_purchase_order
from engine.claim_file import build_claim_file
from engine.document_check import suggest_facts
from llm.backend import OllamaBackend
from llm.reminders import draft_reminder, next_step

INVOICE_ID = 1                  # Apex Builders in the sample business
AI_SECONDS = 25                 # after this the demo shows the saved answer
SAMPLE_REPLY = "We already paid this by NEFT yesterday. Please check your account."
# What the local model really answered to SAMPLE_REPLY. Shown, and labelled as saved, if it is off or slow.
SAVED_ANSWER = ("check_bank", "The customer claims payment was made and requests a check of the account.")


def load_story() -> tuple[AnalysisResult, RecoveryCase]:
    """The sample business, read only, whatever ledger the owner has open."""
    engine = sa.create_engine(f"sqlite:///file:{db.GOLDEN_PATH.resolve().as_posix()}?mode=ro&immutable=1&uri=true")
    try:
        with Session(engine) as session:
            return run_pipeline(load_snapshot(session)), load_case(session, INVOICE_ID)
    finally:
        engine.dispose()


# ── The story, one step at a time ─────────────────────────────────────

def _add(case: RecoveryCase, kind: str, detail: dict, day: date | None = None, hour: int = 10) -> RecoveryCase:
    event = CaseEvent(at=datetime.combine(day or case.as_of, clock(hour)), kind=kind, detail=detail)
    return case.model_copy(update={"events": (*case.events, event)})


def with_reminder(case: RecoveryCase, draft: ReminderDraft) -> RecoveryCase:
    """The owner approved this wording and sent it."""
    detail = draft.model_dump(exclude={"source"})
    case = _add(case, "reminder_approved", detail)
    return _add(case, "reminder_sent", {**detail, "channel": "whatsapp"}, hour=11)


def with_reply(case: RecoveryCase, text: str) -> RecoveryCase:
    return _add(case, "reply_received", {"text": text}, hour=16)


def papers(purchase_order: bool) -> dict[int, tuple[str, bytes]]:
    files = sample_documents() + ([sample_purchase_order()] if purchase_order else [])
    return dict(enumerate(files, 1))


def with_papers(case: RecoveryCase, files: dict[int, tuple[str, bytes]]) -> RecoveryCase:
    """Read each file as the app would."""
    documents = tuple(
        CaseDocument(id=i, filename=name, sha256=hashlib.sha256(data).hexdigest(),
                     **read_document(name, data).model_dump())
        for i, (name, data) in files.items())
    return case.model_copy(update={"documents": documents})


def to_claim_day(case: RecoveryCase) -> RecoveryCase:
    """
    Nobody pays, so the firm and final reminders go out on the days the real rules
    give, until a claim may be prepared.
    """
    case = _add(case, "note", {"text": "Owner checked the bank. No payment had arrived."}, hour=17)
    found = suggest_facts(case).delivery_date
    case = case.model_copy(update={"facts": CaseFacts(delivery_date=found, written_terms=True, disputed=False)})
    for _ in range(10):         # far more than the three reminders need
        stage, when, _reason = next_step(case)
        if when is None:
            return case
        case = case.model_copy(update={"as_of": when})
        if stage:
            case = with_reminder(case, draft_reminder(case, stage, "en"))
    raise RuntimeError("The demo story did not reach the claim.")


def claim_zip(case: RecoveryCase, state: AgentRun, files: dict[int, tuple[str, bytes]]) -> bytes:
    return build_claim_file(case, state.documents, state.eligibility, state.interest,
                            {i: data for i, (_, data) in files.items()})


# ── The AI's advice, with a backup ────────────────────────────────────

class _Hurried:
    """The local model, with one time limit for the whole plan so a demo never stalls."""

    def __init__(self, llm: OllamaBackend, seconds: float):
        self.llm, self.deadline = llm, time.monotonic() + seconds

    def generate(self, messages, schema=None):
        left = self.deadline - time.monotonic()
        return self.llm.generate(messages, schema, timeout=left) if left > 1 else None


def advice(
    case: RecoveryCase, result: AnalysisResult, others: tuple[str, ...], llm: OllamaBackend | None,
    seconds: float = AI_SECONDS,
) -> tuple[Plan, str]:
    """(plan, where it came from: "live", "saved" or "rules")."""
    state = run(case, other_clients=others)
    plan = make_plan(case, state, result, _Hurried(llm, seconds) if llm else None, others)
    if plan.source == "ai":
        return plan, "live"
    if case.events[-1].detail.get("text") != SAMPLE_REPLY:
        return plan, "rules"        # there is no saved answer to a reply someone just typed
    move, reason = SAVED_ANSWER
    chosen = next(m for m in allowed_moves(case, state) if m.id == move)
    return Plan(move=chosen, reason=reason, source="ai", rules_move=plan.rules_move,
                looked_at=("messages with the customer",)), "saved"
