# ui/recovery.py
# Recovery tab: works one late invoice from documents to claim file.
# agent/recovery_agent.py decides what comes next. This screen shows it and is
# the only place that records what the owner approved, sent or answered.

from __future__ import annotations

import hashlib
import urllib.parse
from datetime import date

import pandas as pd
import streamlit as st

from agent.planner import Plan, make_plan
from agent.recovery_agent import AgentRun, pick_case, run
from core.case_store import (
    add_document, add_event, document_bytes, load_case, remove_document, save_facts,
)
from core.db import get_session
from core.ledger import open_invoices
from core.money import format_inr
from core.recovery import CaseEvent, CaseFacts, RecoveryCase, ReminderDraft
from core.repository import is_demo
from core.schemas import AnalysisResult
from data.documents import read_document
from data.sample_case import sample_documents, sample_purchase_order
from engine.claim_file import build_claim_file
from engine.document_check import suggest_facts
from llm.backend import OllamaBackend
from llm.message_check import check_message
from llm.reminders import draft_reminder

KINDS = {
    "invoice": "Invoice", "purchase_order": "Purchase order", "delivery_proof": "Delivery proof",
    "messages": "Messages", "other": "Other",
}
FIELDS = {"invoice_no": "Invoice number", "po_no": "Purchase order number", "client": "Customer",
          "amount": "Total amount", "issue_date": "Invoice date", "delivery_date": "Delivery date",
          "po_date": "Order date", "terms_days": "Days to pay"}
KIND_FIELDS = {
    "invoice": ("invoice_no", "client", "amount", "issue_date", "terms_days", "po_no"),
    "purchase_order": ("po_no", "client", "amount", "po_date"),
    "delivery_proof": ("delivery_date", "client", "invoice_no", "po_no"),
}
STEPS = {"documents": "Documents", "legal_check": "MSMED Act check", "interest": "Interest",
         "reminder": "Reminders", "claim": "Claim file"}
ICONS = {"done": "✅", "waiting": "⏳", "blocked": "⚠️"}
LANGUAGES = {"en": "English", "hi": "हिंदी (Hindi)"}
YES_NO = {None: "Not answered", True: "Yes", False: "No"}


def last_steps() -> dict[str, CaseEvent]:
    """The latest message, reply or claim for each customer with an open invoice."""
    kinds = ("reminder_sent", "reply_received", "claim_prepared")
    with get_session() as sess:
        events = [(i.client, e) for i in open_invoices(sess) for e in load_case(sess, i.id).events if e.kind in kinds]
    return {client: e for client, e in sorted(events, key=lambda x: x[1].at)}


def render(result: AnalysisResult, llm: OllamaBackend, healthy: bool) -> None:
    st.markdown("### 🤝 Get a late invoice paid")
    st.caption("LedgeAI works through the steps and stops when it needs you. "
               "It never sends a message or files a claim itself.")

    with get_session() as sess:
        cases = {i.id: load_case(sess, i.id) for i in open_invoices(sess)}
        demo = is_demo(sess)
    late = {i: c for i, c in cases.items()
            if (c.as_of - c.invoice.issue_date).days > c.invoice.terms_days}
    if not late:
        st.info("No open invoice is past its due date.")
        return

    pick = pick_case(result, late.values())
    ids = list(late)
    if pick:
        st.info(f"**Start with {pick.client}.** {pick.reason}")
    asked = st.session_state.pop("recovery_client", None)      # opened from the dashboard
    if theirs := [i for i in ids if late[i].invoice.client == asked]:
        st.session_state.recovery_invoice = theirs[0]
    chosen = st.selectbox(
        "Invoice", ids, index=ids.index(pick.invoice_id) if pick else 0, key="recovery_invoice",
        format_func=lambda i: f"{late[i].invoice.client}: {format_inr(late[i].invoice.amount)}, "
                              f"{late[i].invoice.issue_date:%d %b %Y}",
    )
    case = late[chosen]
    others = tuple({c.invoice.client for c in cases.values()} - {case.invoice.client})
    early = st.session_state.get(f"claim_early_{chosen}", False)
    state = run(case, claim_early=early, other_clients=others)

    if llm and healthy:
        _plan(case, state, result, llm, others)
    st.markdown("#### What to do next")
    for need in state.needs:
        st.markdown(f"- {need.text}")
    for step in state.steps:
        st.markdown(f"{ICONS[step.status]} **{STEPS[step.name]}**")
        st.caption(step.summary)
    st.divider()

    _documents(case, demo)
    _facts(case)
    _reminder(case, state, others, llm if healthy else None)
    _claim(case, state)
    _history(case)


