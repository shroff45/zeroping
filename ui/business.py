# ui/business.py
# Switch from the sample business to a real ledger, and keep regular
# monthly costs up to date.

from __future__ import annotations

import pandas as pd
import streamlit as st

from core.db import get_session
from core.repository import is_demo, load_snapshot, start_own_ledger, update_costs


def render_status() -> bool:
    """Say whose ledger is loaded. Returns True for the sample business."""
    with get_session() as sess:
        demo = is_demo(sess)
        snap = load_snapshot(sess)
    if demo:
        st.caption(f"Sample business, dates fixed at {snap.as_of:%d %b %Y}.")
    else:
        st.caption(f"{snap.company_name}, as of today ({snap.as_of:%d %b %Y}).")
    return demo


def render_business_form() -> None:
    """Start a real ledger, or edit its costs. Needs the width of the main area."""
    with get_session() as sess:
        demo = is_demo(sess)
        snap = load_snapshot(sess)

    with st.expander("🏢 Use my own data" if demo else "🏢 Monthly costs"):
        name, cash = snap.company_name, snap.cash_balance
        if demo:
            st.caption("This removes the sample data from this ledger.")
            name = st.text_input("Business name", key="own_name")
            cash = st.number_input("Cash in bank today (₹)", step=1000.0, key="own_cash")

        st.caption("Regular monthly costs, such as rent and salaries:")
        table = pd.DataFrame(
            [("Rent", None, 1), ("Salaries", None, 30)] if demo else
            [(c.name, c.amount, c.day_of_month) for c in snap.recurring_outflows],
            columns=["Cost", "Amount (₹)", "Day of month"],
        ).astype({"Amount (₹)": "float64"})
        edited = st.data_editor(
            table, num_rows="dynamic", hide_index=True,
            use_container_width=True, key=f"costs_{'demo' if demo else 'own'}",
        )

        if st.button("Start my ledger" if demo else "Save costs", key="btn_business"):
            rows = edited.dropna(how="all")
            if rows.isna().any(axis=None):
                st.error("Fill in the name, amount and day for every cost, or delete the row.")
                return
            costs = [(str(n), float(a), int(d)) for n, a, d in rows.itertuples(index=False)]
            try:
                with get_session() as sess:
                    if demo:
                        start_own_ledger(sess, name, cash, costs)
                    else:
                        update_costs(sess, costs)
            except ValueError as e:
                # pydantic errors are ValueErrors too, but are not written for owners
                st.error(str(e) if type(e) is ValueError
                         else "Amounts must be above zero and days between 1 and 31.")
                return
            st.session_state.result     = None
            st.session_state.narratives = {}
            st.rerun()
