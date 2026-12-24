# ui/payments.py
# B15.5 — Payments tab renderer
# Owner: Rishil
# Deps: B05, ui/styles.py, core/money.py
#
# RULES:
#   - Render only. No computation. No LLM. Ledger changes are in ui/ledger_forms.py.
#   - Three sections: PAY_NOW / SCHEDULED / DEFER in that order.
#   - Each section shows count + total amount.
#   - SCHEDULED rows always show the blocker reason.
#   - cash_after shown only for PAY_NOW rows.
#   - Spendable now shown at top with buffer explanation.

from __future__ import annotations

import streamlit as st

from core.schemas import AnalysisResult, PaymentDecision
from core.money import format_inr
from ui.ledger_forms import render_bills


def render(result: AnalysisResult) -> None:
    """Render the payments tab."""

    st.markdown("### Bills to pay")
    render_bills(result.snapshot.as_of)

    plan = result.payments

    # ── Spendable header ──────────────────────────────────────
    st.metric(
        label="Safe to spend now",
        value=format_inr(plan.spendable_now),
        help=(
            f"Your cash minus the {format_inr(result.snapshot.min_buffer)} safety buffer."
        ),
    )

    # ── Summary row ───────────────────────────────────────────
    pay_now   = [d for d in plan.decisions if d.action == "PAY_NOW"]
    scheduled = [d for d in plan.decisions if d.action == "SCHEDULED"]
    deferred  = [d for d in plan.decisions if d.action == "DEFER"]

    c1, c2, c3 = st.columns(3)
    with c1:
        total = sum(d.amount for d in pay_now)
        st.metric(
            "Pay now",
            format_inr(total),
            f"{len(pay_now)} bill{'s' if len(pay_now) != 1 else ''}",
            delta_color="off",
            delta_arrow="off",
        )
    with c2:
        total = sum(d.amount for d in scheduled)
        st.metric(
            "Waiting for money",
            format_inr(total),
            f"{len(scheduled)} bill{'s' if len(scheduled) != 1 else ''}",
            delta_color="off",
            delta_arrow="off",
        )
    with c3:
        total = sum(d.amount for d in deferred)
        st.metric(
            "Ask for more time",
            format_inr(total),
            f"{len(deferred)} bill{'s' if len(deferred) != 1 else ''}",
            delta_color="off",
            delta_arrow="off",
        )

    st.divider()

    # ── PAY NOW section ───────────────────────────────────────
    if pay_now:
        st.markdown("#### ✅ Pay Now")
        st.caption("You can afford these and they are due soon.")
        for d in pay_now:
            _render_payment_row(d)

    # ── SCHEDULED section ─────────────────────────────────────
    if scheduled:
        st.markdown("#### 📅 Waiting for money")
        st.caption(
            "These must be paid, but there is not enough cash until a customer pays you."
        )
        for d in scheduled:
            _render_payment_row(d)

    # ── DEFER section ─────────────────────────────────────────
    if deferred:
        st.markdown("#### ⏸️ Ask for more time")
        st.caption("These can wait. Ask the supplier for extra time so your cash lasts longer.")
        for d in deferred:
            _render_payment_row(d)

    # ── Plan explanation ──────────────────────────────────────
    st.divider()
    with st.expander("How this plan was built", expanded=False):
        st.markdown(
            "1. Bills that cannot wait come first, earliest due date first.\n"
            "2. If you can afford one without using the safety buffer, it says pay now.\n"
            "3. If you cannot, it waits until a customer pays you.\n"
            "4. Bills that can wait are put off while your risk is high or critical.\n\n"
            f"**Safety buffer:** {format_inr(result.snapshot.min_buffer)} is always kept. "
            "You can change it under Business details on the Data page."
        )

    # ── Cash waterfall ────────────────────────────────────────
    with st.expander("Your cash after each payment", expanded=False):
        _render_waterfall(result)


# ── Private helpers ───────────────────────────────────────────────

def _render_payment_row(d: PaymentDecision) -> None:
    """Render one payment row with action-coloured styling."""

    with st.container(border=True):
        name, amount = st.columns([3, 1])
        name.markdown(f"**{d.payee}**")
        name.caption(f"Due {d.due_date:%d %b %Y}. {d.reason[0].upper()}{d.reason[1:]}.")
        amount.markdown(f"**{format_inr(d.amount)}**")
        if d.cash_after is not None:
            amount.caption(f"Leaves {format_inr(d.cash_after)}")


def _render_waterfall(result: AnalysisResult) -> None:
    """
    Show cash balance after each PAY_NOW transaction.
    Deterministic — uses cash_after from optimizer output.
    """

    pay_now = [
        d for d in result.payments.decisions
        if d.action == "PAY_NOW"
    ]

    if not pay_now:
        st.caption("There is nothing to pay now.")
        return

    approx_start = result.payments.spendable_now + result.snapshot.min_buffer

    rows = [f"**Start:** {format_inr(approx_start)}"]
    for d in pay_now:
        rows.append(
            f"→ Pay **{d.payee}** {format_inr(d.amount)} "
            f"= **{format_inr(d.cash_after)}** remaining"
        )
    rows.append(
        f"\n**Safety buffer kept:** {format_inr(result.snapshot.min_buffer)}"
    )

    st.markdown("  \n".join(rows))
