"""Reminder timing, wording, and the checks a message must pass."""

import json
from datetime import date, datetime

import pytest

from core.recovery import CaseDocument, CaseEvent, CaseInvoice, Enterprise, RecoveryCase
from llm.message_check import check_answer, check_message
from llm.reminders import draft_reminder, next_step, template_reminder

REGISTERED = Enterprise(name="Priya Designs", udyam_number="UDYAM-TN-00-0000000", size="micro")


def make_case(events=(), as_of=date(2026, 7, 18), enterprise=REGISTERED, **invoice):
    inv = dict(id=1, client="Apex Builders", amount=185000.0, issue_date=date(2026, 5, 14), terms_days=30)
    return RecoveryCase(
        as_of=as_of, enterprise=enterprise, invoice=CaseInvoice(**{**inv, **invoice}),
        events=tuple(CaseEvent(at=datetime(2026, m, d, 10), kind=k, detail=detail) for m, d, k, detail in events),
    )


def sent(month, day, stage):
    return (month, day, "reminder_sent", {"stage": stage})


CASE = make_case()      # due 13 Jun 2026, 35 days overdue, 65 days since issue


# ── check_message ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "Please pay ₹1,85,000.", "Rs. 1,85,000/- is due", "Rs.185000", "INR 1,85,000.00", "₹१,८५,०००",
    "1.85 lakh", "₹1.85 लाख", "१.८५ लाख रुपये", "1 lakh 85 thousand", "₹185k", "1.85L",
    "issued 14 May 2026, due 13 June 2026", "due on 13/06/2026", "2026-05-14", "13th June", "June 13, 2026",
    "13-Jun-26", "13 जून 2026", "१३ जून २०२६", "your May 2026 invoice",
    "35 days overdue", "35 दिन की देरी", "30 days credit", "sent 65 days ago",
    "the MSMED Act, 2006", "UDYAM-TN-00-0000000", "1. Pay\n2. Reply",
    "We have not filed a case.", "In case payment has already been sent, ignore this.", "Please check your case and file.", "फिर से निवेदन",
])
def test_true_statements_pass(text):
    assert check_message(text, CASE) == []


@pytest.mark.parametrize("text", [
    "₹62,000", "₹1,85,001", "₹1,88,700", "₹१,८८,७००", "1.88 lakh", "1.58 लाख", "2 crore", "Rs 18500",
    "due on 13 July 2026", "due 14 June", "13 जुलाई 2026", "13/06/2025", "31/02/2026", "June 2025",
    "due on 14 May 2026",                   # a real date, but not the due date
    "36 days overdue", "30 days overdue", "३६ दिन की देरी", "pay within 7 days", "2 weeks late", "3 महीने",
    "18% interest", "२४ प्रतिशत", "sixty days", "one lakh eighty five thousand", "डेढ़ लाख", "invoice INV-2043",
])
def test_wrong_facts_are_flagged(text):
    assert len(check_message(text, CASE)) >= 1


def test_extra_allowed_covers_interest_total_and_rate():
    text = "Interest at 16.5% is ₹3,000, total ₹1,88,000."
    assert len(check_message(text, CASE)) == 3
    assert check_message(text, CASE, {3000.0, 188000.0, 16.5}) == []


def test_other_customers_names():
    others = ("Metro Interiors Pvt. Ltd.", "Apex", "Apex Builders")
    assert check_message("Dear Apex Builders, thank you", CASE, other_clients=others) == []
    assert "Metro Interiors" in check_message("as with metro  interiors", CASE, other_clients=others)[0]
    assert check_message("Dear Apex team", CASE, other_clients=others)
    # a longer name that starts with this customer's name is still someone else
    assert check_message("Dear Apex Builders South", CASE, other_clients=("Apex Builders South",))


def test_names_and_references_are_not_read_as_facts():
    case = make_case(client="24x7 Police Canteen")
    assert check_message("Dear 24x7 Police Canteen, please pay ₹1,85,000", case) == []
    doc = CaseDocument(id=1, filename="a", sha256="x", kind="invoice", text="", fields={"invoice_no": "36"})
    case = CASE.model_copy(update={"documents": (doc,)})
    assert check_message("Invoice no. 36", case) == []
    assert check_message("36 days overdue", case)
    assert check_message("₹36", case)


