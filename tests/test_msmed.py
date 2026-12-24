"""MSMED late-payment check and interest."""

from datetime import date

import pytest

from core.recovery import CaseFacts, CaseInvoice, Enterprise
from engine.msmed import (
    calculate_interest, check_eligibility, interest_start, load_rules, pay_by_date,
)

RULES = load_rules()
AS_OF = date(2026, 7, 18)
APEX = CaseInvoice(id=1, client="Apex Builders", amount=185000, issue_date=date(2026, 5, 14))
PRIYA = Enterprise(name="Priya Designs", udyam_number="UDYAM-TN-00-0000000",
                   udyam_date=date(2024, 1, 1), size="micro", activity="services")
FACTS = CaseFacts(delivery_date=date(2026, 5, 14), written_terms=True, disputed=False)


def facts(**changes):
    return FACTS.model_copy(update=changes)


def check(enterprise=PRIYA, f=FACTS, invoice=APEX, as_of=AS_OF, **changes):
    return check_eligibility(enterprise.model_copy(update=changes), invoice, f, as_of, RULES)


# ── Rules file ───────────────────────────────────────────────────────

def test_every_rule_has_a_source_and_nothing_is_overclaimed():
    assert RULES["reviewed_by_professional"] is False
    for item in RULES["rules"] + RULES["bank_rates"]:
        assert item["source"].startswith("https://")
    assert all(rate["confirmed"] for rate in RULES["bank_rates"])            # read on rbi.org.in
    unconfirmed = {rule["id"] for rule in RULES["rules"] if not rule["confirmed"]}
    assert unconfirmed == {"covered_sizes", "uncovered_activities", "registration_before_contract"}
    assert RULES["amendment"]["confirmed"] is False
    assert RULES["amendment"]["status"] == "partly_in_force"


# ── Last day to pay ──────────────────────────────────────────────────

@pytest.mark.parametrize("terms, written, delivered, expected", [
    (30, True, date(2026, 5, 14), date(2026, 6, 13)),
    (45, True, date(2026, 5, 14), date(2026, 6, 28)),
    (90, True, date(2026, 5, 14), date(2026, 6, 28)),    # capped at 45 days
    (0, True, date(2026, 5, 14), date(2026, 5, 14)),
    (30, False, date(2026, 5, 14), date(2026, 5, 29)),   # no agreement: 15 days
    (30, True, date(2026, 5, 24), date(2026, 6, 23)),    # delivered after billing
    (30, True, date(2026, 4, 20), date(2026, 6, 4)),     # billed late: cap runs from delivery
])
def test_pay_by_date(terms, written, delivered, expected):
    invoice = APEX.model_copy(update={"terms_days": terms})
    assert pay_by_date(invoice, facts(written_terms=written, delivery_date=delivered), RULES) == expected


@pytest.mark.parametrize("change", [
    {"delivery_date": None}, {"written_terms": None}, {"disputed": True},
])
def test_pay_by_is_unknown_without_the_facts(change):
    assert pay_by_date(APEX, facts(**change), RULES) is None


# ── Eligibility ──────────────────────────────────────────────────────

def test_apex_appears_eligible():
    r = check()
    assert r.status == "appears_eligible" and r.pay_by == date(2026, 6, 13)
    assert not r.questions and r.rules_version == RULES["version"]
    text = " ".join(r.caveats)
    assert "Amendment" in text and "CA or lawyer" in text and "invoice date" in text


def test_nothing_answered_asks_and_never_guesses():
    r = check_eligibility(Enterprise(name="X"), APEX, CaseFacts(), AS_OF, RULES)
    assert r.status == "needs_information" and r.pay_by is None
    assert len(r.questions) == 6      # Udyam, size, activity, delivery, terms, dispute


@pytest.mark.parametrize("change", [{"size": None}, {"activity": None},
                                    {"udyam_number": None}, {"udyam_date": None}])
def test_one_missing_enterprise_answer_asks_one_question(change):
    r = check(**change)
    assert r.status == "needs_information" and len(r.questions) == 1


@pytest.mark.parametrize("change, word", [({"size": "medium"}, "medium"), ({"activity": "trading"}, "trad")])
def test_medium_and_trading_are_not_covered(change, word):
    r = check(**change)
    assert r.status == "appears_ineligible" and word in " ".join(r.reasons).lower()


def test_unknown_facts_do_not_hide_a_clear_no():
    assert check(f=CaseFacts(), size="medium").status == "appears_ineligible"


