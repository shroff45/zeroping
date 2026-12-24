# ui/dashboard.py
# B15.2 — Dashboard tab renderer
# Owner: Rishil
# Deps: B05, ui/styles.py, core/money.py
#
# RULES:
#   - Render only. No computation. No DB access. No LLM calls.
#   - All numbers come from AnalysisResult passed in.
#   - Typewriter effect on headline only (not findings — too slow).
#   - Fallback badge shown when narrative came from fallback.
#   - "One collection changes everything" box is pre-computed
#     from engine outputs — not LLM-generated.

from __future__ import annotations

import time

import streamlit as st

from core.config import CRITICAL_RUNWAY_DAYS, WEIGHT_DSO, WEIGHT_QR, WEIGHT_RQ, WEIGHT_RUNWAY
from core.schemas import AnalysisResult
from core.money import format_inr
from core.words import GST, RISK, SCORES, days
from ui.styles import risk_badge_html


def render(result: AnalysisResult, narrative: dict | None) -> None:
    """
    Render the dashboard tab.
    narrative: dict with keys headline/finding_1-3/action
               or None if analysis not yet run.
    """

    liq  = result.liquidity
    proj = result.projection

    # ── Hero risk badge ───────────────────────────────────────
    st.markdown(
        risk_badge_html(liq.risk_level, liq.risk_score),
        unsafe_allow_html=True,
    )
    if liq.short_runway:
        st.caption(
            f"Critical because there are fewer than {CRITICAL_RUNWAY_DAYS} days of cash "
            "above the safety buffer, whatever the score."
        )

    # ── Stat cards ────────────────────────────────────────────
    approx_cash = result.snapshot.cash_balance

    c1, c2, c3, c4 = st.columns(4)

    with c1:
        st.metric(
            label="Cash now",
            value=format_inr(approx_cash),
        )
    with c2:
        st.metric(
            label="Your cash lasts",
            value=days(liq.runway_days),
            help="Days before your cash falls to the safety buffer.",
        )
    with c3:
        st.metric(
            label="Lowest point, next 90 days",
            value=format_inr(proj.min_balance),
            delta=f"in {days(proj.min_balance_day)}",
            delta_color="off",
            delta_arrow="off",
        )
    with c4:
        overdue_ar = sum(
            a.invoice_amount
            for a in result.anomalies.anomalies
            if a.days_overdue > 0
        )
        st.metric(
            label="Late payments owed to you",
            value=format_inr(overdue_ar),
        )

    st.divider()

    # ── "One collection changes everything" box ───────────────
    apex = next(
        (a for a in result.anomalies.anomalies
         if a.severity == "ANOMALY"),
        None,
    )

    if apex:
        with st.container(border=True):
            _render_intervention_box(result, apex)

    # ── GST Calendar ──────────────────────────────────────────
    _render_gst_panel(result)

    # ── Bankability ───────────────────────────────────────────
    _render_bankability_panel(result)

    st.divider()

    # ── Narrative card ────────────────────────────────────────
    if narrative:
        with st.container(border=True):
            _render_narrative(result, narrative)
    else:
        st.info("Click **Analyse** to generate insights.")

    # ── Score breakdown ───────────────────────────────────────
    with st.expander("How the risk score is worked out", expanded=False):
        st.caption(
            "Out of 100, and higher is safer. Below 25 is critical, and so is having "
            f"fewer than {CRITICAL_RUNWAY_DAYS} days of cash."
        )
        weights = {"runway": WEIGHT_RUNWAY, "quick_r": WEIGHT_QR, "dso": WEIGHT_DSO, "rec_qual": WEIGHT_RQ}
        for component, score in liq.components.items():
            st.markdown(f"{SCORES[component]}: **{score:.0f}** of {weights[component] * 100:.0f}")

    # ── Grounding audit panel ─────────────────────────────────
    if narrative:
        with st.expander("🔍 How the AI's numbers were checked", expanded=False):
            _render_grounding_audit(result, narrative)


# ── Private helpers ───────────────────────────────────────────────

def _render_intervention_box(result: AnalysisResult, apex) -> None:
    """
    The "one collection changes everything" moment.
    All numbers are engine-computed. Zero LLM involvement.
    """
    from engine.what_if import what_if_scenario

    # Re-run the real engines, so this box always agrees with the What-If tab
    wif = what_if_scenario(result.snapshot, apex.client)

    st.markdown(f"#### 💡 One payment changes everything")
    st.markdown(
        f"If **{apex.client}** pays their "
        f"**{format_inr(wif.delta_cash)}** outstanding:"
    )

    ic1, ic2, ic3 = st.columns(3)
    with ic1:
        st.metric(
            "Risk",
            RISK[wif.new_risk_level],
            delta=f"was {RISK[result.liquidity.risk_level]}",
            delta_color="off",
            delta_arrow="off",
        )
    with ic2:
        st.metric(
            "Your cash lasts",
            days(wif.new_runway_days),
            delta=f"+{wif.new_runway_days - result.liquidity.runway_days:.0f} days",
        )
    with ic3:
        # Which payments get unblocked
        scheduled = [
            d for d in result.payments.decisions
            if d.action == "SCHEDULED" and d.payee in wif.payments_unlocked
        ]
        if scheduled:
            st.metric(
                "You could then pay",
                f"{len(scheduled)} bill{'s' if len(scheduled) > 1 else ''}",
                delta=", ".join(d.payee for d in scheduled[:2]),
                delta_color="off",
                delta_arrow="off",
            )



