# llm/reminders.py
# Payment reminders for one late invoice: when the next one is due, and its text.
# Nothing here sends anything. The owner reads and approves every message.
# The Hindi wording has not been checked by a native speaker yet.

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from core.money import format_inr
from core.recovery import Language, RecoveryCase, ReminderDraft, Stage
from llm.message_check import check_message
from llm.prompts import SCHEMA_EMAIL

STAGES: tuple[Stage, ...] = ("polite", "firm", "final")

# These gaps are our choice, not a legal rule. A week gives the customer time to
# answer without letting the debt drift.
DAYS_AFTER_REMINDER = 7     # from one sent reminder to the next step
DAYS_AFTER_REPLY    = 7     # quiet time after the customer answers

WHATSAPP_MAX_WORDS = 59     # "under 60 words"

_HINDI_MONTHS = ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
                 "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर")


def _due_date(case: RecoveryCase) -> date:
    return case.invoice.issue_date + timedelta(days=case.invoice.terms_days)


def _show(d: date, language: Language = "en") -> str:
    month = _HINDI_MONTHS[d.month - 1] if language == "hi" else f"{d:%b}"
    return f"{d.day} {month} {d.year}"


def _may_mention_act(case: RecoveryCase, stage: Stage) -> bool:
    """The Act's late-payment rules are for registered micro and small suppliers."""
    e = case.enterprise
    return stage != "polite" and e.size in ("micro", "small") and bool(e.udyam_number)


# ── When ──────────────────────────────────────────────────────────────

def next_step(case: RecoveryCase) -> tuple[Stage | None, date | None, str]:
    """
    (stage to send now, date, reason).
      stage set:           send it now; the date is today (case.as_of)
      stage None, a date:  wait until that date
      stage None, no date: reminders are finished
    Only sent reminders count. One that was approved but not sent changes nothing.
    """
    due = _due_date(case)
    if case.as_of <= due:
        return None, due + timedelta(days=1), f"Payment is not late yet. It is due on {_show(due)}."

    sent = [e for e in case.events if e.kind == "reminder_sent"]
    replies = [e.at.date() for e in case.events if e.kind == "reply_received"]
    # A sent reminder with no known stage still reached the customer: treat it as polite.
    stages = [e.detail.get("stage") if e.detail.get("stage") in STAGES else "polite" for e in sent]
    step = max((STAGES.index(s) + 1 for s in stages), default=0)
    stage = STAGES[step] if step < len(STAGES) else None

    if stage is None and any(e.kind == "claim_prepared" for e in case.events):
        return None, None, "All reminders are sent and the claim file is prepared. No more reminders."

    last_sent = max((e.at.date() for e in sent), default=None)
    after_sent = last_sent + timedelta(days=DAYS_AFTER_REMINDER) if last_sent else due + timedelta(days=1)
    after_reply = max(replies) + timedelta(days=DAYS_AFTER_REPLY) if replies else after_sent
    ready = max(after_sent, after_reply)
    todo = f"send the {stage} reminder" if stage else "prepare the claim"

    if case.as_of < ready:
        why = (f"The customer replied on {_show(max(replies))}" if after_reply > after_sent
               else f"The last reminder went out on {_show(last_sent)}")
        return None, ready, f"{why}. Wait until {_show(ready)}, then {todo}."
    if stage is None:
        return None, None, "The final reminder got no payment. Prepare the claim."

    late = (case.as_of - due).days
    days = f"{late} day{'s' if late != 1 else ''}"
    if last_sent is None:
        return stage, case.as_of, f"Payment is {days} late and no reminder has been sent."
    return stage, case.as_of, (
        f"Payment is {days} late and the last reminder went out on {_show(last_sent)}. "
        f"Time to {todo}.")


# ── Fixed wording ─────────────────────────────────────────────────────

