# app.py
# B14 — Main Streamlit entry point
# Owner: Rishil
# Deps: All phases
#
# SESSION STATE: exactly 3 keys (PRD)
#   result     — AnalysisResult | None
#   narratives — dict[str, dict]  (dashboard, email_*, ask_gemma_log)
#   running    — bool
#   Plus "page" (ui/shell.py) and "demo" (ui/demo.py), which hold no results.
#
# LLM:
#   Cache-first. Fallback always available.
#   Regenerate bypasses cache.
#   Ask Gemma is agentically grounded.
#
# RULES:
#   - No st.experimental_* anything
#   - No threading
#   - Every user action is idempotent under rapid clicking
#   - snapshot embedded in result — no 4th session state key

from __future__ import annotations

import json

import streamlit as st

from core.db import get_session, reset_to_golden
from core.repository import is_demo, load_snapshot
from core.pipeline import run_pipeline
from llm.backend import OllamaBackend
from llm.cache import cache_key, get as cache_get, put as cache_put, clear as cache_clear
from llm.grounding import build_allowlist, is_grounded
from llm.message_check import summary_problems
from llm.prompts import dashboard_messages, SCHEMA_DASHBOARD
from llm.fallbacks import dashboard_fallback
from ui.styles import inject_styles
from ui import demo, shell
from ui.models import chosen_model, render_model_choice
from ui.business import render_business_form, render_details_form, render_status

# ── Page config (must be first Streamlit call) ────────────────────────
st.set_page_config(
    page_title="LedgeAI",
    page_icon="💎",
    layout="wide",
    initial_sidebar_state="collapsed",
)
inject_styles()

# ── Session state: exactly 3 keys ─────────────────────────────────────
if "result"     not in st.session_state:
    st.session_state.result     = None
if "narratives" not in st.session_state:
    st.session_state.narratives = {}
if "running"    not in st.session_state:
    st.session_state.running    = False


# ── LLM backend, with the model chosen under Settings ─────────────────
llm     = OllamaBackend(chosen_model())
healthy = llm.health()


# ── LLM generation helper ─────────────────────────────────────────────
def _generate_narrative(
    result,
    prompt_kind: str,
    messages: list[dict],
    fallback_fn,
    bypass: bool = False,
    **fallback_kwargs,
) -> dict:
    """
    Cache-first narrative generation.
    1. Check cache (skip if bypass=True)
    2. Call Ollama if cache miss and healthy
    3. Validate grounding (bifurcated tolerance)
    4. Store in cache if valid
    5. Always return a dict — fallback if anything fails

    fallback_fn signature:
      dashboard: fallback_fn(result) → dict
      email:     fallback_fn(result, client_name) → dict
    """
    key    = cache_key(result.snapshot_hash, prompt_kind, llm.model)
    cached = cache_get(key, bypass_cache=bypass)

    if cached:
        try:
            saved = json.loads(cached)
            if not summary_problems(saved, result):
                return saved
        except Exception:
            pass

    if healthy and messages:
        raw = llm.generate(messages, schema=SCHEMA_DASHBOARD)
        if raw:
            allowed = build_allowlist(result)
            ok, _   = is_grounded(raw, allowed)
            if ok:
                try:
                    parsed = json.loads(raw)
                    if not summary_problems(parsed, result):
                        cache_put(key, raw)
                        return parsed
                except Exception:
                    pass

    # Fallback — always works, pre-verified
    if fallback_kwargs:
        return fallback_fn(result, **fallback_kwargs)
    return fallback_fn(result)


