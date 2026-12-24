"""The guided demo: the real rules, on a copy, with a backup for the AI."""

import io
import json
import time
import zipfile

import pytest

import core.db as db
from agent import demo_story as story
from agent.planner import _reason_ok, allowed_moves
from agent.recovery_agent import run
from llm.reminders import draft_reminder
from tests.test_recovery_screen import click, text

OTHERS = ("Metro Interiors",)


@pytest.fixture(scope="module")
def replied():
    result, case = story.load_story()
    case = story.with_reminder(case, draft_reminder(case, "polite", "en"))
    return result, case, story.with_reply(case, story.SAMPLE_REPLY)


class Model:
    def __init__(self, *replies, wait=0):
        self.replies, self.wait, self.limits = list(replies), wait, []

    def generate(self, messages, schema=None, timeout=None):
        self.limits.append(timeout)
        time.sleep(self.wait)
        return self.replies.pop(0) if self.replies else None


def test_saved_answer_is_still_allowed_and_passes_the_checks(replied):
    result, _, case = replied
    plan, source = story.advice(case, result, OTHERS, None)
    state = run(case, other_clients=OTHERS)
    assert (source, plan.move.id) == ("saved", "check_bank")
    assert plan.move in allowed_moves(case, state) and _reason_ok(plan.reason, case, state, OTHERS)
    assert plan.rules_move.id == "add_document"


def test_live_answer_wins_and_a_typed_reply_never_gets_the_saved_one(replied):
    result, case, sample = replied
    live = Model(json.dumps({"action": "look_messages", "reason": "r"}),
                 json.dumps({"action": "check_bank", "reason": "They say it is paid."}))
    plan, source = story.advice(sample, result, OTHERS, live)
    assert (source, plan.reason) == ("live", "They say it is paid.")
    own = story.with_reply(case, "The desk is broken")
    assert story.advice(own, result, OTHERS, None)[1] == "rules"


def test_slow_model_is_cut_off(replied):
    result, _, case = replied
    slow = Model(json.dumps({"action": "look_messages", "reason": "r"}), wait=1.2)
    assert story.advice(case, result, OTHERS, slow, seconds=2)[1] == "saved"
    assert len(slow.limits) == 1 and slow.limits[0] <= 2      # no time left for a second call


def test_reminders_follow_the_real_waiting_days(replied):
    _, _, case = replied
    files = story.papers(True)
    end = story.to_claim_day(story.with_papers(case, files))
    sent = [e.detail["stage"] for e in end.events if e.kind == "reminder_sent"]
    state = run(end)
    assert sent == ["polite", "firm", "final"] and state.needs[0].kind == "approve_claim"
    names = zipfile.ZipFile(io.BytesIO(story.claim_zip(end, state, files))).namelist()
    assert len(names) == 7 and names[0] == "00_Claim_Summary.pdf"


def test_demo_on_screen_from_start_to_finish_leaves_the_ledger_alone(app):
    def ledger():
        with db.get_session() as s:
            return [s.connection().exec_driver_sql(f"SELECT * FROM {t}").fetchall()
                    for t in ("company", "receivables", "case_events", "case_documents", "case_facts")]
    before = ledger()

    click(app, "btn_demo")
    assert "Apex Builders: Unusually late" in text(app)
    click(app, "demo_next")
    assert app.button(key="demo_next").disabled            # not before the owner approves
    [box] = [t for t in app.text_area if t.label.startswith("WhatsApp message")]
    box.set_value("Hello Apex, please pay ₹1,95,000.")
    click(app, "demo_approve")
    assert "1,95,000" in " ".join(w.value for w in app.warning)     # not what they owe
    click(app, "demo_next")
    click(app, label="✨ Ask the AI what to do next")
    assert "Check your bank" in text(app) and "saved answer" in text(app)
    [reply] = [t for t in app.text_area if t.label.startswith("Their reply")]
    reply.set_value("The desk is broken")
    click(app, label="✨ Ask the AI what to do next")
    assert "comes from the fixed rules" in text(app)
    click(app, "demo_next")
    assert "goes on with the sample reply" in text(app)
    assert "Missing: purchase order" in text(app) and app.button(key="demo_next").disabled
    click(app, "demo_order")
    click(app, "demo_next")
    click(app, "demo_claim")
    assert "claim file is ready" in " ".join(s.value for s in app.success)

    assert ledger() == before
    assert not [m for m in app.markdown if "href" in m.value]        # nothing can be sent
    click(app, "demo_leave")
    assert "Who owes you money" in text(app)


def test_demo_works_beside_a_real_ledger(app):
    from core.repository import start_own_ledger
    with db.get_session() as s:
        start_own_ledger(s, "My Shop", 5000.0, [("Rent", 1000.0, 1)])
    click(app, "btn_demo")
    assert "Priya Designs" in text(app) and "made-up business" in text(app)
    click(app, "demo_leave")
    click(app, "btn_analyse")
    assert "Guided demo" not in text(app) and "Priya Designs" not in text(app)