def _english(case: RecoveryCase, stage: Stage) -> tuple[str, str, str]:
    me, client = case.enterprise.name, case.invoice.client
    amount = format_inr(case.invoice.amount, paise=True)
    issued, due = _show(case.invoice.issue_date), _show(_due_date(case))
    late = (case.as_of - _due_date(case)).days
    days = f"{late} day{'s' if late != 1 else ''}"

    if stage == "polite":
        return (
            f"Payment reminder: invoice of {amount} dated {issued}",
            f"Dear {client} team,\n\n"
            f"I hope you are well. This is a gentle reminder about our invoice of {amount}, "
            f"dated {issued}. Payment was due on {due} and we have not received it yet.\n\n"
            f"If you have already paid, please share the payment details so we can update our "
            f"records. If not, could you tell us when we can expect it?\n\n"
            f"Thank you,\n{me}",
            f"Hello {client} team, a gentle reminder that our invoice of {amount} was due on {due}. "
            f"If you have already paid, please share the details. If not, could you tell us "
            f"when to expect it? Thank you, {me}",
        )

    act = _may_mention_act(case, stage)
    if stage == "firm":
        options = ("\n\nIf it stays unpaid, we may consider our options under the MSMED Act, 2006." if act else "")
        return (
            f"Overdue payment: invoice of {amount}, {days} overdue",
            f"Dear {client} team,\n\n"
            f"Our invoice of {amount}, dated {issued}, was due on {due}. It is now {days} overdue.\n\n"
            f"Please arrange the payment and send us a firm payment date. If there is any problem "
            f"with the invoice, please tell us in writing so we can sort it out.{options}\n\n"
            f"Regards,\n{me}",
            f"Hello {client} team, our invoice of {amount} was due on {due} and is now {days} overdue. "
            f"Please arrange the payment and send us a firm date. If there is any problem with "
            f"the invoice, please tell us. Regards, {me}",
        )

    options = ", including those under the MSMED Act, 2006" if act else ""
    return (
        f"Final reminder: invoice of {amount}, {days} overdue",
        f"Dear {client} team,\n\n"
        f"This is our final reminder about our invoice of {amount}, dated {issued}. "
        f"It was due on {due} and is now {days} overdue.\n\n"
        f"Please pay the full amount now, or reply in writing with the date you will pay. "
        f"If we do not hear from you, we will consider our options{options}.\n\n"
        f"We would much prefer to settle this directly with you.\n\n"
        f"Regards,\n{me}",
        f"Hello {client} team, this is our final reminder about our invoice of {amount}, due on {due} "
        f"and now {days} overdue. Please pay now or send us a payment date in writing. "
        f"We would prefer to settle this directly with you. Regards, {me}",
    )


