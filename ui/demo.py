# ui/demo.py
# The guided demo screen. The story and all its logic are in agent/demo_story.py.
# Everything lives in st.session_state["demo"]: nothing is read from or written
# to the owner's ledger, and no message can be opened for sending.

from __future__ import annotations

import time
from datetime import date

import streamlit as st

from agent import demo_story as story
from agent.recovery_agent import run
from core.money import format_inr
from core.recovery import ReminderDraft
from core.words import RISK, days, invoice_status
from llm.message_check import check_message
from llm.reminders import draft_reminder

STEPS = ("Spot the late payment", "Remind the customer", "Understand the reply",
         "Check the papers", "Prepare the claim file")
KINDS = {"invoice": "Invoice", "purchase_order": "Purchase order", "delivery_proof": "Delivery proof",
         "messages": "WhatsApp chat", "other": "Other"}


def is_on() -> bool:
    return "demo" in st.session_state


def start() -> None:
    st.session_state.demo = {"step": 0}


def stop() -> None:
    st.session_state.pop("demo", None)


def _go(step: int) -> None:
    st.session_state.demo["step"] = step


@st.cache_data(show_spinner=False)
def _story():
    return story.load_story()


@st.cache_data(show_spinner="Reading the papers...")
def _read(_case, purchase_order: bool):
    """The papers never change, so they are read once."""
    files = story.papers(purchase_order)
    return files, story.with_papers(_case, files).documents


def render(llm, healthy: bool) -> None:
    state = st.session_state.demo
    step = state["step"]
    result, case = _story()
    others = tuple({r.client for r in result.snapshot.receivables} - {case.invoice.client})

    top, leave = st.columns([5, 1])
    top.caption(f"Guided demo · step {step + 1} of {len(STEPS)} · made-up business, nothing is saved or sent")
    leave.button("Leave demo", key="demo_leave", on_click=stop)
    st.progress((step + 1) / len(STEPS))
    st.markdown(f"## {step + 1}. {STEPS[step]}")

    if step == 0:
        ready = _spot(result, case, llm if healthy else None)
    elif step == 1:
        ready = _remind(case, others)
    else:
        case = story.with_reminder(case, ReminderDraft(**state["approved"]))
        if step == 2:
            ready = _reply(case, result, others, llm if healthy else None)
        else:
            case = story.with_reply(case, story.SAMPLE_REPLY)
            ready = _papers(case) if step == 3 else _claim(case, others)

    st.divider()
    back, _, forward = st.columns([1, 3, 1])
    if step:
        back.button("← Back", key="demo_back", on_click=_go, args=(step - 1,), use_container_width=True)
    if step < len(STEPS) - 1:
        forward.button("Next →", key="demo_next", type="primary", disabled=not ready,
                       on_click=_go, args=(step + 1,), use_container_width=True)
    else:
        forward.button("Start again", key="demo_again", on_click=start, use_container_width=True)


# ── 1. Spot ───────────────────────────────────────────────────────────

def _spot(result, case, llm) -> bool:
    from engine.what_if import what_if_scenario
    late = next(a for a in result.anomalies.anomalies if a.client == case.invoice.client)
    paid = what_if_scenario(result.snapshot, late.client)
    st.markdown(f"**{case.enterprise.name}** has {format_inr(result.snapshot.cash_balance)} in the bank. "
                f"One customer, **{late.client}**, has not paid **{format_inr(late.invoice_amount)}**.")
    with st.container(border=True):
        icon, status, why = invoice_status(late)
        st.markdown(f"{icon} **{late.client}: {status}**")
        st.markdown(why)
    now, then = st.columns(2)
    with now.container(border=True):
        st.metric("If they do not pay, your cash lasts", days(result.liquidity.runway_days),
                  delta=f"{RISK[result.liquidity.risk_level]} risk", delta_color="off", delta_arrow="off")
    with then.container(border=True):
        st.metric("If they pay, your cash lasts", days(paid.new_runway_days),
                  delta=f"{RISK[paid.new_risk_level]} risk", delta_color="off", delta_arrow="off")
    st.caption("Fixed formulas work out these numbers, not the AI. Days are counted down to the safety buffer "
               f"of {format_inr(result.snapshot.min_buffer)}.")

    if llm and not st.session_state.demo.get("loaded"):
        if st.button("Get the AI ready (press before you present)", key="demo_load"):
            with st.spinner("Loading the AI. The first time can take a few minutes..."):
                started = time.monotonic()
                answer = llm.generate([{"role": "user", "content": "Say ok"}], timeout=300)
            if answer:
                st.session_state.demo["loaded"] = f"The AI is ready. Loading took {time.monotonic() - started:.0f} seconds."
                st.rerun()
            st.warning("The AI did not answer. The demo will use its saved answer in step 3.")
    elif llm:
        st.caption(f"🟢 {st.session_state.demo['loaded']}")
    else:
        st.caption("The AI is off, so step 3 will use a saved answer.")
    return True


# ── 2. Remind ─────────────────────────────────────────────────────────

