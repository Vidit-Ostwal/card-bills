import plistlib
from pathlib import Path

import pytest

from card_bills import background, gmail
from card_bills.cli import sync_in_background
from card_bills.db import Database
from card_bills.mail import MailUnavailable
from card_bills.sync import AlreadyRunning, NewBill, Report


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "b.db")
    yield d
    d.close()


def run_with(db, outcome):
    told = []

    def run(db):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    sync_in_background(db, run, lambda *a: told.append(a))
    return told


def new_bills(db, *last4s):
    from datetime import date
    report = Report()
    for last4 in last4s:
        card = db.card("bank.example", last4)
        id = db.add_bill(card, last4, date(2026, 12, 2), currency="INR", total_due=987654, minimum_due=1, statement_date=None, due_date="2026-12-20")
        report.new.append(NewBill(id, "bank.example", last4, False))
    return report


def test_one_notification_without_the_amount(db):
    [(title, text)] = run_with(db, new_bills(db, "1234"))
    assert title == "New card bill" and "bank.example" in text and "9" not in text


def test_many_bills_make_one_summary(db):
    assert run_with(db, new_bills(db, "1", "2", "3", "4", "5")) == [("5 new card bills", "Open Card Bills to see them.")]


@pytest.mark.parametrize("outcome", [Report(), AlreadyRunning(), MailUnavailable("offline")])
def test_nothing_to_say(db, outcome):
    assert run_with(db, outcome) == []


def test_problem_is_kept_without_its_message(db):
    run_with(db, ValueError("Rs 500 private"))
    assert db.get("last_problem") == "ValueError"


def test_disconnected_is_said_once(db):
    assert len(run_with(db, gmail.Disconnected("x"))) == 1
    assert run_with(db, gmail.Disconnected("x")) == []


def test_job_is_a_valid_schedule():
    j = plistlib.loads(plistlib.dumps(background.job("/a/card-bills", "/opt/homebrew/bin/llama-server")))
    assert j["ProgramArguments"] == ["/a/card-bills", "sync", "--background"] and j["StartInterval"] == 900
    assert j["EnvironmentVariables"]["PATH"].startswith("/opt/homebrew/bin:")


def test_refuses_to_schedule_from_the_desktop(monkeypatch, tmp_path):
    monkeypatch.setattr(background, "PLIST", tmp_path / "x.plist")
    monkeypatch.setattr(background.shutil, "which", lambda n: "/opt/homebrew/bin/llama-server")
    monkeypatch.setattr(background.sys, "argv", [str(Path.home() / "Desktop/x/card-bills")])
    monkeypatch.setattr(background, "_launchctl", lambda *a: pytest.fail("must not reach launchctl"))
    model = tmp_path / "m"
    model.touch()
    with pytest.raises(background.CannotSchedule):
        background.turn_on(model)
