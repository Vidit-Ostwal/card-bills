import sqlite3

import pytest
from helpers import FakeMail, make_email, make_pdf

from card_bills import db as dbmod
from card_bills.db import Database
from card_bills.model import Amount, Extraction, ModelUnavailable
from card_bills.sync import AlreadyRunning, only_one, sync

BANK = "Test Bank <bills@test.example>"
BODY = "Card ending 1234. Total Rs 500.00, minimum Rs 50.00, due 20 Dec 2026."


def bill(total="500.00", minimum="50.00", due="2026-12-20", last4="1234", currency="INR"):
    return Extraction(True, last4, [Amount(currency, total, minimum)] if total else [], None, due)


class ScriptedModel:
    """Answers by subject. An exception as the answer is raised. PDF answers use the key 'pdf'."""

    def __init__(self, answers):
        self.answers, self.reads = answers, 0

    def is_likely_bill(self, sender, subject, snippet):
        return subject in self.answers

    def read(self, received, sender, subject, text, source="Email"):
        import copy
        self.reads += 1
        a = self.answers["pdf" if source.startswith("PDF") else subject]
        if isinstance(a, Exception):
            raise a
        return copy.deepcopy(a)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "bills.db")
    yield d
    d.close()


@pytest.fixture
def mail():
    return FakeMail()


def bills(db):
    return [dict(r) for r in db.all("SELECT * FROM bills ORDER BY id")]


def open_reasons(db):
    return {r["reason"] for r in db.all("SELECT reason FROM review_items WHERE resolved_at IS NULL")}


