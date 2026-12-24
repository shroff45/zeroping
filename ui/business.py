# ui/business.py
# Switch from the sample business to a real ledger, and keep regular
# monthly costs up to date.

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from core.case_store import load_enterprise, save_enterprise
from core.db import get_session
from core.recovery import Enterprise
from core.repository import is_demo, load_snapshot, start_own_ledger, update_buffer, update_costs

from ui.refresh import reanalyse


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


SIZES      = {None: "Not sure yet", "micro": "Micro", "small": "Small", "medium": "Medium"}
ACTIVITIES = {None: "Not sure yet", "manufacturing": "Manufacturing", "services": "Services",
              "trading": "Trading (buying and selling goods)"}


def render_details_form() -> None:
    """Registration details for the MSMED Act check, and the safety buffer."""
    with get_session() as sess:
        now = load_enterprise(sess)
        snap = load_snapshot(sess)

    with st.expander("🪪 Business details"):
        st.caption("Used to check whether a late invoice may qualify under the MSMED Act. "
                   "Copy them from your Udyam certificate.")
        with st.form("business_details"):
            c1, c2 = st.columns(2)
            number = c1.text_input("Udyam number", value=now.udyam_number or "")
            when = c2.date_input("Udyam registration date", value=now.udyam_date,
                                 min_value=date(2006, 1, 1), max_value=snap.as_of)
            size = c1.selectbox("Size", list(SIZES), index=list(SIZES).index(now.size),
                                format_func=SIZES.get)
            activity = c2.selectbox("Main activity", list(ACTIVITIES),
                                    index=list(ACTIVITIES).index(now.activity),
                                    format_func=ACTIVITIES.get)
            buffer = st.number_input(
                "Safety buffer (₹)", min_value=0.0, step=1000.0, value=float(snap.min_buffer),
                help="LedgeAI never plans to take your cash below this.",
            )
            if not st.form_submit_button("Save details"):
                return
        with get_session() as sess:
            save_enterprise(sess, Enterprise(
                name=now.name, udyam_number=number.strip() or None, udyam_date=when,
                size=size, activity=activity,
            ))
            update_buffer(sess, buffer)
        reanalyse("Business details saved.")