def test_registration_after_supply_is_unsettled_not_refused():
    r = check(udyam_date=date(2026, 5, 15))
    assert r.status == "needs_information" and "Supreme Court" in " ".join(r.caveats)
    assert check(udyam_date=date(2026, 5, 14)).status == "appears_eligible"


def test_dispute_needs_dates_and_gives_no_deadline():
    r = check(f=facts(disputed=True))
    assert r.status == "needs_information" and r.pay_by is None
    assert "objection" in r.questions[0]


def test_not_late_until_the_day_after_the_last_day():
    on_the_day = check(as_of=date(2026, 6, 13))
    assert on_the_day.status == "appears_ineligible" and "not late" in on_the_day.reasons[0].lower()
    assert on_the_day.pay_by == date(2026, 6, 13)
    assert check(as_of=date(2026, 6, 14)).status == "appears_eligible"


def test_terms_over_the_cap_are_explained():
    r = check(invoice=APEX.model_copy(update={"terms_days": 60}))
    assert any("45 days" in x for x in r.reasons)


# ── Interest ─────────────────────────────────────────────────────────

def test_apex_interest():
    # Last day to pay 13 Jun, so interest from 14 Jun. Bank Rate 5.50% x 3 = 16.50% a year.
    # 14 Jun-14 Jul, full month:  1,85,000.00 x 16.5% / 12             = 2,543.75
    # 14 Jul-18 Jul, 4 of 31 days: 1,87,543.75 x 16.5% / 12 x 4 / 31   =   332.74
    r = calculate_interest(APEX, interest_start(date(2026, 6, 13)), AS_OF, RULES)
    assert [x.interest for x in r.lines] == [2543.75, 332.74]
    assert r.lines[1].opening == 187543.75 and r.lines[0].annual_rate_pct == 16.5
    assert (r.interest, r.total) == (2876.49, 187876.49)


def test_rate_change_inside_a_month_splits_it_without_an_extra_rest():
    # 20 Sep-20 Oct 2026 has 30 days. The Bank Rate rises on 7 Oct.
    # 20 Sep-7 Oct, 17 days: 1,00,000 x 16.50% / 12 x 17/30 = 779.17
    # 7 Oct-20 Oct, 13 days: 1,00,000 x 17.25% / 12 x 13/30 = 622.92
    # 20 Oct-20 Nov, full month: 1,01,402.09 x 17.25% / 12  = 1,457.66 (compounds only here)
    invoice = APEX.model_copy(update={"amount": 100000.0})
    r = calculate_interest(invoice, date(2026, 9, 20), date(2026, 11, 20), RULES)
    assert [(x.opening, x.interest) for x in r.lines] == [
        (100000.0, 779.17), (100000.0, 622.92), (101402.09, 1457.66)]
    assert r.interest == 2859.75


def test_month_end_start_does_not_drift():
    r = calculate_interest(APEX, date(2026, 1, 31), date(2026, 4, 30), RULES)
    assert [x.end for x in r.lines] == [date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)]


@pytest.mark.parametrize("as_of", [date(2026, 6, 14), date(2026, 6, 1)])
def test_no_interest_before_a_day_has_passed(as_of):
    r = calculate_interest(APEX, date(2026, 6, 14), as_of, RULES)
    assert (r.interest, r.total, r.lines) == (0, 185000, ())


def test_date_before_the_first_rate_is_an_error():
    with pytest.raises(ValueError, match="Bank Rate"):
        calculate_interest(APEX, date(2025, 2, 6), AS_OF, RULES)


def test_interest_caveats():
    def text(as_of):
        return " ".join(calculate_interest(APEX, date(2026, 6, 14), as_of, RULES).caveats)
    assert "CA or lawyer" in text(AS_OF) and "Amendment" in text(AS_OF)
    assert "not yet checked against the RBI" not in text(AS_OF)
    unread = {**RULES, "bank_rates": [{**r, "confirmed": False} for r in RULES["bank_rates"]]}
    caveats = calculate_interest(APEX, date(2026, 6, 14), AS_OF, unread).caveats
    assert any("not yet checked against the RBI" in c for c in caveats)
    assert "15 Oct 2026" not in text(AS_OF) and "15 Oct 2026" in text(date(2026, 10, 16))
    assert "later change" not in text(AS_OF) and "later change" in text(date(2027, 1, 5))
