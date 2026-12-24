"""The recovery agent and the question box, with every other part faked."""

import inspect
import json
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

from agent import recovery_agent as ra
from core.pipeline import run_pipeline
from core.recovery import (
    CaseDocument, CaseEvent, CaseFacts, CaseInvoice, DocumentCheck, Eligibility, Enterprise,
    InterestResult, RecoveryCase, ReminderDraft,
)
from core.schemas import PaymentRecord, Receivable, make_fixture_snapshot
from llm import agentic_backend as ab

AS_OF = date(2026, 7, 18)
ELIGIBLE = Eligibility(status="appears_eligible", pay_by=date(2026, 6, 28), rules_version="t")
READY = DocumentCheck(present=("invoice",), ready=True)


def make_case(*events, client="Apex Builders", amount=185_000.0, issued=date(2026, 5, 14), id=1, as_of=AS_OF):
    return RecoveryCase(
        as_of=as_of, enterprise=Enterprise(name="Priya Designs"),
        invoice=CaseInvoice(id=id, client=client, amount=amount, issue_date=issued),
        events=tuple(CaseEvent(at=datetime(2026, 7, 10), kind=k, detail=d) for k, d in events),
    )


FINAL_SENT = ("reminder_sent", {"stage": "final"})


def _raise(*a, **k):
    raise RuntimeError("secret traceback")


@pytest.fixture
def parts(monkeypatch):
    """Fakes for the modules the agent calls. Tests change the attributes they care about."""
    def interest(invoice, from_date, as_of, rules):
        return InterestResult(principal=invoice.amount, from_date=from_date, to_date=as_of,
                              interest=1_500.0, total=invoice.amount + 1_500)

    def draft(case, stage, language, llm=None, other_clients=()):
        return ReminderDraft(stage=stage, language=language, subject="s", body="b", whatsapp="w",
                             source="ai" if llm else "template")

    p = SimpleNamespace(
        docs=SimpleNamespace(check_documents=lambda case: READY),
        msmed=SimpleNamespace(load_rules=dict, check_eligibility=lambda *a: ELIGIBLE, calculate_interest=interest),
        reminders=SimpleNamespace(next_step=lambda case: ("polite", None, "35 days overdue."), draft_reminder=draft),
        check=SimpleNamespace(check_message=lambda *a, **k: [], check_answer=lambda *a: [],
                              wrong_days_late=lambda *a: []),
    )
    for name, fake in (("engine.document_check", p.docs), ("engine.msmed", p.msmed),
                       ("llm.reminders", p.reminders), ("llm.message_check", p.check)):
        monkeypatch.setitem(sys.modules, name, fake)
    return p


def step(run, name):
    return next(s for s in run.steps if s.name == name)


def kinds(run):
    return [n.kind for n in run.needs]


# ── Recovery agent ────────────────────────────────────────────────────

def test_stops_for_reminder_approval_and_a_rerun_changes_nothing(parts):
    case = make_case()
    run = ra.run(case)
    assert [s.name for s in run.steps] == ["documents", "legal_check", "interest", "reminder", "claim"]
    assert kinds(run) == ["approve_reminder"]
    assert run.reminder.stage == "polite"
    assert step(run, "claim").status == "waiting"
    assert run == ra.run(case)
    assert ra.AgentRun.model_validate_json(run.model_dump_json()) == run


def test_interest_starts_the_day_after_pay_by(parts):
    assert ra.run(make_case()).interest.from_date == date(2026, 6, 29)
    on_last_day = ra.run(make_case(as_of=date(2026, 6, 28)), claim_early=True)
    assert on_last_day.interest is None
    assert step(on_last_day, "interest").status == "waiting"
    assert "approve_claim" not in kinds(on_last_day)
    assert ra.run(make_case(as_of=date(2026, 6, 29))).interest is not None


def test_waits_until_the_next_reminder_date(parts):
    parts.reminders.next_step = lambda c: (None, date(2026, 7, 25), "Give them a week.")
    run = ra.run(make_case())
    assert kinds(run) == ["wait_until"] and run.needs[0].until == date(2026, 7, 25)
    assert run.reminder is None


def test_claim_is_offered_after_the_final_reminder(parts):
    parts.reminders.next_step = lambda c: (None, None, "All reminders are sent.")
    run = ra.run(make_case(FINAL_SENT))
    assert kinds(run) == ["approve_claim"] and "₹1,86,500" in run.needs[0].text


def test_no_next_reminder_is_not_the_same_as_finished(parts):
    parts.reminders.next_step = lambda c: (None, None, "They replied. Read it first.")
    run = ra.run(make_case(("reply_received", {})))
    assert kinds(run) == ["nothing"]
    assert "replied" in step(run, "reminder").summary


