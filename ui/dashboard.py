# ui/dashboard.py
# B15.2 — Dashboard page, and the "More" page behind the menu button
# Owner: Rishil
# Deps: B05, ui/styles.py, core/money.py
#
# RULES:
#   - Render only. No DB access. No LLM calls. Money comes from the engines.
#   - Names typed or imported by the owner are escaped before they go into HTML.
#   - The "if they pay" figures re-run the real engines — never LLM-generated.

from __future__ import annotations

import calendar
from base64 import b64encode
from datetime import date, datetime, timedelta
from html import escape

import streamlit as st

from core.config import CRITICAL_RUNWAY_DAYS, WEIGHT_DSO, WEIGHT_QR, WEIGHT_RQ, WEIGHT_RUNWAY
from core.recovery import CaseEvent
from core.schemas import AnalysisResult, Anomaly, WhatIfResult
from core.money import format_inr
from core.words import GST, SCORES, days
from ui import shell
from ui.styles import risk_badge_html

RANGES = {"1W": 7, "2W": 14, "1M": 30, "2M": 60, "3M": 90}


def render(result: AnalysisResult, steps: dict[str, CaseEvent]) -> None:
    """
    The dashboard: how long the cash lasts, and what to do about it.

    steps: the latest step taken with each customer (ui/recovery.py last_steps).
    """
    from engine.what_if import what_if_scenario

    snap = result.snapshot
    unusual = [a for a in result.anomalies.anomalies if a.severity == "ANOMALY"]
    # Someone past the due date can be chased; someone merely slower than usual cannot yet
    late = next((a for a in unusual if a.days_overdue > 0), unusual[0] if unusual else None)
    paid = what_if_scenario(snap, late.client) if late else None

    left, right = st.columns([10, 23], gap="medium")
    with left:
        st.html(COVER)
    with right:
        _top_line(snap.company_name, snap.as_of)
        _cash_card(result, late, paid)
        st.html(_snapshot_html(result))

    quote, priorities, month = st.columns([10, 15, 13], gap="large")
    with quote:
        _next_step(late, paid, steps)
    with priorities:
        with st.container(key="priorities_head", horizontal=True, horizontal_alignment="distribute"):
            st.html('<div class="eyebrow">Top priorities</div>')
            st.button("See all", key="dash_see_all", type="tertiary", on_click=shell.go, args=("bills",))
        st.html(_priorities_html(_priorities(result)))
    with month:
        st.html(_calendar_html(snap.as_of, [(d.due_date, d.payee) for d in result.payments.decisions]))

    with st.container(key="quick"):
        title, *cells = st.columns([5, 9, 9, 9, 9], vertical_alignment="center")
        title.html('<div class="eyebrow">Quick actions</div>')
        for cell, (key, label, icon, page) in zip(cells, (
            ("invoice", "Add invoice", ":material/description:", "invoices"),
            ("bill", "Add bill", ":material/receipt_long:", "bills"),
            ("reminder", "Read reminder", ":material/mail:", "recovery"),
            ("claim", "Claim file", ":material/folder_check:", "recovery"),
        )):
            cell.button(label, icon=icon, key=f"quick_{key}", on_click=shell.go, args=(page,),
                        width="stretch")


# ── Dashboard pieces ──────────────────────────────────────────────

COVER = """<div class="cover"><div class="brand">LedgeAI &nbsp;—✦</div><h1>Cash<br>Flow</h1>
<div class="planner">Planner</div><div class="cover-row"><p>Get paid<br>on time.<br>Keep your<br>cash safe.</p>
<div class="arch"><div></div></div></div></div>"""


def _top_line(company: str, as_of: date) -> None:
    hour = datetime.now().hour
    hello = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    with st.container(key="top_line", horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="top-line"><span class="eyebrow"><i>✦</i> {hello}, {escape(company)}</span>'
                f'<span class="date">{as_of:%d %B %Y}<small>{as_of:%A}</small></span></div>')
        st.button("", icon=":material/menu:", key="dash_menu", help="Settings, AI summary, GST dates and loan check",
                  on_click=shell.go, args=(shell.MORE,))


