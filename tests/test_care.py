import hashlib
import subprocess
import threading
import time
import uuid

import pytest

from card_bills import background, care, gmail, secret_store
from card_bills.db import Database
from card_bills.setup import MODEL, File
from card_bills.sync import only_one


@pytest.fixture
def healthy(tmp_path, monkeypatch):
    """A complete install in a temporary folder. Nothing here reaches the real app."""
    model = b"model"
    monkeypatch.delenv("CARD_BILLS_MODEL", raising=False)
    monkeypatch.setattr(care, "MODEL", File(MODEL.name, "", hashlib.sha256(model).hexdigest(), len(model)))
    monkeypatch.setattr(care, "mac_problems", lambda data, free: ([], []))
    monkeypatch.setattr(care, "engine_path", lambda data: "/usr/bin/true")
    monkeypatch.setattr(gmail, "check", lambda: (1, True))
    monkeypatch.setattr(background, "is_on", lambda: False)
    data = tmp_path / "data"
    (data / "models").mkdir(parents=True)
    (data / "models" / MODEL.name).write_bytes(model)
    Database(data / "bills.db").close()
    return data


def run(data):
    lines = []
    return care.doctor(data, lines.append), "\n".join(lines)


def test_healthy(healthy):
    problems, text = run(healthy)
    assert problems == 0 and "Everything works." in text and "PROBLEM" not in text


def test_each_problem_is_found_with_a_fix(healthy, monkeypatch):
    def fail(e):
        def check():
            raise e
        return check
    monkeypatch.setattr(care, "engine_path", lambda data: "/usr/bin/false")
    (healthy / "models" / MODEL.name).write_bytes(b"wrong")
    monkeypatch.setattr(gmail, "check", fail(gmail.Disconnected("private")))
    problems, text = run(healthy)
    assert problems == 3 and "does not start" in text and "damaged" in text and "not connected" in text and "private" not in text


def test_errors_never_show_their_message(healthy, monkeypatch):
    def boom(*a, **k):
        raise ValueError("someone@mail.example owes 500")
    monkeypatch.setattr(gmail, "check", boom)
    monkeypatch.setattr(background, "is_on", boom)
    problems, text = run(healthy)
    assert problems == 2 and "owes" not in text and "@" not in text


def test_doctor_does_not_change_the_database(healthy):
    import sqlite3
    con = sqlite3.connect(healthy / "bills.db")
    con.execute("PRAGMA user_version = 1")
    con.close()
    run(healthy)
    con = sqlite3.connect(healthy / "bills.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    con.close()


def test_damaged_database(healthy):
    for p in care.database_files(healthy):
        p.unlink()
    (healthy / "bills.db").write_bytes(b"not a database" * 1000)
    assert run(healthy)[0] == 1


def test_running_check_blocks_update_and_uninstall(tmp_path):
    with only_one(tmp_path / "bills.lock"), pytest.raises(care.CannotDo, match="being checked"), care.app_stopped(tmp_path):
        pass


def test_open_page_is_asked_to_close(tmp_path):
    opened = threading.Event()

    def page():
        with care.page_open(tmp_path) as asked_to_stop:
            opened.set()
            while not asked_to_stop():
                time.sleep(0.05)
    t = threading.Thread(target=page)
    t.start()
    opened.wait(5)
    with care.app_stopped(tmp_path):
        with pytest.raises(care.CannotDo), care.page_open(tmp_path):
            pass
    t.join(5)
    assert not t.is_alive() and not (tmp_path / "page.stop").exists()


def test_page_that_will_not_close_stops_the_update(tmp_path):
    with care.page_open(tmp_path), pytest.raises(care.CannotDo, match="still open"), care.app_stopped(tmp_path, wait=0.5):
        pass


@pytest.fixture
def installed(healthy, monkeypatch):
    done = []
    monkeypatch.setattr(care, "_uv", lambda data: lambda *a: done.append(a))
    monkeypatch.setattr(background, "turn_off", lambda: done.append("schedule off"))
    monkeypatch.setattr(background, "remove_app", lambda: done.append("app"))
    monkeypatch.setattr(secret_store, "delete_all", lambda: done.append("secrets"))
    (healthy / "engine/x").mkdir(parents=True)
    (healthy / "bills.before.bak").touch()
    return healthy, done


@pytest.mark.parametrize("answer", ["", "y", "yes", "no"])
def test_uninstall_needs_the_word(installed, answer):
    data, done = installed
    care.uninstall(data=data, out=lambda t: None, ask=lambda q: answer)
    assert done == [] and (data / "bills.db").exists()


def test_uninstall_removes_everything_it_made(installed):
    data, done = installed
    care.uninstall(data=data, out=lambda t: None, ask=lambda q: "uninstall")
    assert not data.exists() and done == ["schedule off", "app", "secrets", ("uninstall", "card-bills")]


def test_uninstall_leaves_files_it_did_not_make(installed):
    data, _ = installed
    (data / "models/other.gguf").touch()
    (data / "notes.txt").touch()
    care.uninstall(data=data, out=lambda t: None, ask=lambda q: "uninstall")
    assert sorted(p.name for p in data.rglob("*")) == ["models", "notes.txt", "other.gguf"]


def test_uninstall_can_keep_the_bills(installed):
    data, done = installed
    care.uninstall(True, data, lambda t: None, lambda q: "uninstall")
    assert "secrets" not in done and sorted(p.name for p in data.iterdir()) == ["bills.before.bak", "bills.db"]


def test_only_our_app_is_removed(tmp_path):
    background.make_app("/x/card-bills", tmp_path)
    background.remove_app(tmp_path)
    assert not (tmp_path / "Card Bills.app").exists()
    other = tmp_path / "Card Bills.app/Contents"
    other.mkdir(parents=True)
    (other / "Info.plist").write_text("<plist><dict/></plist>")
    background.remove_app(tmp_path)
    assert other.exists()


def test_all_secrets_are_deleted(monkeypatch):
    monkeypatch.setattr(secret_store, "SERVICE", f"card-bills-test-{uuid.uuid4()}")
    for name in ("a", "b"):
        secret_store.put(name, "x")
    secret_store.delete_all()
    assert secret_store.get("a") is None and secret_store.get("b") is None
    assert subprocess.run(["/usr/bin/security", "find-generic-password", "-s", secret_store.SERVICE], capture_output=True).returncode
