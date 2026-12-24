# agent/recovery_agent.py
# Works one late invoice as far as it can go alone, then stops for the owner.
#
# What decides what:
#   - Plain rules decide the order of steps, the dates, the amounts, whether a
#     claim is offered and what the owner is asked. No model is involved.
#   - The local model may word the reminder (llm/reminders.py) and a one- or
#     two-sentence summary. Its summary is shown only if llm/message_check.py
#     finds no problem in it; otherwise fixed wording is used. That check covers
#     facts such as amounts, so the owner still reads everything before use.
#
# Safety: nothing here can send a message, file a claim or write to the ledger.
# run() only reads the case and returns requests. The screen records what the
# owner approved, and the next run works out where things stand from those events.
# So it can stop and restart at any time, and running it twice changes nothing.

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import Field

from core.money import format_inr
from core.recovery import (
    CaseInvoice, DocumentCheck, DocumentKind, Eligibility, InterestResult, Language,
    RecoveryCase, ReminderDraft,
)
from core.schemas import AnalysisResult, Anomaly, _Frozen

StepName   = Literal["documents", "legal_check", "interest", "reminder", "claim"]
StepStatus = Literal["done", "waiting", "blocked"]
NeedKind   = Literal[
    "approve_reminder", "send_reminder", "answer_question", "add_document", "approve_claim",
    "wait_until", "nothing",
]

MAX_SUMMARY_CHARS = 400

DOCUMENT_NAMES: dict[str, str] = {
    "invoice": "the invoice",
    "purchase_order": "the purchase order",
    "delivery_proof": "proof of delivery",
    "messages": "messages with the customer",
    "other": "the other document",
}


class Step(_Frozen):
    name: StepName
    status: StepStatus
    summary: str


class Need(_Frozen):
    """One thing the owner must do next."""
    kind: NeedKind                          # send_reminder: already approved, the owner sends it
    text: str
    document: DocumentKind | None = None    # add_document, when a whole document is missing
    until: date | None = None               # wait_until


class AgentRun(_Frozen):
    invoice_id: int
    as_of: date
    steps: tuple[Step, ...]
    needs: tuple[Need, ...]
    summary: str
    summary_source: Literal["template", "ai"] = "template"
    documents: DocumentCheck | None = None      # None only if that step is blocked
    eligibility: Eligibility | None = None      # None only if that step is blocked
    interest: InterestResult | None = None
    reminder: ReminderDraft | None = None


class CasePick(_Frozen):
    invoice_id: int
    client: str
    reason: str = Field(min_length=1)


# ── Which invoice first ───────────────────────────────────────────────

def pick_case(result: AnalysisResult, cases: Iterable[RecoveryCase]) -> CasePick | None:
    """
    The overdue invoice to work first, or None if there is nothing to chase.

    Most unusual delay for that customer first, then the biggest help to cash.
    Paid invoices and cases with a claim already prepared are left out.
    """
    unpaid = {(r.client, r.amount, r.issue_date) for r in result.snapshot.receivables}
    ranked = []
    for case in cases:
        inv = case.invoice
        overdue = _days_overdue(inv, case.as_of)
        if overdue <= 0 or _has_event(case, "claim_prepared"):
            continue
        if (inv.client, inv.amount, inv.issue_date) not in unpaid:
            continue
        severity, delay = _delay(result, inv, case.as_of)
        level, runway, cash = _cash_effect(result, inv.client)
        reason = f"{inv.client} is {_days(overdue)} late with {format_inr(inv.amount)}. {delay} {cash}"
        ranked.append(((severity, level, -runway, -overdue, inv.id), inv, reason))
    if not ranked:
        return None
    _, inv, reason = min(ranked, key=lambda r: r[0])
    return CasePick(invoice_id=inv.id, client=inv.client, reason=reason)


def _delay(result: AnalysisResult, inv: CaseInvoice, as_of: date) -> tuple[int, str]:
    age = (as_of - inv.issue_date).days
    found: Anomaly | None = next(
        (a for a in result.anomalies.anomalies
         if (a.client, a.invoice_amount, a.days_since_issue) == (inv.client, inv.amount, age)), None)
    if found and found.severity == "ANOMALY" and not found.unusual:
        return 0, "That is a long delay, whatever their past payments."
    if found is None or found.t_anomaly == 0:      # the engine had too few payments to compare
        return 1, "There are too few past payments to say if this is unusual."
    usual = f"They usually pay in about {found.mean_days:.0f} days and this is day {age}"
    if found.severity == "ANOMALY":
        return 0, f"{usual}, which is unusual for them."
    if found.severity == "WATCH":
        return 1, f"{usual}, which is slower than normal."
    return 2, f"{usual}, which is within their normal range."