def test_a_dispute_pauses_reminders(parts):
    run = ra.run(make_case().model_copy(update={"facts": CaseFacts(disputed=True)}))
    assert run.reminder is None and "approve_reminder" not in kinds(run)
    assert "objected" in step(run, "reminder").summary


def test_owner_may_choose_to_claim_early(parts):
    assert kinds(ra.run(make_case(), claim_early=True)) == ["approve_claim", "approve_reminder"]


@pytest.mark.parametrize("status", ["needs_information", "appears_ineligible"])
def test_no_claim_or_interest_unless_eligible(parts, status):
    parts.msmed.check_eligibility = lambda *a: Eligibility(
        status=status, pay_by=date(2026, 6, 28), questions=("When was it delivered?",))
    run = ra.run(make_case(FINAL_SENT), claim_early=True)
    assert "approve_claim" not in kinds(run) and run.interest is None
    assert ("answer_question" in kinds(run)) == (status == "needs_information")


def test_no_claim_until_documents_are_ready(parts):
    parts.docs.check_documents = lambda c: DocumentCheck(
        missing=("delivery_proof",), problems=("The amounts differ.",))
    run = ra.run(make_case(), claim_early=True)
    assert "approve_claim" not in kinds(run)
    adds = [n for n in run.needs if n.kind == "add_document"]
    assert adds[0].document == "delivery_proof" and "amounts differ" in adds[1].text


def approved(day=18, **detail):
    detail = {"stage": "polite", "language": "hi", "subject": "S", "body": "my words", "whatsapp": "W", **detail}
    return CaseEvent(at=datetime(2026, 7, day), kind="reminder_approved", detail=detail)


def test_an_approval_is_remembered_until_the_reminder_is_sent(parts):
    case = make_case().model_copy(update={"events": (approved(),)})
    run = ra.run(case)
    assert kinds(run) == ["send_reminder"] and run.reminder.body == "my words"
    # Another stage, an incomplete record or a later sending does not count as approval.
    sent = CaseEvent(at=datetime(2026, 7, 18), kind="reminder_sent", detail={"stage": "polite"})
    for events in ((approved(stage="firm"),), (approved(body=None),), (approved(), sent)):
        assert kinds(ra.run(case.model_copy(update={"events": events}))) == ["approve_reminder"]


def test_an_old_approval_with_outdated_facts_is_asked_again(parts):
    case = make_case().model_copy(update={"events": (approved(day=10),)})
    assert kinds(ra.run(case)) == ["send_reminder"]
    parts.check.check_message = lambda *a, **k: ["days are wrong now"]
    assert kinds(ra.run(case)) == ["approve_reminder"]
    assert kinds(ra.run(case.model_copy(update={"events": (approved(),)}))) == ["send_reminder"]


def test_after_the_claim_is_prepared_nothing_is_asked(parts):
    run = ra.run(make_case(FINAL_SENT, ("claim_prepared", {})))
    assert kinds(run) == ["nothing"] and run.reminder is None
    assert step(run, "claim").status == "done"


@pytest.mark.parametrize("module, name, blocked", [
    ("docs", "check_documents", {"documents", "claim"}),
    ("msmed", "load_rules", {"legal_check", "interest", "claim"}),
    ("msmed", "check_eligibility", {"legal_check", "interest", "claim"}),
    ("msmed", "calculate_interest", {"interest", "claim"}),
    ("reminders", "next_step", {"reminder"}),
    ("reminders", "draft_reminder", {"reminder"}),
])
def test_a_failure_blocks_its_step_in_plain_words(parts, module, name, blocked):
    setattr(getattr(parts, module), name, _raise)
    run = ra.run(make_case(), llm=SimpleNamespace(generate=_raise), claim_early=True)
    assert {s.name for s in run.steps if s.status == "blocked"} == blocked
    assert run.needs and "secret" not in run.model_dump_json()


def test_ai_summary_is_used_only_when_the_check_passes(parts):
    llm = SimpleNamespace(generate=lambda messages: "Apex Builders is late.")
    ok = ra.run(make_case(), llm=llm)
    assert (ok.summary, ok.summary_source) == ("Apex Builders is late.", "ai")

    seen = {}
    def reject(text, case, extra_allowed, other_clients):
        seen.update(allowed=extra_allowed, others=other_clients)
        return ["wrong amount"]
    parts.check.check_message = reject
    bad = ra.run(make_case(), llm=llm, other_clients=["Metro Interiors", "Apex Builders"])
    assert bad.summary_source == "template" and "₹1,85,000" in bad.summary
    assert seen["allowed"] == {1_500.0, 186_500.0} and seen["others"] == ("Metro Interiors",)