# ── Controls: on the start page, then under Settings ──────────────────
def _controls(has_result: bool) -> tuple[bool, bool, bool]:
    """Analyse, demo and reset buttons. Returns (analyse, regenerate, reset) clicks."""
    if healthy:
        st.caption(f"🟢 On-device AI ready (`{llm.model}`).")
    else:
        st.caption("⚪ AI is off. The app still works, with standard wording.")
    demo_ledger = render_status()

    c1, c2, c3 = st.columns(3)
    analyse = c1.button(
        "Analyse again" if has_result else "Analyse",
        icon=":material/search:",
        type="primary",
        disabled=st.session_state.running,
        width="stretch",
        key="btn_analyse",
    )
    if c2.button("3-minute demo", icon=":material/play_circle:", width="stretch", key="btn_demo",
                 help="One late invoice from start to finish. It never touches your data."):
        demo.start()
        st.rerun()
    regenerate = has_result and healthy and c3.button(
        "Write summary with AI", icon=":material/auto_awesome:", width="stretch", key="btn_regen")

    with st.expander("🔄 Reload the sample business"):
        # It overwrites the ledger, so real data needs a confirmation
        reset_ok = demo_ledger or st.checkbox(
            "Delete my data and reload the sample business", key="reset_confirm"
        )
        reset = st.button("Reset demo data", disabled=not reset_ok, key="btn_reset")
    return analyse, regenerate, reset


def _ask_gemma(result) -> None:
    st.markdown("### 🤖 Ask Gemma")
    user_query = st.text_input(
        "Ask about your finances",
        key="ask_gemma_input",
        placeholder="How long will my cash last?",
        label_visibility="collapsed",
    )
    if st.button("Ask", key="btn_ask_gemma") and user_query.strip():
        from llm.agentic_backend import AgenticBackend
        with st.spinner("Looking at your numbers..."):
            answer, tool_log = AgenticBackend(llm=llm, result=result).ask(user_query.strip())
        # Store in narratives (not a 4th key — narratives is key 2)
        st.session_state.narratives.update(
            ask_gemma_answer=answer, ask_gemma_query=user_query.strip(), ask_gemma_tool_log=tool_log)

    # Display answer and tool call log (G31)
    narr = st.session_state.narratives
    if narr.get("ask_gemma_answer"):
        st.markdown(f"**Q:** {narr['ask_gemma_query']}")
        st.markdown(narr["ask_gemma_answer"])
        tool_log = narr.get("ask_gemma_tool_log", [])
        if tool_log:
            with st.expander("🔧 Tool calls", expanded=False):
                for tc in tool_log:
                    st.caption(f"Called: `{tc['tool']}`")
                    st.json(tc.get("result", {}), expanded=False)


# ── Main content ──────────────────────────────────────────────────────
analyse_clicked = regen_clicked = reset_clicked = False
busy = st.empty()           # progress shows at the top, whatever page is open

if demo.is_on():
    demo.render(llm, healthy)

elif st.session_state.result is None:
    # Start page
    from ui.dashboard import COVER
    cover, body = st.columns([10, 23], gap="large", vertical_alignment="center")
    cover.html(COVER)
    with body:
        st.markdown("## Get paid on time, and know when cash will run short.")
        st.markdown("Your books never leave this device. Click **Analyse** to begin.")
        analyse_clicked, regen_clicked, reset_clicked = _controls(has_result=False)
        st.divider()
        col1, col2, col3 = st.columns(3)
        with col1:
            st.markdown("#### Spot")
            st.caption("See which customers are paying later than they usually do.")
        with col2:
            st.markdown("#### Plan")
            st.caption("See how long your cash will last over the next 90 days.")
        with col3:
            st.markdown("#### Recover")
            st.caption("Get reminders and a claim file ready. You approve everything.")
        render_business_form()