def _plan(case: RecoveryCase, state: AgentRun, result: AnalysisResult, llm, others: tuple[str, ...]) -> None:
    """The AI's advice on the next step. It changes nothing by itself."""
    # Kept only while the case stays the same, so old advice is never shown
    key = "ai_plan_" + hashlib.sha256((llm.model + case.model_dump_json() + state.model_dump_json()).encode()).hexdigest()[:12]
    if key not in st.session_state:
        if not st.button("✨ Ask the AI what to do next", key="plan_ai",
                         help="It reads the messages, papers and payment history, then suggests one step."):
            return
        with st.spinner("Looking at the case. This can take a minute without a graphics card..."):
            st.session_state[key] = make_plan(case, state, result, llm, others)
    plan: Plan = st.session_state[key]
    with st.container(border=True):
        if plan.source == "rules":
            st.markdown(f"**Suggested next step:** {plan.move.text}")
            st.caption("The AI gave no usable answer, so this comes from the fixed rules.")
            return
        st.markdown(f"**✨ The AI suggests:** {plan.move.text}")
        if plan.reason != plan.move.text:
            st.markdown(f"Why: {plan.reason}")
        st.caption(f"It looked at: {', '.join(plan.looked_at)}. This is advice, so please check it yourself.")
        if plan.move.id != plan.rules_move.id:
            st.caption(f"The fixed rules would start with: {plan.rules_move.text}")


def _record(invoice_id: int, kind: str, detail: dict) -> None:
    with get_session() as sess:
        add_event(sess, invoice_id, kind, detail)
    st.rerun()


# ── Documents and answers ─────────────────────────────────────────────

def _documents(case: RecoveryCase, demo: bool) -> None:
    cid = case.invoice.id
    with st.expander(f"📎 Documents ({len(case.documents)})", expanded=not case.documents):
        for doc in case.documents:
            c1, c2 = st.columns([5, 1])
            c1.markdown(f"**{KINDS[doc.kind]}** · `{doc.filename}`")
            for warning in doc.warnings:
                c1.caption(f"⚠️ {warning}")
            if c2.button("Remove", key=f"rm_doc_{doc.id}"):
                with get_session() as sess:
                    remove_document(sess, cid, doc.id)
                st.rerun()

        if demo and case.invoice.client == "Apex Builders":
            c1, c2 = st.columns(2)
            if c1.button("Add sample documents", key="sample_docs"):
                _add_files(cid, sample_documents())
            if c2.button("Add sample purchase order", key="sample_po"):
                _add_files(cid, [sample_purchase_order()])

        up = st.file_uploader("Add a document (PDF, scan, photo, or a chat exported as .txt)",
                              key=f"case_upload_{cid}")
        if up is None:
            return
        data = up.getvalue()
        parsed = _read_once(up.name, data)
        for warning in parsed.warnings:
            st.warning(warning)
        kind = st.selectbox("What is this document?", list(KINDS), index=list(KINDS).index(parsed.kind),
                            format_func=KINDS.get, key=f"case_kind_{hashlib.sha256(data).hexdigest()[:8]}")
        try:
            fields = _correct_fields(kind, parsed.fields, hashlib.sha256(data).hexdigest()[:8])
        except ValueError as e:
            st.error(str(e))
            return
        if st.button("Add to this case", key="case_add_doc", type="primary"):
            with get_session() as sess:
                added = add_document(sess, cid, up.name, data,
                                     parsed.model_copy(update={"kind": kind, "fields": fields}))
                changed = sorted(k for k in {*fields, *parsed.fields} if fields.get(k) != parsed.fields.get(k))
                if added and changed:      # keep a record that these did not come from the file
                    add_event(sess, cid, "note", {"text": f"Owner entered or corrected in {up.name}: "
                                                  + ", ".join(FIELDS[k] for k in changed)})
            if added:
                st.rerun()
            st.info("This file is already in the case.")


@st.cache_data(show_spinner="Reading the file...", max_entries=20)
def _read_once(name: str, data: bytes):
    """Scans take a few seconds a page, and the screen redraws on every click."""
    return read_document(name, data)


