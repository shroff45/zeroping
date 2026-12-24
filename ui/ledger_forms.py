# ui/ledger_forms.py
# Forms that keep the ledger up to date: bills, payments and past invoices.

from __future__ import annotations

from datetime import date

import streamlit as st

from core.db import get_session
from core.ledger import (
    BILL_CATEGORIES, add_bill, delete_bill, delete_invoice, import_invoices,
    mark_bill_paid, mark_invoice_paid, open_bills, open_invoices,
)
from core.money import format_inr
from ui.refresh import reanalyse, show_import


def _label(name: str, amount: float, day: date) -> str:
    return f"{name}: {format_inr(amount)}, {day:%d %b %Y}"


def _save(action, *args) -> bool:
    """Run one ledger change. Shows the reason and returns False if refused."""
    try:
        with get_session() as sess:
            action(sess, *args)
        return True
    except ValueError as e:
        st.error(str(e))
        return False


def render_invoice_update(as_of: date) -> None:
    with get_session() as sess:
        invoices = {i.id: i for i in open_invoices(sess)}
    if not invoices:
        return
    with st.expander("💰 Mark an invoice as paid"):
        chosen = st.selectbox(
            "Invoice", list(invoices), key="invoice_update_id",
            format_func=lambda i: _label(invoices[i].client, invoices[i].amount, invoices[i].issue_date),
        )
        inv = invoices[chosen]
        action = st.radio("What happened?", ["It was paid", "It was added by mistake"],
                          key="invoice_update_action", horizontal=True)
        paid = action == "It was paid"
        if paid:
            latest = max(as_of, inv.issue_date)
            paid_on = st.date_input("Payment date", value=latest, min_value=inv.issue_date,
                                    max_value=latest, key=f"invoice_paid_on_{chosen}")
            to_cash = st.checkbox(
                "Add this amount to my cash balance", value=True, key="invoice_to_cash",
                help="Untick this if your cash balance already includes the payment.",
            )
        if st.button("Mark as paid" if paid else "Delete invoice", key="invoice_update_save"):
            done = (_save(mark_invoice_paid, chosen, paid_on, to_cash) if paid
                    else _save(delete_invoice, chosen))
            if done:
                reanalyse(f"{inv.client}, {format_inr(inv.amount)}: "
                          + ("marked as paid." if paid else "deleted."))


def render_past_payment(as_of: date) -> None:
    st.caption(
        "Record invoices a customer has already paid. After 3 of them, LedgeAI can tell "
        "whether a new delay is unusual for that customer. Your cash balance does not change."
    )
    with st.form("past_payment", clear_on_submit=True):
        c1, c2 = st.columns(2)
        client = c1.text_input("Customer")
        amount = c2.number_input("Amount (₹)", min_value=0.0, step=1000.0)
        issued = c1.date_input("Invoice date", value=as_of, max_value=as_of)
        paid = c2.date_input("Payment date", value=as_of, max_value=as_of)
        if not st.form_submit_button("Save past payment"):
            return
    if not client.strip() or amount <= 0:
        st.error("Enter the customer and an amount above zero.")
    elif paid < issued:
        st.error("The payment date is before the invoice date.")
    else:
        with get_session() as sess:
            done = import_invoices(sess, [{
                "client": client, "amount": amount, "issue_date": issued,
                "terms_days": 30, "paid_date": paid,
            }])
        show_import(f"Past payment from {client.strip()}", done)


def render_bills(as_of: date) -> None:
    with st.expander("➕ Add a bill"):
        st.caption("Leave out costs already in your regular monthly costs, or they count twice.")
        with st.form("add_bill", clear_on_submit=True):
            c1, c2 = st.columns(2)
            payee = c1.text_input("Who is it from?")
            amount = c2.number_input("Amount (₹)", min_value=0.0, step=1000.0)
            due = c1.date_input("Due date", value=as_of)
            category = c2.selectbox("Type", BILL_CATEGORIES, format_func=str.title,
                                    index=BILL_CATEGORIES.index("vendor"))
            flexible = st.checkbox("The due date could be extended if I ask")
            submitted = st.form_submit_button("Add bill")
        if submitted and _save(add_bill, payee, amount, due, category, flexible):
            reanalyse(f"Bill from {payee.strip()} added.")

    with get_session() as sess:
        bills = {b.id: b for b in open_bills(sess)}
    if not bills:
        return
    with st.expander("✅ Mark a bill as paid"):
        chosen = st.selectbox(
            "Bill", list(bills), key="bill_update_id",
            format_func=lambda i: _label(bills[i].payee, bills[i].amount, bills[i].due_date),
        )
        bill = bills[chosen]
        action = st.radio("What happened?", ["I paid it", "It was added by mistake"],
                          key="bill_update_action", horizontal=True)
        paid = action == "I paid it"
        if paid:
            from_cash = st.checkbox(
                "Take this amount off my cash balance", value=True, key="bill_from_cash",
                help="Untick this if your cash balance already reflects the payment.",
            )
        if st.button("Mark as paid" if paid else "Delete bill", key="bill_update_save"):
            done = (_save(mark_bill_paid, chosen, from_cash, as_of) if paid
                    else _save(delete_bill, chosen))
            if done:
                reanalyse(f"{bill.payee}, {format_inr(bill.amount)}: "
                          + ("marked as paid." if paid else "deleted."))
