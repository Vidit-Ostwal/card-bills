"""Commands. Only `bills` prints private details; the others print counts, so their output is safe to share."""
import argparse
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import Counter
from datetime import date
from importlib.metadata import version
from pathlib import Path

from . import background, care, gmail, secret_store
from .checks import from_minor
from .db import Database
from .mail import MailUnavailable
from .model import LocalModel, ModelUnavailable
from .setup import DATA, Setup, engine_path, model_path
from .sync import AlreadyRunning, sync


def pdf_passwords(domain, last4):
    """The card's own password first, then the last one that was saved for this sender."""
    found = [secret_store.get(f"pdf:{domain}:{last4 or ''}"), secret_store.get(f"pdf:{domain}")]
    return [p for p in dict.fromkeys(found) if p]


def run_sync(db, since=None, progress=lambda done, total: None):
    asked = db.get("check_since")  # set on the web page, and kept until a check has covered it
    since = since or (date.fromisoformat(asked) if asked else None)

    def show(done, total):
        db.set("progress", f"{done + 1} of {total}")
        progress(done, total)
    with LocalModel(model_path(), engine=engine_path()) as model:
        report = sync(db, gmail.GmailSource(), model, pdf_passwords, progress=show, since=since)
    if asked and db.get("check_since") == asked:
        db.set("check_since", None)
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


def already_open(port):
    """True if our page is already being served there."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/style.css", timeout=2) as r:
            return b"Card Bills" in r.read(200)
    except OSError:
        return False


def open_page(sample=False, port=8377, browser=True, start="/", idle_minutes=None):
    import uvicorn

    from .web import create_app
    url = f"http://127.0.0.1:{port}{start}"
    if not sample and already_open(port):
        print(f"Card Bills is already open at {url}")
        return webbrowser.open(url) if browser else None
    Database(DATA / "bills.db").close()  # create or update it before the first page
    with care.page_open(DATA) as asked_to_stop, socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:  # another program uses this port
            s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}{start}"
        setup = Setup(secret_store)
        app = create_app(DATA / "bills.db", port, secret_store, sample, setup=setup)
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, server_header=False))
        print(f"Card Bills is at {url}\nPress Control-C to stop.", flush=True)
        if browser:
            threading.Timer(0.8, webbrowser.open, [url]).start()

        def watch():
            def idle():
                return idle_minutes and time.monotonic() - app.last_used > idle_minutes * 60 and not (setup.downloading or setup.connecting)
            while not (asked_to_stop() or idle()):
                time.sleep(1)
            server.should_exit = True
        threading.Thread(target=watch, daemon=True).start()
        server.run(sockets=[s])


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
    ap.add_argument("--version", action="version", version=version("card-bills"))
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
    o.add_argument("--quit-when-idle", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("setup", help="set up Card Bills in the browser")
    sub.add_parser("doctor", help="find problems; prints nothing private")
    sub.add_parser("update", help="install the newest version")
    u = sub.add_parser("uninstall", help="remove Card Bills and its data")
    u.add_argument("--keep-data", action="store_true", help="keep your bills, PDF passwords and Gmail login")
    a = ap.parse_args()
    try:
        if a.command == "doctor":
            sys.exit(1 if care.doctor() else 0)
        if a.command == "update":
            sys.exit(care.update())
        if a.command == "uninstall":
            return care.uninstall(a.keep_data)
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
                background.turn_on(model_path(), engine_path())
            elif a.state == "off":
                background.turn_off()
            print("Automatic checks are " + ("on, every 15 minutes." if background.is_on() else "off."))
            return
        if a.command == "open":
            return open_page(a.sample, a.port, not a.no_browser, idle_minutes=30 if a.quit_when_idle else None)
        if a.command == "setup":
            app = background.make_app(Path(sys.argv[0]).absolute())
            print(f"Added {app.name} to your Applications folder. Open it any time to see your bills.")
            return open_page(start="/setup")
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