def test_long_or_missing_summary_uses_the_template(parts):
    for reply in ("x" * 1000, "", None):
        run = ra.run(make_case(), llm=SimpleNamespace(generate=lambda m: reply))
        assert run.summary_source == "template"


def test_the_agent_cannot_act():
    source = inspect.getsource(ra)
    for word in ("case_store", "core.db", "sqlalchemy", "requests", "smtplib", "open("):
        assert f"import {word}" not in source and f"from {word}" not in source
    assert "open(" not in source and ".commit(" not in source and ".execute(" not in source


# ── Picking a case ────────────────────────────────────────────────────

METRO = dict(client="Metro Interiors", amount=48_000.0, id=2)


def test_picks_the_unusual_delay_and_says_why():
    result = run_pipeline(make_fixture_snapshot())
    metro = make_case(**METRO, issued=date(2026, 6, 16))
    pick = ra.pick_case(result, [metro, make_case()])
    assert pick.invoice_id == 1
    for text in ("35 days late", "₹1,85,000", "unusual for them", "cash would last"):
        assert text in pick.reason


def test_unusual_delay_beats_a_bigger_amount():
    snap = make_fixture_snapshot()
    big = Receivable(client="Metro Interiors", amount=900_000.0, issue_date=date(2026, 6, 17))
    snap = snap.model_copy(update={"receivables": (snap.receivables[0], big)})
    metro = make_case(client="Metro Interiors", amount=900_000.0, issued=big.issue_date, id=2)
    assert ra.pick_case(run_pipeline(snap), [metro, make_case()]).invoice_id == 1


def test_nothing_to_pick():
    result = run_pipeline(make_fixture_snapshot())
    not_due = make_case(**METRO, issued=date(2026, 6, 18))
    paid = make_case(client="Metro Interiors", amount=77.0, id=3)
    claimed = make_case(("claim_prepared", {}))
    assert ra.pick_case(result, [not_due, paid, claimed]) is None
    assert ra.pick_case(result, []) is None


def test_pick_survives_a_what_if_failure(monkeypatch):
    import engine.what_if
    result = run_pipeline(make_fixture_snapshot())
    monkeypatch.setattr(engine.what_if, "what_if_scenario", _raise)
    assert "could not be checked" in ra.pick_case(result, [make_case()]).reason


# ── Question box ──────────────────────────────────────────────────────

def call(name, **args):
    return {"function": {"name": name, "arguments": args}}


def tools(*calls):
    return {"role": "assistant", "content": "", "tool_calls": list(calls)}


def say(text):
    return {"role": "assistant", "content": text}


@pytest.fixture
def box(monkeypatch, parts):
    """box(replies) returns the question box and the list of requests it sent."""
    def build(*replies, snap=None, online=True):
        sent, queue = [], list(replies)

        def post(url, json, timeout):
            sent.append(__import__("copy").deepcopy(json))
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"message": reply})

        monkeypatch.setattr(ab.requests, "post", post)
        llm = SimpleNamespace(model="m", host="http://x", health=lambda: online, generate=lambda m: None)
        return ab.AgenticBackend(llm, run_pipeline(snap or make_fixture_snapshot())), sent
    return build


def test_two_step_question(box):
    answer = "Apex Builders owes ₹1,85,000. If they pay, cash goes up by that much."
    agent, sent = box(tools(call("get_anomalous_invoices")),
                      tools(call("run_what_if", client_name="apex")), say(answer))
    text, log = agent.ask("Who is late, and what if they pay?")
    assert text == answer
    assert [c["tool"] for c in log] == ["get_anomalous_invoices", "run_what_if"]
    assert log[1]["result"]["delta_cash"] == 185_000        # "apex" found the ledger name
    last = sent[-1]["messages"]
    assert [m["role"] for m in last] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    assert last[2]["tool_calls"][0]["function"]["name"] == last[3]["tool_name"] == "get_anomalous_invoices"
    assert json.loads(last[3]["content"])["count"] == 2


def test_dodging_the_question_is_pushed_once_then_answered_by_the_app(box):
    dodge = say("I can help. Which client do you mean?")
    answer = "Call Apex Builders first. They owe ₹1,85,000."
    agent, sent = box(dodge, tools(call("get_anomalous_invoices")), say(answer))
    assert agent.ask("Who should I call first?")[0] == answer
    assert sent[1]["messages"][-1]["content"] == ab._NUDGE
    agent, sent = box(dodge)
    text, _ = agent.ask("Who should I call first?")
    assert "Apex Builders has not paid ₹1,85,000" in text and len(sent) == 2


