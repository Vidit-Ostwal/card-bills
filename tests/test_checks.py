from datetime import date
from decimal import Decimal

import pytest

from card_bills import checks
from card_bills.model import Amount, Extraction

TEXT = "Card ending 4821. Total Rs. 1,04,382.67 Min 5,219.13 Pay by 24 Dec 2026 Statement 06/12/2026"
RECEIVED = date(2026, 12, 7)


def item(**k):
    base = dict(is_bill=True, card_last4="4821", amounts=[Amount("INR", "104382.67", "5219.13")],
                statement_date="2026-12-06", due_date="2026-12-24")
    return Extraction(**{**base, **k})


def test_good_bill_has_no_problems():
    assert checks.problems(item(), TEXT, RECEIVED) == []


@pytest.mark.parametrize("change, reason", [
    (dict(card_last4=None), "missing_card"),
    (dict(card_last4="9999"), "card_not_in_text"),
    (dict(amounts=[]), "missing_total"),
    (dict(amounts=[Amount("INR", "104382.76", "5219.13")]), "total_due_not_in_text"),
    (dict(amounts=[Amount("INR", "4382.67", "5219.13")]), "total_due_not_in_text"),
    (dict(amounts=[Amount("INR", "5219.13", "104382.67")]), "minimum_above_total"),
    (dict(due_date=None), "missing_due_date"),
    (dict(due_date="2026-12-25"), "due_date_not_in_text"),
    (dict(due_date="2026-02-31"), "due_date_not_in_text"),
    (dict(due_date="2025-12-24"), "due_date_unlikely"),
])
def test_each_problem_is_reported(change, reason):
    assert reason in checks.problems(item(**change), TEXT, RECEIVED)


@pytest.mark.parametrize("text, value", [
    ("1,234.50", "1234.50"), ("1.234,50 €", "1234.5"), ("₹1,04,382.67", "104382.67"), ("6754", "6754.00"),
    ("Rs 500.", "500"), ("1 284,50", "1284.50"), ("CHF 1'200.00", "1200")])
def test_number_formats(text, value):
    assert Decimal(value) in checks.numbers_in(text)


@pytest.mark.parametrize("text", ["5/1/2027", "05.01.2027", "Jan 5, 2027", "5th January", "05-Jan-27", "January\n5"])
def test_date_formats(text):
    assert checks.date_in("2027-01-05", text)


def test_date_is_not_found_inside_another():
    assert not checks.date_in("2027-01-05", "15 January 2027 and 25/01/2027")


def test_minor_units():
    assert checks.to_minor("12500.00", "INR") == 1250000
    assert checks.to_minor("-640.00", "INR") == -64000
    assert checks.to_minor("1500", "JPY") == 1500
    assert checks.to_minor("1.234", "KWD") == 1234
    with pytest.raises(ValueError):
        checks.to_minor("1.5", "JPY")


@pytest.mark.parametrize("made_up", ["2026-12-07", "2026-12-24"])
def test_invented_statement_date_is_dropped(made_up):
    i = item(statement_date=made_up)
    checks.drop_invented_statement_date(i, TEXT)
    assert i.statement_date is None
