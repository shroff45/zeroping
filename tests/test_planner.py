"""The AI planner: it may only pick from the moves the rules allow, and never acts."""

import json
from datetime import date, datetime
from typing import get_args

import pytest

from agent import planner
from agent.recovery_agent import run
from core.pipeline import run_pipeline
from core.recovery import CaseEvent, CaseInvoice, Enterprise, RecoveryCase
from core.schemas import Anomaly, GSTEvent, LiquidityResult, make_fixture_snapshot
from core.words import GST, LATE, RISK, SCORES, invoice_status

RESULT = run_pipeline(make_fixture_snapshot())
POLITE = ("reminder_sent", {"stage": "polite"})


def case(*events):
    return RecoveryCase(
        as_of=date(2026, 7, 18), enterprise=Enterprise(name="Priya Designs"),
        invoice=CaseInvoice(id=1, client="Apex Builders", amount=185_000.0, issue_date=date(2026, 5, 14)),
        events=tuple(CaseEvent(at=datetime(2026, 7, 16 + i), kind=k, detail=d) for i, (k, d) in enumerate(events)))


class Model:
    """Plays fixed replies and keeps what it was asked and allowed."""
    def __init__(self, *replies):
        self.replies, self.asked, self.options = list(replies), [], []

    def generate(self, messages, schema=None):
        self.asked.append(messages[-1]["content"])
        self.options.append(schema["properties"]["action"]["enum"])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, (str, type(None))) else json.dumps(dict(zip(("action", "reason"), reply)))


def plan(c, *replies):
    model = Model(*replies)
    return planner.make_plan(c, run(c), RESULT, model, ("Metro Interiors",)), model


SAYS_PAID = case(POLITE, ("reply_received", {"text": "We paid yesterday, please check"}))


def test_model_reads_the_reply_and_overrules_the_fixed_rules():
    p, model = plan(SAYS_PAID, ("look_messages", "Read first"), ("look_cash", "Then cash"),
                    ("check_bank", "Apex Builders says they already paid."))
    assert (p.move.id, p.source, p.reason) == ("check_bank", "ai", "Apex Builders says they already paid.")
    assert p.rules_move.id != "check_bank"
    assert p.looked_at == ("messages with the customer", "the effect on your cash")
    assert model.options[0] == ["look_messages"]            # must read before choosing
    assert "We paid yesterday" in model.asked[1] and "look_messages" not in model.options[1]


def test_reply_moves_are_offered_only_for_an_unanswered_reply():
    def ids(c):
        return {m.id for m in planner.allowed_moves(c, run(c))}
    extra = {"check_bank", "settle_objection", "answer_customer"}
    assert extra <= ids(SAYS_PAID)
    assert not extra & ids(case()) and not extra & ids(case(("reply_received", {"text": "ok"}), POLITE))
    assert "approve_claim" not in ids(SAYS_PAID)            # the rules do not allow it yet


@pytest.mark.parametrize("replies", [
    [("look_messages", "r"), ("approve_claim", "Go to court")],     # not on the list
    [("look_messages", "r"), "not json"],
    [("look_messages", "r"), None],
    [RuntimeError("down")],
    [("send_everything", "r")],
])
def test_bad_or_missing_answers_fall_back_to_the_rules(replies):
    p, _ = plan(SAYS_PAID, *replies)
    assert p.source == "rules" and p.move == p.rules_move


def test_looking_stops_after_the_limit():
    looks = [(k, "r") for k in ("look_messages", "look_past_payments", "look_papers")]
    p, model = plan(SAYS_PAID, *looks, ("check_bank", "They say it is paid."))
    assert p.move.id == "check_bank" and not [o for o in model.options[-1] if o.startswith("look_")]


@pytest.mark.parametrize("reason", ["Metro Interiors owes this", "They owe ₹9,99,999", "", "x" * 400])
def test_a_reason_that_fails_the_check_is_replaced(reason):
    p, _ = plan(SAYS_PAID, ("look_messages", "r"), ("check_bank", reason))
    assert p.move.id == "check_bank" and p.reason == p.move.text


def test_no_model_gives_the_rules_step():
    c = case()
    p = planner.make_plan(c, run(c), RESULT, None)
    assert p.source == "rules" and p.move.id == "approve_reminder"


# ── Plain words ───────────────────────────────────────────────────────

def test_every_internal_code_has_plain_words():
    def codes(model, field):
        return set(get_args(model.model_fields[field].annotation))
    assert codes(LiquidityResult, "risk_level") == set(RISK)
    assert codes(Anomaly, "severity") == set(LATE)
    assert codes(GSTEvent, "urgency") == set(GST)
    assert set(RESULT.liquidity.components) == set(SCORES)


def test_invoice_status_explains_itself():
    said = {a.client: invoice_status(a) for a in RESULT.anomalies.anomalies}
    assert said["Apex Builders"][1:] == ("Unusually late", "They usually pay in about 33 days, and it is now day 65.")
    assert said["Metro Interiors"][1] == "Normal for them"


# ── Mixed-up day counts ───────────────────────────────────────────────

@pytest.mark.parametrize("text,ok", [
    ("Apex Builders is 35 days overdue.", True),
    ("They are 65 days overdue, longer than usual.", False),        # 65 is the invoice's age
    ("Payment is late by 65 days.", False),
    ("यह 65 दिन से विलंबित है।", False),
    ("It is now day 65 and they usually pay in 33 days.", True),
])
def test_age_of_an_invoice_is_not_called_days_overdue(text, ok):
    from llm.message_check import summary_problems
    assert (not summary_problems({"finding_1": text}, RESULT)) is ok


def test_standard_wording_passes_its_own_checks():
    from llm.fallbacks import dashboard_fallback
    from llm.message_check import summary_problems
    assert summary_problems(dashboard_fallback(RESULT), RESULT) == []