else:
    result = st.session_state.result
    narr   = st.session_state.narratives

    # Import page modules (avoids circular import at module level)
    from ui import dashboard, invoices, projections, payments, recovery, upload

    shell.render_menus()

    # The box is always there, so a message coming or going does not reset open tabs below
    with st.container(key="notice"):
        if notice := narr.pop("notice", None):
            st.success(notice)

    with shell.page("dashboard"):
        dashboard.render(result, recovery.last_steps())
    with shell.page("invoices"):
        invoices.render(result)
    with shell.page("recovery"):
        recovery.render(result, llm, healthy)
    with shell.page("forecast"):
        projections.render(result, result.snapshot)
    with shell.page("bills"):
        payments.render(result)
    with shell.page(shell.MORE):
        st.markdown("### ⚙️ Settings")
        analyse_clicked, regen_clicked, reset_clicked = _controls(has_result=True)
        render_model_choice(llm)
        dashboard.render_more(result, narr.get("dashboard"))
        _ask_gemma(result)
    with shell.page("data"):
        st.markdown("### 📂 Your data")
        st.markdown("Add your bank statement or a list of invoices.")
        with get_session() as sess:
            sample = is_demo(sess)
        if sample:
            st.info(
                f"You are viewing the sample business. Anything you import is judged against "
                f"{result.snapshot.as_of:%d %b %Y}. For real data, open **Use my own data** "
                f"below first."
            )
        render_business_form()
        render_details_form()
        st.divider()

        data_col1, data_col2 = st.columns(2)
        with data_col1:
            upload.render_upload_panel()
        with data_col2:
            st.markdown("### 📄 List of invoices (CSV)")
            csv_up = st.file_uploader(
                "Upload invoices CSV",
                type=["csv"],
                key="csv_receivables_upload",
                label_visibility="collapsed",
                help="Columns: client, amount, date, and optionally terms_days and paid_date",
            )
            if csv_up is not None:
                from data.csv_import import parse_csv
                from core.ledger import import_invoices
                from ui.refresh import show_import
                rows, csv_errors = parse_csv(csv_up)
                for e in csv_errors:
                    st.warning(e)
                if rows:
                    st.success(f"Found {len(rows)} invoices.")
                    import pandas as pd
                    from core.money import format_inr
                    preview = pd.DataFrame([
                        {
                            "Customer":   r["client"],
                            "Amount":     format_inr(r["amount"]),
                            "Date":       str(r["issue_date"]),
                            "Days to pay": r["terms_days"],
                            "Paid on":    str(r["paid_date"] or ""),
                        }
                        for r in rows
                    ])
                    st.dataframe(preview, width="stretch", hide_index=True)
                    if st.button("✅ Add these invoices", key="btn_csv_import", type="primary"):
                        with get_session() as sess:
                            done = import_invoices(sess, rows)
                        show_import("Invoices", done)


# ── Button handlers ───────────────────────────────────────────────────

if reset_clicked:
    cache_clear()
    reset_to_golden()
    st.session_state.result     = None
    st.session_state.narratives = {}
    st.session_state.running    = False
    shell.go("dashboard")
    st.rerun()

if analyse_clicked and not st.session_state.running:
    st.session_state.running = True

    with busy, st.spinner("Analysing your ledger..."):
        with get_session() as sess:
            snap = load_snapshot(sess)
        result = run_pipeline(snap)
        st.session_state.result = result

        # No AI call here: it can take 20 seconds, and the dashboard does not need it.
        # A summary the AI wrote earlier for the same figures is reused.
        st.session_state.narratives = {"dashboard": _generate_narrative(
            result, prompt_kind="dashboard", messages=[], fallback_fn=dashboard_fallback)}

    st.session_state.running = False
    shell.go("dashboard")
    st.rerun()

if regen_clicked and st.session_state.result:
    result = st.session_state.result
    with busy, st.spinner("The AI is writing your summary on this computer..."):
        st.session_state.narratives["dashboard"] = _generate_narrative(
            result,
            prompt_kind="dashboard",
            messages=dashboard_messages(result),
            fallback_fn=dashboard_fallback,
            bypass=True,
        )
    if st.session_state.narratives["dashboard"] == dashboard_fallback(result):
        st.session_state.narratives["notice"] = (
            "The AI was too slow or its answer failed the number check, so this is the standard summary.")
    st.rerun()