@pytest.mark.parametrize("text", [
    "We will go to the police.", "An FIR will follow", "This is criminal", "you are a cheater", "fraud",
    "Pay now or else.", "defaulter", "We have already filed a case against you.", "We've filed a complaint",
    "A legal notice has been sent.", "Your case has been registered",
    "हम पुलिस में जाएंगे", "आपने धोखा दिया", "आप चोर हैं", "आपके खिलाफ केस दर्ज कर दिया है", "शिकायत दर्ज की गई है",
    "aap chor ho", "police mein jayenge", "case file kar diya hai", "dekh lenge",
])
def test_threats_and_false_claims_are_flagged(text):
    assert check_message(text, CASE)


# ── check_answer ──────────────────────────────────────────────────────

OWED = {"Apex Builders": {185000.0}, "Metro Interiors": {62000.0, 40000.0}, "Sai Homes": {40000.0}}


@pytest.mark.parametrize("text", [
    "Metro Interiors owes ₹1,85,000.", "Metro owes you Rs. 1.85 lakh", "**Metro Interiors** owes **₹१,८५,०००**.",
    "Apex Builders is fine. Metro Interiors owes Rs. 1,85,000.",
])
def test_amount_given_to_wrong_customer(text):
    assert check_answer(text, OWED) == [check_answer(text, OWED)[0]]
    assert "belongs to Apex Builders, not Metro Interiors" in check_answer(text, OWED)[0]


@pytest.mark.parametrize("text", [
    "Apex Builders owes ₹1,85,000.", "Metro Interiors owes ₹40,000.", "Sai Homes owes ₹40,000.",
    "₹1,85,000 is overdue.", "Apex Builders owes ₹1,85,000 and Metro Interiors owes ₹62,000.",
    "Metro Interiors is 35 days late.", "Metro Interiors owes ₹99,999.", "",
])
def test_good_or_unclear_answers_are_left_alone(text):
    assert check_answer(text, OWED) == []


# ── next_step ─────────────────────────────────────────────────────────

def test_nothing_before_or_on_the_due_date():
    for day in (1, 13):
        stage, when, why = next_step(make_case(as_of=date(2026, 6, day)))
        assert (stage, when) == (None, date(2026, 6, 14)) and "13 Jun 2026" in why
    assert next_step(make_case(as_of=date(2026, 6, 14)))[0] == "polite"


@pytest.mark.parametrize("events, stage, when", [
    ([], "polite", date(2026, 7, 18)),
    ([(7, 1, "reminder_approved", {"stage": "polite"})], "polite", date(2026, 7, 18)),     # approved, not sent
    ([sent(7, 12, "polite")], None, date(2026, 7, 19)),
    ([sent(7, 11, "polite")], "firm", date(2026, 7, 18)),
    ([sent(7, 1, "polite"), sent(7, 11, "firm")], "final", date(2026, 7, 18)),
    ([sent(7, 1, "polite"), (7, 15, "reply_received", {})], None, date(2026, 7, 22)),
    ([sent(7, 1, "polite"), (7, 11, "reply_received", {})], "firm", date(2026, 7, 18)),
    ([(7, 16, "reply_received", {})], None, date(2026, 7, 23)),
    ([sent(7, 1, "firm"), sent(7, 5, "polite")], "final", date(2026, 7, 18)),              # never steps back
    ([sent(7, 1, "unknown")], "firm", date(2026, 7, 18)),
])
def test_steps(events, stage, when):
    got = next_step(make_case(events))
    assert got[:2] == (stage, when) and got[2]


def test_after_final_only_the_claim():
    stage, when, why = next_step(make_case([sent(7, 15, "final")]))
    assert (stage, when) == (None, date(2026, 7, 22)) and "prepare the claim" in why
    stage, when, why = next_step(make_case([sent(7, 1, "final")]))
    assert (stage, when) == (None, None) and "Prepare the claim" in why
    done = next_step(make_case([sent(7, 1, "final"), (7, 10, "claim_prepared", {})]))
    assert done[:2] == (None, None) and "No more reminders" in done[2]


# ── Templates ─────────────────────────────────────────────────────────

ALL = [(s, l) for s in ("polite", "firm", "final") for l in ("en", "hi")]


@pytest.mark.parametrize("stage, language", ALL)
@pytest.mark.parametrize("case", [
    CASE, make_case(enterprise=Enterprise(name="Priya Designs")), make_case(as_of=date(2026, 6, 14)),
    make_case(client="Sri Venkateswara Timber and Hardware Traders Pvt Ltd"),
    make_case(amount=1500.50, client="24x7 Traders", terms_days=0, issue_date=date(2026, 2, 1)),
])
def test_templates_pass_the_check(case, stage, language):
    d = template_reminder(case, stage, language)
    for part in (d.subject, d.body, d.whatsapp):
        assert check_message(part, case) == []
    assert d.body.endswith(case.enterprise.name) and d.whatsapp.endswith(case.enterprise.name)
    assert case.invoice.client in d.body and len(d.whatsapp.split()) < 60
    assert d.source == "template" and "  " not in d.body and " \n" not in d.body