def _cash_card(result: AnalysisResult, late: Anomaly | None, paid: WhatIfResult | None) -> None:
    from engine.what_if import balance_if_paid
    snap = result.snapshot
    with st.container(key="cash_card"):
        chosen = RANGES[st.session_state.get("cash_range") or "3M"]
        aside = (f"{days(paid.new_runway_days)} if {escape(late.client)}<br>pays {format_inr(paid.delta_cash)}"
                 if late else "No customer is<br>unusually late")
        if_paid = balance_if_paid(snap, late.client) if late else ()
        title, big, note = _cash_words(result)
        st.html(f'<div class="cash-top"><div><div class="eyebrow">{title}</div>'
                f'<div class="big" title="{note}">{big}</div></div><div class="aside">{aside}</div></div>'
                + _chart_html(result.projection.daily_expected[:chosen], if_paid[:chosen], snap.as_of,
                              result.projection.crossover_day, late.client if late else ""))
        st.segmented_control("How far ahead", list(RANGES), default="3M", key="cash_range",
                             label_visibility="collapsed")


def _cash_words(result: AnalysisResult) -> tuple[str, str, str]:
    """(heading, big figure, explanation). Runway counts down to the buffer, so it is 0 below it."""
    if result.snapshot.cash_balance > result.snapshot.min_buffer:
        return "Cash will last", days(result.liquidity.runway_days), "Days before your cash falls to the safety buffer"
    left = result.projection.crossover_day
    return ("Below your safety buffer", "Over 90 days left" if left is None else f"{days(left)} left",
            "Days before your cash is expected to reach zero")


def _chart_html(now: tuple[float, ...], paid: tuple[float, ...], as_of: date,
                runs_out: int | None, client: str) -> str:
    """The expected balance as a line, with a dotted line for what a payment would change."""
    w, h, pad = 750, 128, 10
    low, high = min(0.0, *now, *paid), max(0.0, *now, *paid)
    span = (high - low) or 1.0

    def y(v: float) -> float:
        return pad + (high - v) * (h - 2 * pad) / span

    def line(values: tuple[float, ...]) -> str:
        points = [(i * w / (len(values) - 1), y(v)) for i, v in enumerate(values)]
        path = f"M{points[0][0]:.1f} {points[0][1]:.1f}"
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            mid = (x1 + x2) / 2
            path += f"C{mid:.1f} {y1:.1f} {mid:.1f} {y2:.1f} {x2:.1f} {y2:.1f}"
        return path

    # Streamlit removes inline <svg>, so the lines are an image and the words are HTML on top
    lines = [f'<path fill="url(#f)" d="{line(now)}V{h}H0Z"/>',
             f'<path stroke="#fff" stroke-opacity=".2" d="M0 {y(0):.1f}H{w}"/>']
    words = []
    if paid:
        name = escape(client.split()[0]) if client.split() else "they"
        lines.append(f'<path stroke="#B9C7B6" stroke-width="1.6" stroke-dasharray="2 6" '
                     f'stroke-linecap="round" d="{line(paid)}"/>')
        words.append(f'<span class="end" style="right:3%;top:{y(paid[-1]) / h * 100:.0f}%">If {name} pays</span>')
    lines.append(f'<path stroke="#E3BD9E" stroke-width="2.2" d="{line(now)}"/>')
    label = "Your cash stays above zero"
    if runs_out is not None and runs_out < len(now):
        at = float(runs_out)
        if runs_out and now[runs_out - 1] > now[runs_out]:
            # The curve crosses zero part way through the step down to that day
            at += (now[runs_out - 1] / (now[runs_out - 1] - now[runs_out]) - 0.5) / 2 - 0.5
        x = at / (len(now) - 1) * 100
        day = f"{as_of + timedelta(days=runs_out):%d %b}"
        label = f"Your cash runs out on {day}"
        top = f"top:{y(0) / h * 100:.1f}%"
        # Near the right edge the words go on the left of the dot
        side = f"left:calc({x:.1f}% + 18px)" if x < 75 else f"right:calc({100 - x:.1f}% + 18px)"
        words.append(f'<i style="left:{x:.1f}%;{top}"></i><span style="{side};{top}">Runs out {day}</span>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" fill="none">'
           '<linearGradient id="f" x2="0" y2="1"><stop stop-color="#dcb596" stop-opacity=".42"/>'
           f'<stop offset="1" stop-color="#dcb596" stop-opacity="0"/></linearGradient>{"".join(lines)}</svg>')
    image = b64encode(svg.encode()).decode()
    return (f'<div class="cash-chart"><img alt="{label}" src="data:image/svg+xml;base64,{image}">'
            f'{"".join(words)}</div>')