def _correct_fields(kind: str, read: dict, version: str) -> dict:
    """What was read from the file, with the owner's corrections. Blank means not shown."""
    if kind not in KIND_FIELDS:
        return read
    st.caption("Check what was read. Correct it to match the document, and leave blank what it does not show. "
               "Dates as YYYY-MM-DD.")
    columns, fields = st.columns(2), {}
    for n, key in enumerate(KIND_FIELDS[kind]):
        text = columns[n % 2].text_input(FIELDS[key], value=str(read.get(key, "")),
                                         key=f"field_{version}_{kind}_{key}").strip()
        if not text:
            continue
        try:
            if key == "amount":
                fields[key] = float(text.replace(",", "").replace("₹", ""))
                if not 0 < fields[key] < 1e12:
                    raise ValueError
            elif key == "terms_days":
                fields[key] = int(text)
            elif key.endswith("_date"):
                fields[key] = date.fromisoformat(text).isoformat()
            else:
                fields[key] = text
        except ValueError:
            raise ValueError(f"{FIELDS[key]} is not valid: {text}") from None
    return fields


def _add_files(invoice_id: int, files: list[tuple[str, bytes]]) -> None:
    with get_session() as sess:
        for name, data in files:
            add_document(sess, invoice_id, name, data, read_document(name, data))
    st.rerun()


def _facts(case: RecoveryCase) -> None:
    facts = case.facts
    found = suggest_facts(case).delivery_date
    unanswered = None in (facts.delivery_date, facts.written_terms, facts.disputed)
    with st.expander("❓ Questions only you can answer", expanded=unanswered and bool(case.documents)):
        with st.form(f"facts_{case.invoice.id}"):
            if found and not facts.delivery_date:
                st.caption("The date below was read from your delivery proof. Please check it.")
            delivered = st.date_input("When did the customer accept the goods or the finished work?",
                                      value=facts.delivery_date or found, max_value=case.as_of)
            options = list(YES_NO)
            terms = st.radio(f"Was the payment period ({case.invoice.terms_days} days) agreed in writing?",
                             options, index=options.index(facts.written_terms),
                             format_func=YES_NO.get, horizontal=True)
            disputed = st.radio("Has the customer objected in writing to the goods, work or bill?",
                                options, index=options.index(facts.disputed),
                                format_func=YES_NO.get, horizontal=True)
            if st.form_submit_button("Save answers"):
                with get_session() as sess:
                    save_facts(sess, case.invoice.id, CaseFacts(
                        delivery_date=delivered, written_terms=terms, disputed=disputed))
                st.rerun()


# ── Reminders ─────────────────────────────────────────────────────────

def _reminder(case: RecoveryCase, state: AgentRun, others: tuple[str, ...], llm) -> None:
    cid, draft = case.invoice.id, state.reminder
    if draft and any(n.kind == "send_reminder" for n in state.needs):
        st.markdown(f"#### ✉️ {draft.stage.title()} reminder")
        _send_buttons(case, draft, others)
        with st.expander("Change the wording"):
            _reminder_form(case, draft)
    elif draft:
        st.markdown(f"#### ✉️ {draft.stage.title()} reminder")
        language = st.radio("Language", list(LANGUAGES), format_func=LANGUAGES.get,
                            horizontal=True, key=f"lang_{cid}")
        ai_key = f"ai_reminder_{cid}_{draft.stage}_{language}_{case.as_of}"
        if llm and st.button("✨ Write it with AI", key="reminder_ai"):
            with st.spinner("Writing..."):
                st.session_state[ai_key] = draft_reminder(case, draft.stage, language, llm, others)
        _reminder_form(case, st.session_state.get(ai_key) or draft_reminder(case, draft.stage, language))
        st.caption("Check it, edit if needed, then approve. Nothing is sent until you press send.")

    if any(e.kind == "reminder_sent" for e in case.events):
        with st.expander("💬 The customer replied"):
            with st.form(f"reply_{cid}", clear_on_submit=True):
                text = st.text_area("What did they say?")
                if st.form_submit_button("Save reply"):
                    if text.strip():
                        _record(cid, "reply_received", {"text": text.strip()})
                    st.error("Write what they said first.")


def _reminder_form(case: RecoveryCase, draft: ReminderDraft) -> None:
    # New draft, new widgets: otherwise the boxes would keep the previous edits
    version = hashlib.sha256(draft.model_dump_json().encode()).hexdigest()[:8]
    with st.form(f"reminder_{case.invoice.id}_{version}"):
        subject = st.text_input("Subject", value=draft.subject)
        c1, c2 = st.columns([3, 2])
        body = c1.text_area("Email body", value=draft.body, height=260)
        whatsapp = c2.text_area("WhatsApp message", value=draft.whatsapp, height=260)
        if st.form_submit_button("✅ Approve wording"):
            _record(case.invoice.id, "reminder_approved", {
                "stage": draft.stage, "language": draft.language,
                "subject": subject, "body": body, "whatsapp": whatsapp,
            })