@pytest.mark.parametrize("language", ["en", "hi"])
def test_act_is_named_only_for_registered_micro_and_small(language):
    def names_act(stage, **e):
        d = template_reminder(make_case(enterprise=Enterprise(name="P", **e)), stage, language)
        return "MSMED" in d.subject + d.body + d.whatsapp
    ok = dict(size="small", udyam_number="U")
    assert names_act("firm", **ok) and names_act("final", **ok) and not names_act("polite", **ok)
    for bad in (dict(size="medium", udyam_number="U"), dict(size="micro"), dict(udyam_number="U")):
        assert not names_act("firm", **bad) and not names_act("final", **bad)


def test_no_reminder_before_payment_is_late():
    with pytest.raises(ValueError, match="not late yet"):
        template_reminder(make_case(as_of=date(2026, 6, 13)), "polite", "en")


# ── Drafts from the model ─────────────────────────────────────────────

class FakeLLM:
    def __init__(self, reply):
        self.reply = reply if reply is None or isinstance(reply, str) else json.dumps(reply)

    def generate(self, messages, schema=None):
        self.messages, self.schema = messages, schema
        return self.reply


EN = {
    "subject": "Invoice of ₹1,85,000",
    "body": "Dear Apex Builders,\nOur invoice of ₹1,85,000 was due on 13 June 2026. Please share a payment date."
            "\nRegards,\nPriya Designs",
    "whatsapp": "Hello, our invoice of ₹1,85,000 is 35 days overdue. Please share a date. Priya Designs",
}
HI = {
    "subject": "बकाया बिल ₹1,85,000",
    "body": "Apex Builders टीम, नमस्कार।\nहमारे ₹1,85,000 के बिल का भुगतान 13 जून 2026 तक होना था। "
            "कृपया भुगतान की तारीख बताएँ।\nसादर,\nPriya Designs",
    "whatsapp": "नमस्कार, हमारे ₹1,85,000 के बिल में 35 दिन की देरी है। कृपया तारीख बताएँ। Priya Designs",
}


def test_good_drafts_are_used():
    llm = FakeLLM(EN)
    d = draft_reminder(CASE, "firm", "en", llm)
    assert d.source == "ai" and d.body == EN["body"]
    assert llm.schema["required"] == ["subject", "body", "whatsapp"]
    facts = llm.messages[1]["content"]
    assert "₹1,85,000" in facts and "13 Jun 2026" in facts and "35" in facts
    assert draft_reminder(CASE, "firm", "hi", FakeLLM(HI)).source == "ai"


@pytest.mark.parametrize("language, reply", [
    ("en", None), ("en", "{broken"), ("en", "[]"), ("en", {"subject": "x"}), ("en", {**EN, "body": 5}),
    ("en", {**EN, "body": EN["body"].replace("1,85,000", "1,88,700")}),
    ("en", {**EN, "subject": "₹62,000"}),
    ("en", HI), ("hi", EN), ("hi", {**HI, "whatsapp": EN["whatsapp"]}),
    ("en", {**EN, "body": EN["body"].replace("Apex Builders", "Sir")}),
    ("en", {**EN, "whatsapp": EN["whatsapp"].replace("Priya Designs", "[Your Name]")}),
    ("en", {**EN, "whatsapp": EN["whatsapp"] + " please" * 60}),
    ("en", {**EN, "body": "We are legally entitled to interest. " + EN["body"]}),
    ("en", {**EN, "body": "We will go to court. " + EN["body"]}),
    ("en", {**EN, "body": "Metro Interiors has paid. " + EN["body"]}),
])
def test_bad_drafts_fall_back(language, reply):
    d = draft_reminder(CASE, "firm", language, FakeLLM(reply), other_clients=("Metro Interiors",))
    assert d == template_reminder(CASE, "firm", language)


def test_model_may_name_the_act_only_when_we_may():
    reply = {**EN, "body": "We may consider our options under the MSMED Act, 2006. " + EN["body"]}
    assert draft_reminder(CASE, "firm", "en", FakeLLM(reply)).source == "ai"
    assert draft_reminder(CASE, "polite", "en", FakeLLM(reply)).source == "template"
    unregistered = make_case(enterprise=Enterprise(name="Priya Designs"))
    assert draft_reminder(unregistered, "firm", "en", FakeLLM(reply)).source == "template"