def _remind(case, others) -> bool:
    state = st.session_state.demo
    if "approved" in state:
        draft = ReminderDraft(**state["approved"])
        st.success("You approved this wording. Only now could it be opened in WhatsApp or email. "
                   "The demo sends nothing.")
        with st.container(border=True):
            st.text(draft.whatsapp)
        for problem in check_message(draft.whatsapp, case, other_clients=others):
            st.warning(problem)
        if st.button("Change it", key="demo_change"):
            del state["approved"]
            st.rerun()
        return True

    st.markdown("LedgeAI has written a polite reminder. **Nothing goes out until the owner approves it.**")
    language = st.radio("Language", ["en", "hi"], horizontal=True, key="demo_language",
                        format_func={"en": "English", "hi": "हिंदी (Hindi)"}.get)
    draft = draft_reminder(case, "polite", language)
    text = st.text_area("WhatsApp message (you can edit it)", value=draft.whatsapp, height=190,
                        key=f"demo_wording_{language}")
    if st.button("✅ Approve wording", key="demo_approve", type="primary", disabled=not text.strip()):
        state["approved"] = draft.model_copy(update={"whatsapp": text}).model_dump()
        st.rerun()
    return False


# ── 3. Reply ──────────────────────────────────────────────────────────

def _reply(case, result, others, llm) -> bool:
    state = st.session_state.demo
    st.markdown(f"{case.invoice.client} writes back the same day. What should the owner do now?")
    with st.form("demo_reply"):
        text = st.text_area("Their reply (try your own, in English or Hindi)", max_chars=600,
                            value=state.get("reply", story.SAMPLE_REPLY), height=90)
        asked = st.form_submit_button("✨ Ask the AI what to do next", type="primary")
    if asked and text.strip():
        state["reply"] = text.strip()
        with st.spinner("The AI is reading the case on this computer..."):
            started = time.monotonic()
            plan, source = story.advice(story.with_reply(case, state["reply"]), result, others, llm)
        state["plan"] = (plan, source, time.monotonic() - started)

    if "plan" not in state:
        return True         # the presenter may skip ahead
    plan, source, seconds = state["plan"]
    left, right = st.columns(2)
    with left.container(border=True):
        st.markdown("**✨ The AI suggests**" if source != "rules" else "**Suggested next step**")
        st.markdown(plan.move.text)
        if source != "rules" and plan.reason != plan.move.text:
            st.markdown(f"Why: {plan.reason}")
    with right.container(border=True):
        st.markdown("**Fixed rules alone would say**")
        st.markdown(plan.rules_move.text)
    st.caption({
        "live": f"Answered live on this computer in {seconds:.0f} seconds.",
        "saved": "This is a saved answer from an earlier run of the same AI model, because the AI is off or too slow now.",
        "rules": "The AI gave no usable answer to this reply, so this comes from the fixed rules.",
    }[source])
    st.caption("The AI may only pick a step the rules allow. It cannot send, save or file anything.")
    return True


# ── 4. Papers ─────────────────────────────────────────────────────────

def _papers(case) -> bool:
    state = st.session_state.demo
    have_order = state.get("purchase_order", False)
    if state.get("reply", story.SAMPLE_REPLY) != story.SAMPLE_REPLY:
        st.caption(f"The story goes on with the sample reply: “{story.SAMPLE_REPLY}”")
    st.markdown("The owner checks the bank and no payment has arrived. "
                "So LedgeAI checks whether the papers would support a claim.")
    _, documents = _read(case, have_order)
    check = run(case.model_copy(update={"documents": documents})).documents
    for doc in documents:
        f = doc.fields
        found = [str(f[k]) for k in ("invoice_no", "po_no") if k in f][:1]
        found += [format_inr(f["amount"])] if "amount" in f else []
        found += [f"received {date.fromisoformat(f['delivery_date']):%d %b %Y}"] if "delivery_date" in f else []
        with st.container(border=True):
            st.markdown(f"✅ **{KINDS[doc.kind]}**" + (f": {', '.join(found)}" if found else ""))
    for kind in check.missing:
        st.warning(f"Missing: {KINDS[kind].lower()}")
    for problem in check.problems:
        st.warning(problem)
    if not have_order:
        if st.button("Add the missing purchase order", key="demo_order", type="primary"):
            state["purchase_order"] = True
            st.rerun()
    elif check.ready:
        st.success("Nothing is missing, and the papers agree with each other.")
    return have_order


# ── 5. Claim ──────────────────────────────────────────────────────────

def _claim(case, others) -> bool:
    files, documents = _read(case, True)
    case = story.to_claim_day(case.model_copy(update={"documents": documents}))
    state = run(case, other_clients=others)
    sent = [f"{e.detail['stage']} ({e.at:%d %b})" for e in case.events if e.kind == "reminder_sent"]
    st.markdown(f"Three weeks pass. The owner has approved and sent each reminder: {', '.join(sent)}. "
                f"It is now **{case.as_of:%d %b %Y}** and {case.invoice.client} still has not paid.")
    unpaid, interest, total = st.columns(3)
    unpaid.metric("Invoice", format_inr(case.invoice.amount))
    interest.metric("Estimated interest", format_inr(state.interest.interest))
    total.metric("Total", format_inr(state.interest.total))
    with st.expander("Why LedgeAI thinks the MSMED Act may apply"):
        for reason in state.eligibility.reasons:
            st.markdown(f"- {reason}")
        for caveat in state.eligibility.caveats:
            st.caption(f"⚠️ {caveat}")
    if not st.session_state.demo.get("claim"):
        if st.button("Approve and prepare the claim file", key="demo_claim", type="primary"):
            st.session_state.demo["claim"] = True
            st.rerun()
        return True
    st.success("The claim file is ready: a summary, the four papers, the reminders sent and a file list.")
    st.download_button("⬇️ Download the sample claim file (ZIP)", story.claim_zip(case, state, files),
                       file_name="SAMPLE_claim_file.zip", mime="application/zip", key="demo_download")
    st.caption("It is a draft for a CA or lawyer to check. LedgeAI files nothing.")
    return True
