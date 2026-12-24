# engine/msmed.py
# Late-payment check and interest under the MSMED Act, 2006.
# The legal numbers and their sources are in data/legal_rules.json.
# This gives a first view only: a CA or lawyer must confirm it.

from __future__ import annotations

import calendar
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from core.money import to_decimal
from core.recovery import (
    CaseFacts, CaseInvoice, Eligibility, Enterprise, InterestLine, InterestResult,
)

RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "legal_rules.json"


def load_rules(path: str | Path = RULES_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pay_by_date(invoice: CaseInvoice, facts: CaseFacts, rules: dict) -> date | None:
    """
    Last day the buyer can pay on time. None when we cannot know it.

    Agreed days run from the invoice date, or from delivery if that was later,
    so the claim never starts before the work was done. The 45-day limit always
    runs from delivery. A written objection can move the acceptance date, so a
    disputed invoice has no date here.
    """
    if facts.delivery_date is None or facts.written_terms is None or facts.disputed:
        return None
    if not facts.written_terms:
        return facts.delivery_date + timedelta(days=rules["default_days"])
    agreed = max(invoice.issue_date, facts.delivery_date) + timedelta(days=invoice.terms_days)
    return min(agreed, facts.delivery_date + timedelta(days=rules["max_agreed_days"]))


def interest_start(pay_by: date) -> date:
    """Interest runs from the day after the last day to pay."""
    return pay_by + timedelta(days=1)


def check_eligibility(
    enterprise: Enterprise, invoice: CaseInvoice, facts: CaseFacts, as_of: date, rules: dict,
) -> Eligibility:
    blockers: list[str] = []
    reasons: list[str] = []
    questions: list[str] = []
    caveats = _common_caveats(rules)
    pay_by = pay_by_date(invoice, facts, rules)

    if enterprise.size is None:
        questions.append("Is your business micro, small or medium on your Udyam certificate?")
    elif enterprise.size not in rules["covered_sizes"]:
        blockers.append("These rules protect micro and small businesses. Yours is medium.")
        caveats.append("If you were micro or small when you supplied this order, ask a CA or lawyer.")
    else:
        reasons.append(f"Your business is {enterprise.size}, which these rules cover.")

    if enterprise.activity is None:
        questions.append("Do you mainly make goods, provide services, or trade (buy and resell)?")
    elif enterprise.activity in rules["uncovered_activities"]:
        blockers.append("Traders who buy and resell appear to be left out of these rules, even with Udyam.")
        caveats.append("If this order included goods you made or a service you gave, ask a CA or lawyer.")

    supplied = min(invoice.issue_date, facts.delivery_date or invoice.issue_date)
    if enterprise.udyam_number is None:
        questions.append("What is your Udyam number, and the registration date on the certificate?")
    elif enterprise.udyam_date is None:
        questions.append("What is the registration date on your Udyam certificate?")
    elif enterprise.udyam_date > supplied:
        questions.append(
            "Your Udyam date is after this supply. Did you have an older MSME registration then? "
            "Show both to a CA or lawyer.")
        caveats.append(
            "Whether registration must come before the order is not settled: the Supreme Court "
            "has sent the question to a larger bench.")
    else:
        reasons.append("Your Udyam registration is not later than this supply.")
        caveats.append("Your Udyam registration may also need to be older than the order itself. Check the order date.")

    if facts.delivery_date is None:
        questions.append("On what date did the buyer receive the goods, or was the service completed?")
    if facts.written_terms is None:
        questions.append("Did you and the buyer agree the payment period in writing?")
    if facts.disputed is None:
        questions.append("Has the buyer objected in writing to the goods, the service or the bill?")
    elif facts.disputed:
        questions.append(
            "On what date did the buyer send the written objection, and when did you settle it? "
            "An objection within 15 days of delivery can move the last day to pay. Ask a CA or lawyer.")

    if pay_by is not None:
        if facts.written_terms:
            caveats.append(
                "We counted your agreed days from the invoice date, or from delivery if that was later. "
                "If your agreement counts from another day, the last day to pay changes.")
            if invoice.terms_days > rules["max_agreed_days"]:
                reasons.append(f"You agreed {invoice.terms_days} days, but the law allows at most "
                               f"{rules['max_agreed_days']} days from delivery.")
        else:
            reasons.append(f"With no written agreement, the buyer has {rules['default_days']} days from delivery.")
        if as_of <= pay_by:
            blockers.append(f"This payment is not late yet. The last day to pay is {_day(pay_by)}.")
        else:
            reasons.append(f"The last day to pay was {_day(pay_by)}. It is {(as_of - pay_by).days} days late.")

    if blockers:        # more answers would not change this result
        status, reasons, questions = "appears_ineligible", blockers, []
    else:
        status = "needs_information" if questions else "appears_eligible"
    return Eligibility(
        status=status, reasons=tuple(reasons), questions=tuple(questions), pay_by=pay_by,
        rules_version=rules["version"], caveats=tuple(caveats),
    )


def calculate_interest(invoice: CaseInvoice, from_date: date, as_of: date, rules: dict) -> InterestResult:
    """
    Compound interest with monthly rests at a multiple of the RBI Bank Rate.

    from_date is the first day of interest: use interest_start(pay_by).
    as_of itself is not counted, so a line's end is the next line's start.
    Months run from from_date (14 Jun to 14 Jul). A full month earns 1/12 of the
    yearly rate; a part month earns its share of that month's days. If the rate
    changes inside a month, the month is split by days but still compounds once.
    Each line is rounded to the paisa so the lines add up to the total.

    Raises ValueError if from_date is before the first Bank Rate in the rules.
    """
    principal = _paise(to_decimal(invoice.amount))
    balance = principal
    rates = sorted((date.fromisoformat(r["from"]), to_decimal(r["rate_pct"]), r["confirmed"])
                   for r in rules["bank_rates"])
    lines: list[InterestLine] = []
    used: set[tuple] = set()

    if as_of > from_date and from_date < rates[0][0]:
        raise ValueError(f"No Bank Rate is saved for dates before {_day(rates[0][0])}. "
                         "Add the older rates to the legal rules first.")

    month = 0
    while (start := _add_months(from_date, month)) < as_of:
        rest = _add_months(from_date, month + 1)
        end = min(rest, as_of)
        cuts = [start, *(r[0] for r in rates if start < r[0] < end), end]
        month_interest = Decimal(0)
        for a, b in zip(cuts, cuts[1:]):
            rate = [r for r in rates if r[0] <= a][-1]
            used.add(rate)
            yearly = rate[1] * rules["bank_rate_multiple"]
            interest = _paise(balance * yearly / 1200 * (b - a).days / (rest - start).days)
            month_interest += interest
            lines.append(InterestLine(start=a, end=b, opening=float(balance),
                                      annual_rate_pct=float(yearly), interest=float(interest)))
        balance += month_interest
        month += 1

    caveats = _common_caveats(rules)
    caveats.append("Interest is on the full invoice amount. Part payments are not taken off.")
    caveats.append("Months are counted from the first late day. A part month is charged by days. "
                   "The Council may count differently.")
    if any(not confirmed for _, _, confirmed in used):
        caveats.append("The RBI Bank Rates used are not yet checked against the RBI website.")
    checked = date.fromisoformat(rules["checked_on"])
    if as_of > checked:
        caveats.append(f"Bank Rates were last checked on {_day(checked)}. A later change is not included.")
    amended = date.fromisoformat(rules["amendment"]["in_force"][0]["from"])
    if as_of > amended:
        caveats.append(f"A change to the interest section may apply from {_day(amended)}. We have not seen its wording.")
    return InterestResult(
        principal=float(principal), from_date=from_date, to_date=as_of, lines=tuple(lines),
        interest=float(balance - principal), total=float(balance), caveats=tuple(caveats),
    )


def _common_caveats(rules: dict) -> list[str]:
    out = []
    if not rules["reviewed_by_professional"]:
        out.append("This is a first check, not legal advice. A CA or lawyer must confirm it.")
    if any(not r["confirmed"] for r in rules["rules"]):
        out.append("Some of these rules are not yet checked against the official text of the law.")
    a = rules["amendment"]
    if a["status"] == "partly_in_force":
        out.append(f"The {a['name']} appears to be only partly in force. "
                   "Ask which parts apply to this invoice.")
    return out


def _add_months(d: date, months: int) -> date:
    """Same day in a later month, or that month's last day if it is shorter."""
    years, month = divmod(d.month - 1 + months, 12)
    year, month = d.year + years, month + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _paise(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"