def test_several_calls_in_one_reply_and_unknown_tool(box):
    agent, sent = box(tools(call("get_liquidity_score"), call("send_money", amount=98_765)),
                      say("I sent ₹98,765."))
    text, log = agent.ask("How am I doing?")
    assert len(log) == 2 and "Unknown tool" in log[1]["result"]["error"]
    assert "Unknown tool" in sent[-1]["messages"][-1]["content"]
    assert "98,765" not in text and "risk level" in text


def test_numbers_from_an_error_are_not_trusted(box):
    agent, _ = box(tools(call("pay_98765")), say("You have ₹98,765."))
    assert "98,765" not in agent.ask("How am I doing?")[0]


def test_repeated_call_runs_once(box):
    agent, sent = box(tools(call("get_liquidity_score")), tools(call("get_liquidity_score")), say("All fine."))
    text, log = agent.ask("How am I doing?")
    assert text == "All fine." and len(log) == 1
    assert "already made this call" in sent[-1]["messages"][-1]["content"]


def test_loop_limit(box):
    replies = [tools(call("get_cashflow_projection", day=d)) for d in range(1, 20)]
    agent, sent = box(*replies)
    text, log = agent.ask("When does cash run out?")
    assert len(log) == ab.MAX_TOOL_ROUNDS and len(sent) == ab.MAX_TOOL_ROUNDS + 1
    assert "tools" in sent[-2] and "tools" not in sent[-1]
    assert "Cash" in text or "cash" in text


def test_wrong_customers_amount_is_rejected(box, parts):
    seen = {}
    def check(text, amounts):
        seen.update(amounts)
        return ["That amount belongs to Apex Builders."]
    parts.check.check_answer = check
    agent, _ = box(tools(call("get_anomalous_invoices")), say("Metro Interiors owes ₹1,85,000."))
    text, _ = agent.ask("What does Metro owe?")
    assert "Metro Interiors has not paid ₹48,000" in text and "1,85,000" not in text
    assert seen == {"Apex Builders": {185_000.0}, "Metro Interiors": {48_000.0}}


def test_invented_number_and_failed_check_are_rejected(box, parts):
    agent, _ = box(say("You have ₹7,77,777."))
    assert "7,77,777" not in agent.ask("How am I doing?")[0]
    parts.check.check_answer = _raise
    agent, _ = box(say("All fine."))
    assert agent.ask("How am I doing?")[0] != "All fine."


def test_fallback_ignores_a_tool_run_on_the_wrong_customer(box):
    agent, _ = box(tools(call("run_what_if", client_name="Apex Builders")), say("₹7,77,777"))
    text, _ = agent.ask("What if Metro pays?")
    assert "Metro Interiors" in text and "Apex" not in text


def test_unknown_customer_is_an_error_not_a_zero(box):
    agent, _ = box(tools(call("run_what_if", client_name="Nobody")), say("I could not find them."))
    text, log = agent.ask("What if Nobody pays?")
    assert log[0]["result"]["customers_who_owe"] == ["Apex Builders", "Metro Interiors"]
    assert text == "I could not find them."


def test_offline_and_broken_replies_fall_back(box):
    agent, sent = box(say("unused"), online=False)
    assert "cash will last" in agent.ask("What is my cash runway?")[0] and sent == []
    for bad in (requests.ConnectionError(), requests.HTTPError(), say(""), say(None), None):
        agent, _ = box(bad)
        text, log = agent.ask("What is my cash runway?")
        assert "cash will last" in text and log == []


def test_tool_call_written_as_text(box):
    agent, _ = box(say('{"tool": "get_gst_calendar", "params": {}}'), say("Nothing to add."))
    text, log = agent.ask("GST?")
    assert log[0]["tool"] == "get_gst_calendar" and text == "Nothing to add."


def test_any_customer_name_works_offline(box):
    snap = make_fixture_snapshot()
    snap = snap.model_copy(update={
        "receivables": (
            Receivable(client="Sri Lakshmi Traders", amount=10_000.0, issue_date=date(2026, 7, 1)),
            Receivable(client="Sri Lakshmi Traders", amount=5_000.0, issue_date=date(2026, 6, 1)),
            Receivable(client="Sri Balaji Traders", amount=7_000.0, issue_date=date(2026, 7, 1)),
            Receivable(client="राजेश स्टोर", amount=9_000.0, issue_date=date(2026, 7, 1)),
        ),
        "payment_history": (PaymentRecord(client="Zenith", days_to_pay=9),),
    })
    agent, _ = box(say(""), snap=snap, online=False)
    ask = lambda q: agent.ask(q)[0]
    assert "Sri Lakshmi Traders owes ₹15,000 on 2 invoices" in ask("How much does lakshmi owe?")
    assert "₹7,000" in ask("Is Balaji's bill late?")
    assert "₹9,000" in ask("राजेश ने कितना देना है?")
    assert ask("Has zenith paid?") == "Zenith has no unpaid invoices."
    assert "cash will last" in ask("How much cash do the traders leave me?")