def _render_narrative(result: AnalysisResult, narrative: dict) -> None:
    """Render LLM/fallback narrative with typewriter on headline."""
    is_fallback = result.liquidity.is_fallback

    if is_fallback:
        st.markdown(
            '<div class="fallback-badge">standard wording, '
            'the AI is off</div>',
            unsafe_allow_html=True,
        )

    # Typewriter on a new headline only. It holds up every other tab while it runs.
    headline = narrative.get("headline", "")
    narr = st.session_state.narratives
    if narr.get("typed_headline") == headline:
        st.markdown(f"#### {headline}")
    else:
        narr["typed_headline"] = headline
        _typewriter(headline, speed=0.018)

    # Findings as bullet points
    st.markdown("")
    for key in ("finding_1", "finding_2", "finding_3"):
        text = narrative.get(key, "")
        if text:
            st.markdown(f"- {text}")

    # Action as info box
    action = narrative.get("action", "")
    if action:
        st.info(f"**Action:** {action}")



def _render_grounding_audit(result: AnalysisResult, narrative: dict) -> None:
    """
    Show every number the LLM used and whether it passed the firewall.
    This is the live proof that no numbers are hallucinated.
    """
    from llm.grounding import build_allowlist, grounding_summary

    allowed = build_allowlist(result)
    full_text = " ".join(str(v) for v in narrative.values())
    summary = grounding_summary(full_text, allowed)

    total = len(summary["passed"]) + len(summary["rejected"])

    if summary["is_clean"]:
        st.markdown(
            f'<div class="grounding-pass">'
            f'✅ {total} numbers checked, and all match your records'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f'<div class="grounding-fail">'
            f'❌ {len(summary["rejected"])} number(s) do not match your records'
            f'</div>',
            unsafe_allow_html=True,
        )

    st.caption("Every number in the summary is compared with the app's own calculations.")

    if summary["passed"]:
        st.markdown(
            "**Matched:** "
            + ", ".join(str(n) for n in sorted(set(summary["passed"]))[:8])
        )
    if summary["rejected"]:
        st.error(
            "**Not matched:** "
            + ", ".join(str(n) for n in summary["rejected"])
        )


def _render_gst_panel(result: AnalysisResult) -> None:
    """
    GST Calendar panel. Auto-expands if any URGENT event exists.
    All data from result.gst_calendar — no computation.
    """
    gst = result.gst_calendar
    has_urgent = any(
        e.urgency in ("URGENT", "OVERDUE")
        for e in gst.events
    )

    with st.expander("🗓️ GST dates", expanded=has_urgent):
        if not gst.events:
            st.caption("No GST dates in the next 90 days.")
            return

        for event in gst.events:
            urgency = event.urgency
            css = urgency.lower()
            badge = (
                f'<span class="gst-badge gst-badge-{urgency}">'
                f'{GST[urgency]}</span>'
            )
            days_text = (
                f"{days(abs(event.days_until_due))} overdue"
                if event.days_until_due < 0
                else f"in {days(event.days_until_due)}"
            )
            amount_text = (
                f" &nbsp;·&nbsp; {format_inr(event.amount)}"
                if event.amount
                else ""
            )
            st.markdown(
                f'<div class="gst-event gst-{css}">'
                f'<span><strong>{event.description}</strong>'
                f' &nbsp; {event.due_date.strftime("%d %b %Y")}'
                f' &nbsp; ({days_text}){amount_text}</span>'
                f'{badge}</div>',
                unsafe_allow_html=True,
            )

        st.caption(
            "Usual dates for businesses that file every month. Quarterly (QRMP) filers "
            "usually have the 22nd or 24th after each quarter. Dates can be extended, "
            "so check the GST portal. "
            "An amount is shown only if you have added that bill."
        )


def _render_bankability_panel(result: AnalysisResult) -> None:
    """
    Bankability score panel: grade, score, schemes, blockers.
    All data from result.bankability — no computation.
    """
    bank = result.bankability

    with st.expander("🏦 Could I get a loan? (Mudra / CGTMSE)", expanded=False):
        if bank.is_fallback:
            st.caption("This could not be worked out.")
            return

        b1, b2 = st.columns([1, 3])

        with b1:
            st.markdown(
                f'<div class="bankability-grade bankability-{bank.grade}">'
                f'{bank.grade}</div>',
                unsafe_allow_html=True,
            )
            st.caption("Grade")

        with b2:
            bc1, bc2, bc3 = st.columns(3)
            with bc1:
                st.metric("Score", f"{bank.score} / 100")
            with bc2:
                st.metric("Mudra loan type", bank.mudra_tier)
            with bc3:
                st.metric("Cash tied up for", days(bank.ccc_days))

            if bank.eligible_schemes:
                schemes_html = " ".join(
                    f'<span class="bankability-scheme">{s}</span>'
                    for s in bank.eligible_schemes
                )
                st.markdown(
                    f"**May fit:** {schemes_html}",
                    unsafe_allow_html=True,
                )
            else:
                st.warning("None of these loan types fits right now.")

            st.caption(
                f"Customers pay you in about {days(bank.dso_days)}. "
                f"You pay suppliers in about {days(bank.dpo_days)}."
            )

        if bank.blockers:
            st.markdown("**What would help:**")
            for blocker in bank.blockers:
                st.markdown(
                    f'<div class="bankability-blocker">⚠️ {blocker}</div>',
                    unsafe_allow_html=True,
                )

        st.caption(
            "A rough guide using LedgeAI's own limits, not a lender's decision. Ask your bank."
        )


def _typewriter(text: str, speed: float = 0.018) -> None:
    """
    Render text with typewriter effect.
    Uses st.empty() placeholder — updates in place.
    """
    placeholder = st.empty()
    displayed = ""
    for char in text:
        displayed += char
        placeholder.markdown(f"**{displayed}▌**")
        time.sleep(speed)
    placeholder.markdown(f"**{displayed}**")