def _snapshot_html(result: AnalysisResult) -> str:
    late = [a for a in result.anomalies.anomalies if a.days_overdue > 0]
    owing = len({a.client for a in late})
    bills = result.payments.decisions
    cards = (
        ("Cash in bank", format_inr(result.snapshot.cash_balance), "Today", "account_balance_wallet", "sage"),
        ("Late payments", format_inr(sum(a.invoice_amount for a in late)),
         f"{owing} customer{'s' if owing != 1 else ''} owe{'s' if owing == 1 else ''} you" if owing else "Nobody is late",
         "schedule", "peach"),
        ("Bills to pay", format_inr(sum(d.amount for d in bills)),
         f"{len(bills)} bill{'s' if len(bills) != 1 else ''} by {max(d.due_date for d in bills):%d %b}" if bills else "No open bills",
         "receipt_long", "sage"),
        ("Safety buffer", format_inr(result.snapshot.min_buffer), "Kept aside for emergencies", "verified_user", "peach"),
    )
    return ('<div class="row-head"><span class="eyebrow">Money snapshot</span><span>Today</span></div><div class="snap">'
            + "".join(f'<div class="card"><div class="eyebrow">{t}</div><b>{m}</b><small>{note}</small>'
                      f'<i class="icon {colour}" aria-hidden="true">{mark}</i></div>' for t, m, note, mark, colour in cards) + "</div>")


def _next_step(late: Anomaly | None, paid: WhatIfResult | None, steps: dict[str, CaseEvent]) -> None:
    text, button, page = "No customer is unusually late. Keep your invoices up to date.", "Add an invoice", "invoices"
    if late:
        name, owed, done = escape(late.client), format_inr(paid.delta_cash), steps.get(late.client)
        button, page = "See the next step", "recovery"
        if late.days_overdue <= 0:
            text = f"{name} is slower than usual, but {owed} is not due yet."
            button, page = "See the invoice", "invoices"
        elif done is None:
            text, button = f"Ask {name} for {owed} today. Your reminder is ready.", "Read and approve"
        elif done.kind == "reminder_sent":
            text = f"You reminded {name} about {owed} on {done.at:%d %b}."
        elif done.kind == "reply_received":
            text = f"{name} replied on {done.at:%d %b}. {owed} is still unpaid."
        else:
            text = f"The claim file for {name} is ready. {owed} is still unpaid."
    with st.container(key="next_step"):
        st.html(f"<i>✦</i><p>{text}</p>")
        st.button(button, key="dash_remind", type="tertiary", on_click=shell.go,
                  args=(page, late.client if page == "recovery" else None))