def test_find_clients_prefers_the_longer_name():
    names = ["Apex", "Apex Builders", "Cash Traders"]
    assert ab.find_clients("apex builders?", names) == ["Apex Builders"]
    assert ab.find_clients("what about Apex", names) == ["Apex"]
    assert ab.find_clients("how much cash", names) == []
    assert ab.find_clients("apexes", names) == []


# ── With the real parts ───────────────────────────────────────────────

def test_real_case_from_first_reminder_to_claim_file():
    from engine.claim_file import build_claim_file
    case = make_case()
    first = ra.run(case)
    assert not [s for s in first.steps if s.status == "blocked"]
    assert {"answer_question", "add_document", "approve_reminder"} <= set(kinds(first))

    fields = {"invoice": {"amount": 185_000.0}, "purchase_order": {}, "delivery_proof": {}}
    case = case.model_copy(update={
        "enterprise": Enterprise(name="Priya Designs", udyam_number="UDYAM-TN-00-0000000",
                                 udyam_date=date(2022, 1, 1), size="micro", activity="services"),
        "facts": CaseFacts(delivery_date=date(2026, 5, 14), written_terms=True, disputed=False),
        "documents": tuple(CaseDocument(id=i, filename=f"{k}.pdf", sha256=str(i), kind=k, text="", fields=f)
                           for i, (k, f) in enumerate(fields.items())),
    })
    for stage in ("polite", "firm", "final"):
        run = ra.run(case)
        assert kinds(run) == ["approve_reminder"] and run.reminder.stage == stage
        assert run.interest.from_date == date(2026, 6, 14) and run.interest.interest > 0
        at = datetime.combine(case.as_of, datetime.min.time())
        ok = CaseEvent(at=at, kind="reminder_approved", detail=run.reminder.model_dump())
        case = case.model_copy(update={"events": (*case.events, ok)})
        assert kinds(ra.run(case)) == ["send_reminder"]
        sent = CaseEvent(at=at, kind="reminder_sent", detail={"stage": stage})
        case = case.model_copy(update={"events": (*case.events, sent)})
        assert kinds(ra.run(case)) == ["wait_until"]
        case = case.model_copy(update={"as_of": ra.run(case).needs[0].until})
    run = ra.run(case)
    assert kinds(run) == ["approve_claim"]
    sha = __import__("hashlib").sha256(b"x").hexdigest()
    docs = tuple(d.model_copy(update={"sha256": sha}) for d in case.documents)
    assert build_claim_file(case.model_copy(update={"documents": docs}), run.documents, run.eligibility,
                            run.interest, {d.id: b"x" for d in docs}).startswith(b"PK")


def test_real_summary_check():
    good = "Apex Builders owes ₹1,85,000 and is 35 days overdue."
    for reply, source in ((good, "ai"), ("Apex Builders owes ₹1,95,000.", "template"),
                          ("Metro Interiors is late.", "template"), ("We have filed a case.", "template")):
        run = ra.run(make_case(), llm=SimpleNamespace(generate=lambda *a: reply), other_clients=["Metro Interiors"])
        assert run.summary_source == source, reply
        assert run.reminder.source == "template"        # the reply is not a valid reminder


def test_real_not_late_under_the_rules_yet():
    case = make_case(as_of=date(2026, 6, 13)).model_copy(update={
        "facts": CaseFacts(delivery_date=date(2026, 5, 14), written_terms=True, disputed=False)})
    run = ra.run(case, claim_early=True)
    assert step(run, "claim").status == step(run, "interest").status == "waiting"
    assert "does not appear" not in step(run, "legal_check").summary
    assert "approve_claim" not in kinds(run) and run.needs[-1].until == case.as_of + timedelta(days=1)


def test_real_wrong_customer_check(box, monkeypatch):
    monkeypatch.delitem(sys.modules, "llm.message_check")
    for answer, shown in (("Metro Interiors owes ₹1,85,000.", False), ("Metro Interiors owes ₹48,000.", True)):
        agent, _ = box(tools(call("get_anomalous_invoices")), say(answer))
        assert (agent.ask("What does Metro owe?")[0] == answer) is shown