def _send_buttons(case: RecoveryCase, approved: ReminderDraft, others: tuple[str, ...]) -> None:
    problems = check_message("\n".join((approved.subject, approved.body, approved.whatsapp)),
                             case, other_clients=others)
    if problems:
        st.warning("Please check before sending:\n" + "\n".join(f"- {p}" for p in problems))
    st.markdown("**You approved this wording.**")
    quote = urllib.parse.quote
    columns = st.columns([3, 2])
    for column, channel, label, text, colour, link in (
        (columns[0], "email", "✉️ Open in Email App", f"{approved.subject}\n\n{approved.body}", "#27402F",
         f"mailto:?subject={quote(approved.subject)}&body={quote(approved.body)}"),
        (columns[1], "whatsapp", "💬 Open in WhatsApp", approved.whatsapp, "#1B7A45",
         f"https://wa.me/?text={quote(approved.whatsapp)}"),
    ):
        with column:
            key = hashlib.sha256((channel + text).encode()).hexdigest()[:12]
            st.text_area("To send by " + channel.replace("whatsapp", "WhatsApp"), value=text,
                         height=200, disabled=True, key=f"show_{key}")
            st.markdown(
                f'<a href="{link}" target="_blank" style="background:{colour};color:white;'
                f'padding:6px 16px;border-radius:4px;font-size:13px;text-decoration:none;">{label}</a>',
                unsafe_allow_html=True)
            if st.button("I sent this", key=f"sent_{channel}"):
                _record(case.invoice.id, "reminder_sent", {**approved.model_dump(exclude={"source"}), "channel": channel})
    st.caption("Press “I sent this” after sending, so the next reminder is timed from today.")


# ── Claim file ────────────────────────────────────────────────────────

def _claim(case: RecoveryCase, state: AgentRun) -> None:
    cid = case.invoice.id
    st.markdown("#### 📁 Claim file")
    legal = state.eligibility
    if legal:
        with st.expander("Why, and what a CA or lawyer must confirm"):
            for reason in legal.reasons:
                st.markdown(f"- {reason}")
            caveats = dict.fromkeys(legal.caveats + (state.interest.caveats if state.interest else ()))
            for caveat in caveats:
                st.caption(f"⚠️ {caveat}")
    if state.interest:
        st.dataframe(pd.DataFrame([
            {"From": f"{x.start:%d %b %Y}", "To": f"{x.end:%d %b %Y}", "On": format_inr(x.opening),
             "Yearly rate": f"{x.annual_rate_pct:g}%", "Interest": f"₹{x.interest:,.2f}"}
            for x in state.interest.lines
        ]), hide_index=True, use_container_width=True)
        st.caption(f"Estimate: {format_inr(state.interest.principal)} + interest "
                   f"{format_inr(state.interest.interest)} = {format_inr(state.interest.total)}")

    prepared = any(e.kind == "claim_prepared" for e in case.events)
    offered = any(n.kind == "approve_claim" for n in state.needs)
    if not prepared and not any(e.detail.get("stage") == "final" and e.kind == "reminder_sent"
                                for e in case.events):
        st.checkbox("Prepare the claim without waiting for all the reminders", key=f"claim_early_{cid}")
    if offered and st.button("Approve and prepare the claim file", type="primary", key="claim_go"):
        if _zip(case, state):
            _record(cid, "claim_prepared", {"total": state.interest.total, "interest": state.interest.interest})
    if prepared:
        data = _zip(case, state)
        if data:
            st.download_button("⬇️ Download claim file (ZIP)", data, key="claim_download",
                               file_name=f"claim_{cid}_{case.as_of}.zip", mime="application/zip")
            st.caption("This is a draft for your CA or lawyer. LedgeAI has not filed anything.")


def _zip(case: RecoveryCase, state: AgentRun) -> bytes | None:
    try:
        with get_session() as sess:
            files = document_bytes(sess, case.invoice.id)
        return build_claim_file(case, state.documents, state.eligibility, state.interest, files)
    except ValueError as e:
        st.error(str(e))
        return None


def _history(case: RecoveryCase) -> None:
    names = {"document_added": "Document added", "reminder_approved": "Reminder approved",
             "reminder_sent": "Reminder sent", "reply_received": "Customer replied",
             "claim_prepared": "Claim file prepared", "note": "Note"}
    if case.events:
        with st.expander("🕘 What happened so far"):
            for e in reversed(case.events):
                d = e.detail
                extra = d.get("filename") or d.get("text") or " ".join(
                    str(d[k]) for k in ("stage", "channel") if k in d)
                st.caption(f"{e.at:%d %b %Y %H:%M} · {names[e.kind]}" + (f" · {extra}" if extra else ""))
