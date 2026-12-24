# ui/invoices.py
# B15.3 — Invoices tab renderer
# Owner: Rishil
# Deps: B05, ui/styles.py, core/money.py, llm/*
#
# Add invoices and see which ones are late. Reminders are in ui/recovery.py.

from __future__ import annotations

import hashlib
from datetime import date

import streamlit as st

from core.db import get_session
from core.schemas import AnalysisResult
from core.words import days, invoice_status
from core.money import format_inr
from data.documents import match_client, read_invoice
from data.csv_import import parse_csv
from core.ledger import client_names, import_invoices
from ui.ledger_forms import render_invoice_update, render_past_payment
from ui.refresh import show_import


def render(result: AnalysisResult) -> None:
    """Render the invoices tab."""
    st.markdown("### Invoices")
    # ── Invoice upload section ────────────────────────────────────────
    _render_invoice_upload(result.snapshot.as_of)
    render_invoice_update(result.snapshot.as_of)

    st.divider()

    # ── Open invoice status ───────────────────────────────────────────
    anomalies = result.anomalies.anomalies

    if not anomalies:
        st.info("No open invoices to display. Upload an invoice above to get started.")
        return

    st.markdown("### Who owes you money")
    st.caption("Each customer is compared with how they paid you before.")

    for anom in anomalies:
        _render_invoice_row(anom)


# ── Invoice upload helpers ────────────────────────────────────────────

@st.cache_data(show_spinner="Reading the invoice...", max_entries=20)
def _read_once(name: str, data: bytes):
    return read_invoice(name, data)


def _customer(parsed) -> tuple[str, list[str]]:
    """The customer's name as the ledger spells it, so one customer does not become two."""
    read = parsed.fields.get("client", "")
    with get_session() as sess:
        known = client_names(sess)
    same = match_client(read, known) if read else match_client(parsed.text, known)
    if same and same != read:
        return same, [f"Matched to your customer {same}" + (f" (the bill says {read})." if read else ".")]
    return read, []


def _render_invoice_upload(as_of: date) -> None:
    """Upload section: PDF (single invoice) or CSV (bulk)."""
    with st.expander("➕ Add an invoice", expanded=False):
        up_tab_pdf, up_tab_csv, up_tab_past = st.tabs(
            ["📄 Invoice file", "📊 Many at once (CSV)", "🕘 Past payment"]
        )
        with up_tab_past:
            render_past_payment(as_of)

        # ── PDF invoice ───────────────────────────────────────────
        with up_tab_pdf:
            st.caption("Upload an invoice as a PDF, scan or photo. Check what was read before you add it.")
            pdf_file = st.file_uploader(
                "Invoice file",
                type=["pdf", "jpg", "jpeg", "png", "webp"],
                key="inv_pdf_upload",
                label_visibility="collapsed",
            )
            if pdf_file:
                parsed = _read_once(pdf_file.name, pdf_file.getvalue())
                fields = parsed.fields
                client, notes = _customer(parsed)
                # New file, new widgets: otherwise the boxes keep the last invoice's values
                file_id = hashlib.sha256(pdf_file.getvalue()).hexdigest()[:8]
                for warning in (*parsed.warnings, *notes):
                    st.warning(warning)

                if parsed.text:
                    # Editable preview — user can correct before saving
                    st.markdown("**Check these before you add them:**")
                    c1, c2 = st.columns(2)
                    with c1:
                        client_val = st.text_input(
                            "Customer",
                            value=client,
                            key=f"inv_pdf_client_{file_id}",
                        )
                        amount_val = st.number_input(
                            "Amount (₹)",
                            value=float(fields.get("amount") or 0),
                            min_value=0.0,
                            step=1000.0,
                            key=f"inv_pdf_amount_{file_id}",
                        )
                    with c2:
                        date_val = st.date_input(
                            "Invoice date",
                            value=date.fromisoformat(fields["issue_date"]) if "issue_date" in fields else None,
                            max_value=as_of,
                            key=f"inv_pdf_date_{file_id}",
                        )
                        terms_val = st.number_input(
                            "Days to pay",
                            value=int(fields.get("terms_days") or 30),
                            min_value=1,
                            max_value=365,
                            step=1,
                            key=f"inv_pdf_terms_{file_id}",
                        )

                    if st.button("✅ Add this invoice", key="inv_pdf_confirm", type="primary"):
                        if not client_val.strip():
                            st.error("Enter the customer's name.")
                        elif amount_val <= 0:
                            st.error("Enter the amount.")
                        elif date_val is None:
                            st.error("Enter the invoice date.")
                        else:
                            row = {
                                "client":     client_val.strip(),
                                "amount":     float(amount_val),
                                "issue_date": date_val,
                                "terms_days": int(terms_val),
                            }
                            with get_session() as sess:
                                done = import_invoices(sess, [row])
                            show_import(f"Invoice for {client_val.strip()}", done)

        # ── CSV bulk import ───────────────────────────────────────
        with up_tab_csv:
            st.caption(
                "Columns: `client`, `amount`, `date`, and optionally `terms` and `paid_date`. "
                "Rows with a paid date build the customer's payment history. "
                "Accepts ₹, Rs., commas. Dates: DD/MM/YYYY, DD-MM-YYYY, etc."
            )
            csv_file = st.file_uploader(
                "Invoices CSV",
                type=["csv"],
                key="inv_csv_upload",
                label_visibility="collapsed",
            )
            if csv_file:
                rows, csv_errs = parse_csv(csv_file)
                for e in csv_errs:
                    st.warning(e)
                if rows:
                    import pandas as pd
                    preview = pd.DataFrame([
                        {
                            "Customer":  r["client"],
                            "Amount":    format_inr(r["amount"]),
                            "Date":      str(r["issue_date"]),
                            "Days to pay": r["terms_days"],
                            "Paid on":   str(r["paid_date"] or ""),
                        }
                        for r in rows
                    ])
                    st.dataframe(preview, use_container_width=True, hide_index=True)
                    st.caption(f"{len(rows)} invoices ready to import.")

                    if st.button(
                        f"✅ Import {len(rows)} invoices",
                        key="inv_csv_confirm",
                        type="primary",
                    ):
                        with get_session() as sess:
                            done = import_invoices(sess, rows)
                        show_import("Invoices", done)


# ── Private helpers ───────────────────────────────────────────────────

def _render_invoice_row(anom) -> None:
    icon, status, why = invoice_status(anom)
    with st.container(border=True):
        name, amount = st.columns([3, 1])
        name.markdown(f"{icon} **{anom.client}**: {status}")
        name.caption(why + (" Open Recovery to follow it up." if anom.severity == "ANOMALY" else ""))
        amount.markdown(f"**{format_inr(anom.invoice_amount)}**")
        if anom.days_overdue > 0:
            amount.caption(f"{days(anom.days_overdue)} past the due date")