def test_new_bill_is_saved_and_announced_once(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    told = []
    model = ScriptedModel({"Statement": bill()})
    sync(db, mail, model, notify=told.append)
    sync(db, mail, model, notify=told.append)
    [b] = bills(db)
    assert (b["total_due"], b["minimum_due"], b["currency"], b["due_date"]) == (50000, 5000, "INR", "2026-12-20")
    assert len(told) == 1 and model.reads == 1
    assert open_reasons(db) == {"new_sender"}


def test_confirmed_sender_needs_no_review_and_rejected_sender_is_never_read(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    model = ScriptedModel({"Statement": bill(), "Next": bill(due="2027-01-20")})
    sync(db, mail, model)
    db.decide_sender("test.example", "confirmed")
    assert open_reasons(db) == set()
    mail.add("m2", "2027-01-02", make_email(BANK, "Next", BODY.replace("20 Dec 2026", "20 Jan 2027")))
    assert sync(db, mail, model).new[0].needs_review is False
    db.decide_sender("test.example", "rejected")
    assert bills(db) == []
    mail.add("m3", "2027-01-03", make_email(BANK, "Statement", BODY))
    assert sync(db, mail, model).results == {"m3": "rejected"} and model.reads == 2


def test_reminder_is_a_repeat_and_keeps_the_first_amount(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    mail.add("m2", "2026-12-18", make_email(BANK, "Reminder", BODY.replace("500", "200")))
    r = sync(db, mail, ScriptedModel({"Statement": bill(), "Reminder": bill(total="200.00")}))
    assert r.results == {"m1": "bill", "m2": "repeat"}
    assert [b["total_due"] for b in bills(db)] == [50000]


def test_paid_mark_survives_a_reminder(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    model = ScriptedModel({"Statement": bill(), "Reminder": bill()})
    sync(db, mail, model)
    db.con.execute("UPDATE bills SET marked_paid_at = 'now'")
    mail.add("m2", "2026-12-18", make_email(BANK, "Reminder", BODY))
    sync(db, mail, model)
    assert [b["marked_paid_at"] for b in bills(db)] == ["now"]


def test_notice_without_details_is_completed_by_a_later_email(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Online", "Statement for card 1234 is online"))
    model = ScriptedModel({"Online": bill(total=None, due=None), "Reminder": bill()})
    assert len(sync(db, mail, model).new) == 1
    assert {"missing_total", "missing_due_date"} <= open_reasons(db)
    mail.add("m2", "2026-12-15", make_email(BANK, "Reminder", BODY))
    assert sync(db, mail, model).new == []
    [b] = bills(db)
    assert (b["total_due"], b["due_date"]) == (50000, "2026-12-20")
    assert open_reasons(db) == {"new_sender"}


def test_next_month_and_other_card_are_separate_bills(db, mail):
    answers = {"A": bill(), "B": bill(due="2027-01-20"), "C": bill(last4="9999")}
    for i, (s, day) in enumerate((("A", "2026-12-02"), ("B", "2027-01-02"), ("C", "2026-12-02"))):
        mail.add(f"m{i}", day, make_email(BANK, s, BODY))
    assert len(sync(db, mail, ScriptedModel(answers)).new) == 3


def test_next_month_notice_without_details_is_a_new_bill(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY))
    mail.add("m2", "2027-01-01", make_email(BANK, "B", "Statement for 1234 is online"))
    assert len(sync(db, mail, ScriptedModel({"A": bill(), "B": bill(total=None, due=None)})).new) == 2


def test_two_currencies_make_two_bills(db, mail):
    two = bill()
    two.amounts.append(Amount("USD", "10.00", "1.00"))
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY + " USD 10.00 min 1.00"))
    sync(db, mail, ScriptedModel({"A": two}))
    assert [(b["currency"], b["total_due"]) for b in bills(db)] == [("INR", 50000), ("USD", 1000)]


def test_fake_sender_is_not_read(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY, auth="fail"))
    model = ScriptedModel({"Statement": bill()})
    assert sync(db, mail, model).results == {"m1": "not_authentic"}
    assert model.reads == 0 and bills(db) == []


def test_only_likely_bills_are_downloaded_and_nothing_else_is_kept(db, mail):
    mail.add("m1", "2026-12-02", make_email("Pal <pal@friend.example>", "Private lunch", "hi"))
    sync(db, mail, ScriptedModel({}))
    assert mail.fetched == []
    row = dict(db.one("SELECT * FROM processed_emails"))
    assert (row["result"], row["sender"], row["subject"]) == ("not_bill", None, None)


def test_locked_pdf_shows_the_bill_then_completes_after_the_password(db, mail):
    pdf = make_pdf(BODY, "pw")
    mail.add("m1", "2026-12-02", make_email(BANK, "Attached", "Statement for card 1234 attached", pdf=pdf))
    model = ScriptedModel({"Attached": bill(total=None, due=None), "pdf": bill()})
    told = []
    sync(db, mail, model, notify=told.append)
    assert "pdf_locked" in open_reasons(db) and len(told) == 1
    db.read_again("m1")
    sync(db, mail, model, pdf_passwords=lambda domain, last4: ["old", "pw"], notify=told.append)
    [b] = bills(db)
    assert b["total_due"] == 50000 and len(told) == 1
    assert open_reasons(db) == {"new_sender"}


def test_bad_email_is_tried_three_times_then_shown(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Bad", BODY))
    mail.add("m2", "2026-12-02", make_email(BANK, "Statement", BODY))
    model = ScriptedModel({"Bad": ValueError("secret text"), "Statement": bill()})
    first = sync(db, mail, model)
    assert first.results == {"m1": "retry", "m2": "bill"} and first.errors == ["ValueError"]
    assert sync(db, mail, model).results == {"m1": "retry"}
    assert sync(db, mail, model).results == {"m1": "failed"}
    assert sync(db, mail, model).results == {}
    assert "could_not_read" in open_reasons(db)


def test_model_failure_keeps_the_place_and_loses_nothing(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    mail.add("m2", "2026-12-02", make_email(BANK, "Other", BODY))
    broken = ScriptedModel({"Statement": bill(), "Other": ModelUnavailable("x")})
    with pytest.raises(ModelUnavailable):
        sync(db, mail, broken)
    assert db.get("mail_cursor") is None
    r = sync(db, mail, ScriptedModel({"Statement": bill(), "Other": bill(last4="5555")}))
    assert r.results == {"m2": "bill"} and len(bills(db)) == 2


def test_crash_while_saving_leaves_no_half_bill(db, mail, monkeypatch):
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    model = ScriptedModel({"Statement": bill()})
    with monkeypatch.context() as m:
        m.setattr(Database, "record_email", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            sync(db, mail, model)
    assert bills(db) == []
    sync(db, mail, model)
    assert len(bills(db)) == 1


def test_two_syncs_cannot_overlap(db, mail):
    with only_one(db.path.with_suffix(".lock")):
        with pytest.raises(AlreadyRunning):
            sync(db, mail, ScriptedModel({}))


def test_failed_migration_changes_nothing_and_leaves_a_backup(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    d = Database(path)
    d.set("k", "v")
    d.close()
    monkeypatch.setattr(dbmod, "MIGRATIONS", [*dbmod.MIGRATIONS, "CREATE TABLE extra (a); CREATE TABLE cards (a);"])
    with pytest.raises(sqlite3.Error):
        Database(path)
    con = sqlite3.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(dbmod.MIGRATIONS) - 1
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'extra'").fetchone()
    con.close()
    assert (tmp_path / "x.v2.bak").exists()


def test_deleted_email_is_skipped(db, mail):
    from card_bills.mail import MessageGone
    mail.add("m1", "2026-12-02", make_email(BANK, "Statement", BODY))
    mail.add("m2", "2026-12-02", make_email(BANK, "Statement", BODY))
    real = mail.fetch

    def fetch(id):
        if id == "m1":
            raise MessageGone(id)
        return real(id)
    mail.fetch = fetch
    assert sync(db, mail, ScriptedModel({"Statement": bill()})).results == {"m1": "gone", "m2": "bill"}


def test_since_checks_older_emails_but_none_twice(db, mail):
    from datetime import date
    model = ScriptedModel({"Statement": bill(), "Old": bill(due="2026-10-20"), "Older": bill(due="2026-09-20")})
    for id, day, subject in (("m0", "2026-09-02", "Older"), ("m1", "2026-10-02", "Old"), ("m2", "2026-12-02", "Statement")):
        mail.add(id, day, make_email(BANK, subject, BODY))
    db.set("mail_cursor", "2")  # as if only the newest had not been seen
    assert sync(db, mail, model).results == {"m2": "bill"}
    assert sync(db, mail, model, since=date(2026, 10, 1)).results == {"m1": "bill"}


def test_short_and_long_forms_are_one_card(db, mail):
    body = BODY + " XX34"
    mail.add("m1", "2026-12-02", make_email(BANK, "Short", body))
    mail.add("m2", "2026-12-18", make_email(BANK, "Long", body))
    assert sync(db, mail, ScriptedModel({"Short": bill(last4="34"), "Long": bill()})).results == {"m1": "bill", "m2": "repeat"}
    assert [c["last4"] for c in db.all("SELECT last4 FROM cards")] == ["1234"]


def test_short_form_is_not_guessed_between_two_cards(db):
    a, b = db.card("x.example", "1234"), db.card("x.example", "5634")
    assert db.card("x.example", "34") not in (a, b)


def test_pdf_is_read_when_only_the_card_number_is_missing(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY.replace("Card ending 1234. ", ""), pdf=make_pdf("Card 4000XXXX1234 total 999.00")))
    sync(db, mail, ScriptedModel({"A": bill(last4=None), "pdf": bill(total="999.00")}))
    assert [b["total_due"] for b in bills(db)] == [50000] and db.one("SELECT last4 FROM cards")["last4"] == "1234"
    assert open_reasons(db) == {"new_sender"}


def test_locked_pdf_is_no_question_when_the_email_has_the_amount(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY, pdf=make_pdf("x", "pw")))
    sync(db, mail, ScriptedModel({"A": bill(last4=None)}))
    assert open_reasons(db) == {"new_sender"}


def test_second_unnumbered_card_with_the_same_due_date_is_pointed_out(db, mail):
    for i, total in enumerate(("500.00", "50.00")):
        mail.add(f"m{i}", "2026-12-02", make_email(BANK, f"S{i}", BODY))
    sync(db, mail, ScriptedModel({"S0": bill(last4=None), "S1": bill(last4=None, total="50.00")}))
    assert "other_amount" in open_reasons(db)


def test_reading_again_moves_the_bill_and_keeps_what_the_user_did(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY.replace("1234", "XX34")))
    sync(db, mail, ScriptedModel({"A": bill(last4=None)}))
    db.con.execute("UPDATE bills SET marked_paid_at = 'now'")
    db.con.execute("UPDATE cards SET nickname = 'Mine'")
    db.read_again("m1")
    assert sync(db, mail, ScriptedModel({"A": bill(last4="34")})).new == []
    [b] = bills(db)
    [c] = db.all("SELECT * FROM cards")
    assert (b["marked_paid_at"], c["last4"], c["nickname"]) == ("now", "34", "Mine")


def test_removed_bill_raises_no_new_questions(db, mail):
    from card_bills.bills import dismiss
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY))
    model = ScriptedModel({"A": bill(total=None)})
    sync(db, mail, model)
    dismiss(db, bills(db)[0]["id"])
    db.con.execute("DELETE FROM review_items")
    db.read_again("m1")
    assert sync(db, mail, model).new == [] and open_reasons(db) == set()


def test_invented_total_does_not_hide_the_pdf(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", "Statement for card ending 1234 attached", pdf=make_pdf(BODY)))
    sync(db, mail, ScriptedModel({"A": bill(total="0", minimum=None, due=None), "pdf": bill()}))
    assert [b["total_due"] for b in bills(db)] == [50000] and open_reasons(db) == {"new_sender"}


def test_rejecting_a_sender_forgets_its_emails(db, mail):
    mail.add("m1", "2026-12-02", make_email(BANK, "A", BODY))
    sync(db, mail, ScriptedModel({"A": bill()}))
    db.decide_sender(db.one("SELECT domain FROM senders")["domain"], "rejected")
    assert bills(db) == [] and tuple(db.one("SELECT result, sender, subject FROM processed_emails")) == ("bill", None, None)
