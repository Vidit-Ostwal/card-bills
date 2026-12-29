"""Commands. Only `bills` prints private details; the others print counts, so their output is safe to share."""
import argparse
import os
import socket
import sys
import tempfile
import threading
import webbrowser
from collections import Counter
from datetime import date
from pathlib import Path

from . import background, gmail, secret_store
from .checks import from_minor
from .db import Database
from .mail import MailUnavailable
from .model import LocalModel, ModelUnavailable
from .sync import AlreadyRunning, sync

DATA = Path.home() / "Library/Application Support/card-bills"
MODEL_NAME = "Qwen3.5-4B-Q4_K_M.gguf"
_places = [DATA / "models" / MODEL_NAME, Path(__file__).parents[2] / "models" / MODEL_NAME]  # installed, then project folder
MODEL = Path(os.environ.get("CARD_BILLS_MODEL") or next((p for p in _places if p.exists()), _places[0]))


def pdf_password(domain, last4):
    return secret_store.get(f"pdf:{domain}:{last4 or ''}")


def run_sync(db, since=None, progress=lambda done, total: None):
    with LocalModel(MODEL) as model:
        report = sync(db, gmail.GmailSource(), model, pdf_password, progress=progress, since=since)
    db.set("gmail_disconnected", None)
    db.set("last_problem", None)
    return report


def sync_and_print(since=None):
    """Prints counts only."""
    db = Database(DATA / "bills.db")
    tty = sys.stderr.isatty()

    def progress(done, total):
        if tty or done % 25 == 0:
            print(f"checking email {done + 1} of {total}", end="\r" if tty else "\n", file=sys.stderr, flush=True)
    try:
        r = run_sync(db, since, progress)
        print(f"Emails checked: {r.seen}")
        for name, n in Counter(r.results.values()).most_common():
            print(f"  {name}: {n}")
        print(f"New bills: {len(r.new)}")
        reasons = db.all("SELECT reason, count(*) n FROM review_items WHERE resolved_at IS NULL GROUP BY reason ORDER BY n DESC")
        print("Questions for you: " + (", ".join(f"{x['reason']} {x['n']}" for x in reasons) or "none"))
        if r.errors:
            print("Errors: " + ", ".join(f"{k} {v}" for k, v in Counter(r.errors).items()))
    except gmail.Disconnected:
        db.set("gmail_disconnected", "1")
        raise
    finally:
        db.close()


def sync_in_background(db, run=run_sync, notify=background.notify):
    """Quiet: speaks only through notifications. Problems are kept as a type name, never as email content."""
    try:
        report = run(db)
    except AlreadyRunning:
        return
    except gmail.Disconnected:
        if not db.get("gmail_disconnected"):  # say it once, not every 15 minutes
            notify("Gmail is disconnected", "Card Bills cannot see new bills until you connect it again.")
        db.set("gmail_disconnected", "1")
        return
    except Exception as e:  # offline or no model: the next check tries again
        db.set("last_problem", type(e).__name__)
        return
    names = []
    for b in report.new:
        row = db.one("SELECT c.nickname, c.domain FROM bills b JOIN cards c ON c.id = b.card_id WHERE b.id = ?", b.bill_id)
        names.append(row["nickname"] or row["domain"])
    if names:
        notify(*background.bill_message(names))


class NoSecrets:
    """Sample mode must never touch the real keychain."""
    def get(self, name): return None
    def put(self, name, value): pass
    def delete(self, name): pass


def open_page(sample, port, browser):
    import uvicorn

    from .sample import fill
    from .web import create_app
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as s:
        path = Path(tmp) / "sample.db" if sample else DATA / "bills.db"
        db = Database(path)
        if sample:
            fill(db)
        db.close()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        port = s.getsockname()[1]
        app = create_app(path, port, NoSecrets() if sample else secret_store, sample)
        url = f"http://127.0.0.1:{port}/"
        print(f"Card Bills is at {url}\nPress Control-C to stop.", flush=True)
        if browser:
            threading.Timer(0.8, webbrowser.open, [url]).start()
        uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, server_header=False)).run(sockets=[s])


def show_bills():
    db = Database(DATA / "bills.db")
    rows = db.all("SELECT b.*, c.domain, c.last4, (SELECT group_concat(reason, ', ') FROM review_items r WHERE r.bill_id = b.id "
                  "AND resolved_at IS NULL) AS ask FROM bills b JOIN cards c ON c.id = b.card_id "
                  "ORDER BY coalesce(b.statement_date, b.received_on) DESC")
    db.close()

    def money(v, currency):
        return "?" if v is None else f"{currency} {from_minor(v, currency):,}"
    for b in rows:
        print(f"{b['received_on']}  {b['domain']} {b['last4'] or '????'}  total {money(b['total_due'], b['currency'])}  "
              f"minimum {money(b['minimum_due'], b['currency'])}  due {b['due_date'] or '?'}" + (f"  [{b['ask']}]" if b["ask"] else ""))
    print(f"{len(rows)} bills")


def main():
    ap = argparse.ArgumentParser(prog="card-bills")
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("gmail-connect", help="sign in to Gmail with read-only access")
    c.add_argument("client_file", help="the JSON file downloaded from Google")
    sub.add_parser("gmail-check", help="test the saved Gmail login")
    y = sub.add_parser("sync", help="look for new bills; prints counts only")
    y.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="also check every email from this day on")
    sub.add_parser("bills", help="list your bills (private)")
    y.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    w = sub.add_parser("auto", help="check for new bills every 15 minutes")
    w.add_argument("state", choices=["on", "off", "status"])
    o = sub.add_parser("open", help="open the web page")
    o.add_argument("--sample", action="store_true", help="use made-up bills")
    o.add_argument("--port", type=int, default=8377)
    o.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    try:
        if a.command == "sync":
            if a.background:
                db = Database(DATA / "bills.db")
                try:
                    return sync_in_background(db)
                finally:
                    db.close()
            return sync_and_print(a.since)
        if a.command == "auto":
            if a.state == "on":
                background.turn_on(MODEL)
            elif a.state == "off":
                background.turn_off()
            print("Automatic checks are " + ("on, every 15 minutes." if background.is_on() else "off."))
            return
        if a.command == "open":
            return open_page(a.sample, a.port, not a.no_browser)
        if a.command == "bills":
            return show_bills()
        if a.command == "gmail-connect":
            gmail.connect(a.client_file)
            print("Signed in. The login is saved in your keychain.")
        count, readable = gmail.check()
    except AlreadyRunning:
        sys.exit("Another check is already running.")
    except (gmail.Disconnected, MailUnavailable, ModelUnavailable, background.CannotSchedule, RuntimeError, ValueError, OSError) as e:
        sys.exit(f"Not working: {e}")
    print(f"Gmail works. Emails mentioning a credit card in the last 90 days: {count}{'+' if count == 500 else ''}")
    print("Opening a full email: " + ("works" if readable else "not tested, nothing found" if not count else "FAILED"))


if __name__ == "__main__":
    main()