def _hindi(case: RecoveryCase, stage: Stage) -> tuple[str, str, str]:
    me, client = case.enterprise.name, case.invoice.client
    amount = format_inr(case.invoice.amount, paise=True)
    issued, due = _show(case.invoice.issue_date, "hi"), _show(_due_date(case), "hi")
    late = (case.as_of - _due_date(case)).days

    if stage == "polite":
        return (
            f"भुगतान के लिए निवेदन: {issued} का {amount} का बिल",
            f"{client} टीम, नमस्कार।\n\n"
            f"आशा है आप सब कुशल हैं। {issued} के हमारे {amount} के बिल का भुगतान {due} तक होना था, "
            f"जो हमें अभी तक नहीं मिला है।\n\n"
            f"अगर आपने भुगतान कर दिया है, तो कृपया उसकी जानकारी भेज दें ताकि हम अपना हिसाब मिला सकें। "
            f"अगर नहीं, तो कृपया बता दें कि भुगतान कब तक हो पाएगा।\n\n"
            f"धन्यवाद,\n{me}",
            f"नमस्कार {client} टीम, हमारे {amount} के बिल का भुगतान {due} तक होना था। "
            f"अगर भुगतान हो गया है तो कृपया जानकारी भेज दें, नहीं तो बता दें कि कब तक हो पाएगा। "
            f"धन्यवाद, {me}",
        )

    act = _may_mention_act(case, stage)
    if stage == "firm":
        options = ("\n\nभुगतान न मिलने पर हम MSMED Act, 2006 के तहत अपने विकल्पों पर विचार कर सकते हैं।" if act else "")
        return (
            f"बकाया भुगतान: {amount} का बिल, {late} दिन की देरी",
            f"{client} टीम, नमस्कार।\n\n"
            f"{issued} के हमारे {amount} के बिल का भुगतान {due} तक होना था। "
            f"अब इसमें {late} दिन की देरी हो चुकी है।\n\n"
            f"कृपया यह भुगतान जल्द करवा दें और हमें इसकी पक्की तारीख बता दें। "
            f"अगर बिल को लेकर कोई दिक्कत है, तो कृपया हमें लिखकर बताएँ ताकि हम उसे सुलझा सकें।{options}\n\n"
            f"सादर,\n{me}",
            f"नमस्कार {client} टीम, हमारे {amount} के बिल का भुगतान {due} तक होना था और अब "
            f"{late} दिन की देरी हो चुकी है। कृपया भुगतान जल्द करवा दें और पक्की तारीख बता दें। "
            f"बिल में कोई दिक्कत हो तो ज़रूर बताएँ। सादर, {me}",
        )

    options = "इनमें MSMED Act, 2006 के तहत उपलब्ध विकल्प भी शामिल हैं। " if act else ""
    return (
        f"अंतिम अनुरोध: {amount} का बिल, {late} दिन की देरी",
        f"{client} टीम, नमस्कार।\n\n"
        f"{issued} के हमारे {amount} के बिल के बारे में यह हमारा अंतिम अनुरोध है। "
        f"इसका भुगतान {due} तक होना था और अब {late} दिन की देरी हो चुकी है।\n\n"
        f"कृपया अब पूरा भुगतान कर दें, या हमें लिखकर बताएँ कि भुगतान किस तारीख को होगा। "
        f"आपकी ओर से जवाब न मिलने पर हम अपने विकल्पों पर विचार करेंगे। {options}\n\n"
        f"हम चाहते हैं कि यह मामला आपसी बातचीत से ही सुलझ जाए।\n\n"
        f"सादर,\n{me}".replace(" \n", "\n"),
        f"नमस्कार {client} टीम, हमारे {amount} के बिल के बारे में यह हमारा अंतिम अनुरोध है। "
        f"भुगतान {due} तक होना था और अब {late} दिन की देरी हो चुकी है। कृपया अब पूरा भुगतान कर दें "
        f"या लिखकर तारीख बताएँ। सादर, {me}",
    )


def template_reminder(case: RecoveryCase, stage: Stage, language: Language) -> ReminderDraft:
    """Fixed wording that needs no AI. ValueError if the payment is not late yet."""
    if case.as_of <= _due_date(case):
        raise ValueError(f"This payment is not late yet. It is due on {_show(_due_date(case))}.")
    subject, body, whatsapp = (_hindi if language == "hi" else _english)(case, stage)
    return ReminderDraft(stage=stage, language=language, subject=subject, body=body, whatsapp=whatsapp)


# ── Wording from the local model ──────────────────────────────────────

# Wording about the law. Allowed only as "we will consider our options".
_LEGAL = re.compile(r"\b(?:legal\w*|law|laws|lawyer|advocate|court|tribunal|arbitration|msmed|msme|samadhaa?n"
                    r"|facilitation council|act,? 2006)\b|कानून|क़ानून|अदालत|कोर्ट|वकील|अधिनियम", re.I)
_CONSIDER = re.compile(r"\bconsider|विचार", re.I)
# Claims of certainty, and interest: no interest has been worked out for this message.
_TOO_SURE = re.compile(r"\b(?:entitled|liable|obliged|obligated|guarantee\w*|by law|penalt\w+|interest"
                       r"|section|we will (?:file|sue|take|initiate|start|proceed))\b|ब्याज|जुर्माना|धारा", re.I)
_PLACEHOLDER = re.compile(r"\[[^\]]*\]|\{[^}]*\}|<[^>]*>")

_STAGE_TONE = {
    "polite": "Gentle first reminder. Assume they may have forgotten or already paid.",
    "firm":   "Firm and respectful. Ask for a definite payment date.",
    "final":  "Final reminder. Serious but courteous. Ask for full payment or a written payment date.",
}