def _priorities(result: AnalysisResult) -> list[tuple[str, float, str]]:
    """(what to do, amount, when): unusually late customers first, then bills by due date."""
    rows = [(f"Collect from {a.client}", a.invoice_amount, f"{days(a.days_overdue)} late") if a.days_overdue > 0
            else (f"Check with {a.client}", a.invoice_amount, "Not due yet")
            for a in result.anomalies.anomalies if a.severity == "ANOMALY"]
    words = {"PAY_NOW": "Pay {}", "SCHEDULED": "Keep money ready for {}", "DEFER": "Ask {} for more time"}
    rows += [(words[d.action].format(d.payee), d.amount,
              f"Was due {d.due_date:%d %b}" if d.due_date < result.snapshot.as_of else f"Due {d.due_date:%d %b}")
             for d in sorted(result.payments.decisions, key=lambda d: d.due_date)]
    return rows[:3]


def _priorities_html(rows: list[tuple[str, float, str]]) -> str:
    if not rows:
        return '<p class="empty">Nothing needs you today.</p>'
    top = max(amount for _, amount, _ in rows) or 1
    return "".join(
        f'<div class="priority"><em>{n:02d}</em><div>{escape(what)}<small>{format_inr(amount)}</small>'
        f'<s title="Compared with the largest amount here"><u style="width:{amount / top * 100:.0f}%"></u></s></div>'
        f'<span>{when}</span></div>' for n, (what, amount, when) in enumerate(rows, 1))


def _calendar_html(today: date, bills: list[tuple[date, str]]) -> str:
    due: dict[date, str] = {}
    for day, payee in bills:
        due[day] = f"{due[day]}, {payee}" if day in due else payee
    cells = "".join(f"<b>{d}</b>" for d in "SMTWTFS")
    for week in calendar.Calendar(firstweekday=6).monthdatescalendar(today.year, today.month):
        for d in week:
            kind = " ".join(name for name, on in (
                ("other", d.month != today.month), ("today", d == today), ("due", d in due)) if on)
            title = f' title="Due: {escape(due[d])}"' if d in due else ""
            cells += f'<span class="{kind}"{title}>{d.day}</span>'
    return (f'<div class="row-head"><span class="eyebrow">Bill calendar</span><span>{today:%B %Y}</span></div>'
            f'<div class="month">{cells}</div>')


# ── The "More" page ───────────────────────────────────────────────

def render_more(result: AnalysisResult, narrative: dict | None) -> None:
    """The detail behind the dashboard: AI summary, risk score, GST dates, loan check."""
    liq = result.liquidity
    st.markdown("### ✨ Summary")
    if narrative:
        with st.container(border=True):
            _render_narrative(result, narrative)
        with st.expander("🔍 How the AI's numbers were checked", expanded=False):
            _render_grounding_audit(result, narrative)

    st.markdown("### Risk")
    st.markdown(
        risk_badge_html(liq.risk_level, liq.risk_score),
        unsafe_allow_html=True,
    )
    if liq.short_runway:
        st.caption(
            f"Critical because there are fewer than {CRITICAL_RUNWAY_DAYS} days of cash "
            "above the safety buffer, whatever the score."
        )
    with st.expander("How the risk score is worked out", expanded=False):
        st.caption(
            "Out of 100, and higher is safer. Below 25 is critical, and so is having "
            f"fewer than {CRITICAL_RUNWAY_DAYS} days of cash."
        )
        weights = {"runway": WEIGHT_RUNWAY, "quick_r": WEIGHT_QR, "dso": WEIGHT_DSO, "rec_qual": WEIGHT_RQ}
        for component, score in liq.components.items():
            st.markdown(f"{SCORES[component]}: **{score:.0f}** of {weights[component] * 100:.0f}")

    _render_gst_panel(result)
    _render_bankability_panel(result)


# ── Private helpers ───────────────────────────────────────────────

def _render_narrative(result: AnalysisResult, narrative: dict) -> None:
    """Render LLM/fallback narrative as text."""
    is_fallback = result.liquidity.is_fallback

    if is_fallback:
        st.markdown(
            '<div class="fallback-badge">standard wording, '
            'the AI is off</div>',
            unsafe_allow_html=True,
        )

    st.markdown(f"#### {narrative.get('headline', '')}")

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