def _cash_effect(result: AnalysisResult, client: str) -> tuple[int, float, str]:
    from engine.what_if import what_if_scenario
    order = {"LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3}
    before = result.liquidity
    try:
        after = what_if_scenario(result.snapshot, client)
    except Exception:
        return order[before.risk_level], before.runway_days, "The effect on your cash could not be checked."
    # The what-if settles everything the customer owes, so the wording says that.
    text = (f"If they paid all they owe, your cash would last about {after.new_runway_days:.0f} days "
            f"instead of {before.runway_days:.0f}.")
    return order[after.new_risk_level], after.new_runway_days, text


# ── Working one case ──────────────────────────────────────────────────

def run(
    case: RecoveryCase,
    llm: Any = None,
    language: Language = "en",
    *,
    claim_early: bool = False,
    other_clients: Iterable[str] = (),
) -> AgentRun:
    """
    Take the case as far as it can go and say what the owner must do next.

    claim_early: the owner chose to prepare a claim before reminders are finished.
    other_clients: other customers' names, which must not appear in AI wording.
    """
    others = tuple(c for c in other_clients if c != case.invoice.client)
    needs: list[Need] = []

    check, documents = _documents_step(case, needs)
    rules, eligibility, legal = _legal_step(case, needs)
    interest, interest_step = _interest_step(case, rules, eligibility)
    draft, finished, reminder = _reminder_step(case, llm, language, others, needs)
    claim = _claim_step(case, check, eligibility, interest, finished, claim_early, needs)

    steps = (documents, legal, interest_step, reminder, claim)
    # Quick actions that bring the money closer come before paperwork. Waiting is last.
    first = ("approve_claim", "send_reminder", "approve_reminder", "add_document", "answer_question", "wait_until")
    needs.sort(key=lambda n: first.index(n.kind))
    if not needs:
        stuck = any(s.status == "blocked" for s in steps)
        needs.append(Need(kind="nothing", text=(
            "There is nothing to approve, but some steps could not be finished. See the steps for why."
            if stuck else "Nothing to do on this case right now.")))
    summary, source = _summary(case, steps, needs, interest, llm, language, others)
    return AgentRun(
        invoice_id=case.invoice.id, as_of=case.as_of, steps=steps, needs=tuple(needs),
        summary=summary, summary_source=source,
        documents=check, eligibility=eligibility, interest=interest, reminder=draft,
    )


def _documents_step(case: RecoveryCase, needs: list[Need]) -> tuple[DocumentCheck | None, Step]:
    try:
        from engine.document_check import check_documents
        check = check_documents(case)
    except Exception:
        return None, _blocked("documents", "The documents could not be checked.")
    for kind in check.missing:
        needs.append(Need(kind="add_document", document=kind, text=f"Add {DOCUMENT_NAMES[kind]}."))
    for problem in check.problems:
        needs.append(Need(kind="add_document", text=f"Add a corrected document. {problem}"))
    if check.ready:
        note = f" Not confirmed: {' '.join(check.warnings)}" if check.warnings else ""
        return check, _done("documents", f"The needed documents are here and agree with each other.{note}")
    parts = []
    if check.missing:
        parts.append(f"Still missing: {', '.join(DOCUMENT_NAMES[k] for k in check.missing)}.")
    parts += check.problems
    return check, _waiting("documents", " ".join(parts) or "The documents are not ready yet.")


def _legal_step(case: RecoveryCase, needs: list[Need]) -> tuple[dict | None, Eligibility | None, Step]:
    try:
        from engine.msmed import check_eligibility, load_rules
        rules = load_rules()
        result = check_eligibility(case.enterprise, case.invoice, case.facts, case.as_of, rules)
    except Exception:
        return None, None, _blocked("legal_check", "The late-payment rules could not be checked.")
    why = " ".join(result.reasons)
    if result.status == "needs_information":
        questions = result.questions or ("Please complete the business and delivery details.",)
        needs += [Need(kind="answer_question", text=q) for q in questions]
        return rules, result, _waiting("legal_check", f"Some answers are needed first. {why}".strip())
    if _not_late_yet(case, result) and result.status == "appears_ineligible":
        return rules, result, _waiting("legal_check", why or "This payment is not late under the rules yet.")
    if result.status == "appears_ineligible":
        return rules, result, _done(
            "legal_check", f"This does not appear to fit the late-payment rules. {why}".strip())
    return rules, result, _done(
        "legal_check",
        f"This appears to fit the late-payment rules. {why}".strip() + " A CA or lawyer must confirm it.")


def _interest_step(
    case: RecoveryCase, rules: dict | None, eligibility: Eligibility | None,
) -> tuple[InterestResult | None, Step]:
    if eligibility is None:
        return None, _blocked("interest", "Interest needs the late-payment check, which could not run.")
    if eligibility.status == "needs_information":
        return None, _waiting("interest", "Interest can be worked out once the questions are answered.")
    if _not_late_yet(case, eligibility):
        return None, _waiting("interest", f"Interest cannot start before {_date(eligibility.pay_by + timedelta(days=1))}.")
    if eligibility.status == "appears_ineligible":
        return None, _done("interest", "No interest is worked out because the rules do not appear to apply.")
    if eligibility.pay_by is None:
        return None, _blocked("interest", "The last day to pay is not known, so interest cannot be worked out.")
    start = eligibility.pay_by + timedelta(days=1)
    try:
        from engine.msmed import calculate_interest
        result = calculate_interest(case.invoice, start, case.as_of, rules)
    except Exception:
        return None, _blocked("interest", "The interest could not be worked out.")
    return result, _done(
        "interest",
        f"Estimated interest from {_date(start)} to {_date(case.as_of)} is {format_inr(result.interest)}. "
        f"With the invoice that makes {format_inr(result.total)}.")


def _reminder_step(
    case: RecoveryCase, llm: Any, language: Language, others: tuple[str, ...], needs: list[Need],
) -> tuple[ReminderDraft | None, bool, Step]:
    """Returns the draft to approve, whether reminders are finished, and the step."""
    if _has_event(case, "claim_prepared"):
        return None, True, _done("reminder", "No more reminders. The claim file is prepared.")
    if case.facts.disputed:
        # A standard reminder would ignore the objection and could make things worse.
        return None, False, _waiting(
            "reminder", "Reminders are paused because the customer objected in writing. Settle that first.")
    try:
        from llm.reminders import next_step
        stage, when, reason = next_step(case)
    except Exception:
        return None, False, _blocked("reminder", "The next reminder could not be worked out.")

    if when is not None and when > case.as_of:
        needs.append(Need(kind="wait_until", until=when, text=f"Wait until {_date(when)}. {reason}"))
        return None, False, _waiting("reminder", reason)
    if stage is None:
        # "No next reminder" can also mean a reply or a dispute, so look for the final one itself.
        if _final_reminder_sent(case):
            return None, True, _done("reminder", reason)
        return None, False, _waiting("reminder", reason)
    approved = _approved_draft(case, stage)
    if approved:
        text = f"Send the {stage} reminder you approved to {case.invoice.client}, then mark it as sent."
        needs.append(Need(kind="send_reminder", text=text))
        return approved, False, _waiting("reminder", f"You approved the {stage} reminder. It is not marked as sent yet.")
    try:
        draft = _new_draft(case, stage, language, llm, others)
    except Exception:
        return None, False, _blocked("reminder", f"The {stage} reminder could not be written.")
    needs.append(Need(kind="approve_reminder", text=f"Read the {stage} reminder to {case.invoice.client} and approve it."))
    return draft, False, _waiting("reminder", f"The {stage} reminder is ready for you to approve. {reason}")


def _new_draft(case, stage, language, llm, others) -> ReminderDraft:
    from llm.reminders import draft_reminder
    if llm is not None:
        try:
            return draft_reminder(case, stage, language, llm=llm, other_clients=others)
        except Exception:
            pass        # the fixed wording below does not need the model
    return draft_reminder(case, stage, language, llm=None)


def _approved_draft(case: RecoveryCase, stage: str) -> ReminderDraft | None:
    """The wording the owner already approved for this stage, if it was not sent and still holds."""
    last = next((e for e in reversed(case.events) if e.kind in ("reminder_approved", "reminder_sent")), None)
    if last is None or last.kind == "reminder_sent" or last.detail.get("stage") != stage:
        return None
    try:
        draft = ReminderDraft(**{k: v for k, v in last.detail.items() if k in ReminderDraft.model_fields})
        # Text such as "35 days overdue" goes out of date, so an older approval is checked again.
        # On the day itself the owner's own edits stand.
        if last.at.date() != case.as_of and _problems(f"{draft.subject}\n{draft.body}\n{draft.whatsapp}", case):
            return None
    except Exception:
        return None         # the full wording was not saved, so ask for approval again
    return draft


def _claim_step(
    case: RecoveryCase, check: DocumentCheck | None, eligibility: Eligibility | None,
    interest: InterestResult | None, finished: bool, early: bool, needs: list[Need],
) -> Step:
    if _has_event(case, "claim_prepared"):
        return _done("claim", "The claim file is prepared. Check it with a CA or lawyer before you file it.")
    if check is None or eligibility is None:
        return _blocked("claim", "A claim needs the document and late-payment checks, and one could not run.")
    if _not_late_yet(case, eligibility):
        return _waiting("claim", f"The last day to pay under the rules is {_date(eligibility.pay_by)}, "
                                 "so no claim is possible yet.")
    if eligibility.status == "appears_ineligible":
        return _done("claim", "No claim is offered because the late-payment rules do not appear to apply. "
                              "A CA or lawyer can tell you about other ways to recover the money.")
    waiting = []
    if eligibility.status == "needs_information":
        waiting.append("your answers")
    if not check.ready:
        waiting.append("the documents")
    if not finished and not early:
        waiting.append("the reminders to finish")
    if waiting:
        return _waiting("claim", f"Waiting for {', '.join(waiting)}.")
    if interest is None:
        return _blocked("claim", "A claim needs the interest amount, which could not be worked out.")
    needs.append(Need(kind="approve_claim", text=(
        f"Approve preparing the claim file for {format_inr(interest.total)}. Nothing is filed for you.")))
    return _waiting("claim", "The claim file can be prepared when you approve it.")


# ── Summary ───────────────────────────────────────────────────────────

def _summary(case, steps, needs, interest, llm, language, others) -> tuple[str, Literal["template", "ai"]]:
    inv = case.invoice
    overdue = _days_overdue(inv, case.as_of)
    late = f"It is {_days(overdue)} overdue." if overdue > 0 else "It is not overdue yet."
    extra = max(0, len(needs) - 1)
    more = f" ({extra} more below.)" if extra else ""
    template = f"{inv.client} owes {format_inr(inv.amount)}. {late} Next: {needs[0].text}{more}"
    if llm is None:
        return template, "template"

    facts = "\n".join([f"{inv.client} owes {format_inr(inv.amount)}. {late}",
                       *(f"{s.name} ({s.status}): {s.summary}" for s in steps),
                       *(f"Owner must do: {n.text}" for n in needs)])
    try:
        text = llm.generate([
            {"role": "system", "content": (
                "Sum up this late-payment case for a shop owner in one or two short sentences, in "
                f"{'Hindi' if language == 'hi' else 'plain English'}. Use only the facts given and copy "
                "amounts exactly. Do not promise a result or say anything was sent or filed.")},
            {"role": "user", "content": facts},
        ])
        text = (text or "").strip()
        allowed = {interest.interest, interest.total} if interest else set()
        if text and len(text) <= MAX_SUMMARY_CHARS and not _problems(text, case, allowed, others):
            return text, "ai"
    except Exception:
        pass            # the summary is optional, and the fixed wording is always true
    return template, "template"


def _problems(
    text: str, case: RecoveryCase, allowed: set[float] = frozenset(), others: tuple[str, ...] = (),
) -> list[str]:
    from llm.message_check import check_message
    return check_message(text, case, extra_allowed=allowed, other_clients=others)


# ── Small helpers ─────────────────────────────────────────────────────

def _done(name: StepName, text: str) -> Step:
    return Step(name=name, status="done", summary=text)


def _waiting(name: StepName, text: str) -> Step:
    return Step(name=name, status="waiting", summary=text)


def _blocked(name: StepName, text: str) -> Step:
    return Step(name=name, status="blocked", summary=text)


def _has_event(case: RecoveryCase, kind: str) -> bool:
    return any(e.kind == kind for e in case.events)


def _not_late_yet(case: RecoveryCase, eligibility: Eligibility) -> bool:
    return eligibility.pay_by is not None and case.as_of <= eligibility.pay_by


def _final_reminder_sent(case: RecoveryCase) -> bool:
    return any(e.kind == "reminder_sent" and e.detail.get("stage") == "final" for e in case.events)


def _days_overdue(inv: CaseInvoice, as_of: date) -> int:
    return (as_of - inv.issue_date).days - inv.terms_days


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"