def _messages(case: RecoveryCase, stage: Stage, language: Language) -> list[dict]:
    if _may_mention_act(case, stage):
        law = "You may say once that we may consider our options under the MSMED Act, 2006. Nothing else about law."
    else:
        law = "Do not mention any law, court or legal step."
    if language == "hi":
        write_in = ("Write in natural, polite business Hindi in Devanagari script, using आप. "
                    "Keep both business names in English letters and all digits as 0-9.")
    else:
        write_in = "Write in simple, polite business English."
    system = (
        "You write payment reminders for the owner of a small Indian business.\n"
        f"{write_in}\n"
        "Copy the amount, dates and day count exactly. Add no other number, date or deadline.\n"
        "No threats, no insults, no mention of police or interest. Never say a case has been filed.\n"
        f"{law}\nReturn JSON only.\n"
    )
    user = (
        f"From (sign off with this name): {case.enterprise.name}\n"
        f"Customer: {case.invoice.client}\n"
        f"Invoice amount: {format_inr(case.invoice.amount, paise=True)}\n"
        f"Invoice date: {_show(case.invoice.issue_date, language)}\n"
        f"Payment was due on: {_show(_due_date(case), language)}\n"
        f"Days overdue: {(case.as_of - _due_date(case)).days}\n"
        f"Tone: {_STAGE_TONE[stage]}\n\n"
        "Write:\n- subject\n- body\n- whatsapp (under 50 words)\n"
        "Body and whatsapp must both name the amount and end with our name."
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _hindi_share(text: str, case: RecoveryCase) -> float:
    """Share of letters in Devanagari, leaving out what is meant to stay in Latin letters."""
    for name in (case.invoice.client, case.enterprise.name, "MSMED Act"):
        text = text.replace(name, " ")
    hindi = len(re.findall(r"[\u0900-\u0963]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return hindi / (hindi + latin) if hindi + latin else 0.0


def _usable(draft: ReminderDraft, case: RecoveryCase, other_clients: tuple[str, ...]) -> bool:
    parts = (draft.subject, draft.body, draft.whatsapp)
    text = "\n".join(parts)
    amount = format_inr(case.invoice.amount, paise=True)
    act_ok = _may_mention_act(case, draft.stage)

    if check_message(text, case, other_clients=other_clients):
        return False
    if case.invoice.client not in draft.body:
        return False
    if any(amount not in t or case.enterprise.name not in t for t in (draft.body, draft.whatsapp)):
        return False
    if len(draft.whatsapp.split()) > WHATSAPP_MAX_WORDS or _PLACEHOLDER.search(text):
        return False
    # The names are removed first: "Lawson Court Hotels" is a customer, not a legal threat.
    wording = [t.replace(case.invoice.client, " ").replace(case.enterprise.name, " ") for t in parts]
    if any(_TOO_SURE.search(t) for t in wording):
        return False
    if any(_LEGAL.search(t) and not (act_ok and _CONSIDER.search(t)) for t in wording):
        return False
    shares = [_hindi_share(t, case) for t in parts]
    return min(shares) >= 0.7 if draft.language == "hi" else max(shares) <= 0.05


def draft_reminder(
    case: RecoveryCase,
    stage: Stage,
    language: Language,
    llm=None,
    other_clients: tuple[str, ...] = (),
) -> ReminderDraft:
    """
    A reminder for the owner to read. `llm` is anything with generate(messages, schema).
    The model's text is used only if it passes every check; otherwise the fixed wording is.
    `source` on the result says which one it is.
    """
    fallback = template_reminder(case, stage, language)
    if llm is None:
        return fallback
    try:
        data = json.loads(llm.generate(_messages(case, stage, language), SCHEMA_EMAIL) or "")
        draft = ReminderDraft(stage=stage, language=language, source="ai",
                              **{k: data[k].strip() for k in ("subject", "body", "whatsapp")})
    except (ValueError, KeyError, TypeError, AttributeError):       # not the JSON we asked for
        return fallback
    return draft if _usable(draft, case, other_clients) else fallback
