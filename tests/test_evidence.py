from decimal import Decimal

import pytest
from helpers import FakeMail, make_email, make_pdf
from test_sync import BANK, ScriptedModel, bill, bills

from card_bills.db import Database
from card_bills.evidence import MAX, find
from card_bills.sync import sync

D = Decimal


@pytest.mark.parametrize("field, value, text, quote, written", [
    ("total_due", D("12500"), "Hello\nTotal Amount Due: Rs. 12,500.00\nBye", "Total Amount Due: Rs. 12,500.00", "12,500.00"),
    ("total_due", D("104382.67"), "Total due\n₹1,04,382.67\nMinimum due\n₹5,219.13", "Total due ₹1,04,382.67", "1,04,382.67"),
    ("total_due", D("1284.5"), "Amount to pay: 1.284,50 €", "Amount to pay: 1.284,50 €", "1.284,50"),
    ("total_due", D("-640"), "Total amount due: INR -640.00", "Total amount due: INR -640.00", "640.00"),
    # the same number twice: the line that is about the total wins
    ("total_due", D("500"), "Late fee Rs 500\nTotal due Rs 500", "Total due Rs 500", "500"),
    ("total_due", D("96.20"), "Minimum payment: $96.20\nTotal balance: $96.20", "Total balance: $96.20", "96.20"),
    ("minimum_due", D("96.20"), "Total balance: $96.20\nMinimum payment: $96.20", "Minimum payment: $96.20", "96.20"),
    ("due_date", "2027-01-02", "Statement 2 January 2027\nPay by 2 January 2027.", "Pay by 2 January 2027.", "2 January 2027"),
    ("due_date", "2026-12-28", "due dt 28-Dec-26 now", "due dt 28-Dec-26 now", "28-Dec-26"),
    ("due_date", "2027-01-04", "Due January 4, 2027", "Due January 4, 2027", "January 4, 2027"),
    ("card", "21", "21 Dec: your card XX21", "21 Dec: your card XX21", "21"),
    ("card", "4821", "Card 4000 XXXX XXXX 4821", "Card 4000 XXXX XXXX 4821", "4821"),
])
def test_finds_the_right_line(field, value, text, quote, written):
    assert find(field, value, text) == (quote, written)


def test_nothing_is_made_up():
    assert find("total_due", D("999"), "Total due Rs 1,999.00") is None
    assert find("due_date", "2026-12-05", "Due 15/12/2026") is None


def test_long_lines_are_cut_around_the_value():
    text = "word " * 100 + "total due Rs 12,500.00 " + "more " * 100
    quote, written = find("total_due", D("12500"), text)
    assert len(quote) <= MAX + 4 and "total due Rs 12,500.00" in quote and quote.startswith("… word") and quote.endswith("more …")
    assert written == "12,500.00"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "b.db")
    yield d
    d.close()


def quotes(db):
    return {r["field"]: (r["source"], r["quote"]) for r in db.all("SELECT * FROM evidence WHERE field != 'checked'")}


def test_quotes_are_saved_from_email_and_pdf(db):
    mail = FakeMail()
    pdf = make_pdf("Total due 500.00\nMinimum due 50.00\nPay by 20 Dec 2026")
    mail.add("m1", "2026-12-02", make_email(BANK, "A", "Statement for card ending 1234 attached", pdf=pdf))
    sync(db, mail, ScriptedModel({"A": bill(total=None, due=None), "pdf": bill()}))
    q = quotes(db)
    assert q["card"][0] == "email" and q["total_due"] == ("PDF", "Total due 500.00") and q["due_date"] == ("PDF", "Pay by 20 Dec 2026")


def test_older_bills_get_quotes_without_the_model(db):
    mail = FakeMail()
    mail.add("m1", "2026-12-02", make_email(BANK, "A", "Card ending 1234. Total Rs 500.00\nmin Rs 50.00\ndue 20 Dec 2026"))
    model = ScriptedModel({"A": bill()})
    sync(db, mail, model)
    db.con.execute("DELETE FROM evidence")
    mail.fetched.clear()
    sync(db, mail, model)
    sync(db, mail, model)
    assert model.reads == 1 and mail.fetched == ["m1"] and set(quotes(db)) == {"card", "total_due", "minimum_due", "due_date"}


def test_upgrade_keeps_existing_bills(tmp_path, monkeypatch):
    from card_bills import db as dbmod
    both = dbmod.MIGRATIONS
    monkeypatch.setattr(dbmod, "MIGRATIONS", both[:1])
    old = Database(tmp_path / "old.db")
    from datetime import date
    old.add_bill(old.card("x.example", "1234"), "m", date(2026, 12, 2), currency="INR", total_due=1, minimum_due=1, statement_date=None, due_date=None)
    old.close()
    monkeypatch.setattr(dbmod, "MIGRATIONS", both)
    new = Database(tmp_path / "old.db")
    assert len(bills(new)) == 1 and new.all("SELECT * FROM evidence") == []
    new.close()
