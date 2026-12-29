"""The local web page. It answers only this computer and loads nothing from the internet."""
import secrets
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from .. import bills as B
from ..checks import from_minor, to_minor
from ..background import CannotSchedule
from ..db import Database
from ..sync import is_running

HERE = Path(__file__).parent
QUESTIONS = {
    "other_amount": "Another email shows a different amount for the same due date. You may have two cards from this bank.",
    "missing_total": "The total due is missing.",
    "missing_due_date": "The due date is missing.",
    "total_due_not_in_text": "The total due could not be confirmed in the email.",
    "minimum_due_not_in_text": "The minimum due could not be confirmed in the email.",
    "minimum_above_total": "The minimum due is higher than the total due.",
    "due_date_not_in_text": "The due date could not be confirmed in the email.",
    "due_date_unlikely": "The due date is far from the day the email arrived.",
    "pdf_locked": "The details are in a locked PDF.",
    "pdf_unreadable": "The PDF could not be read. It may be a scan.",
}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
}


def day(d):
    return f"{d.day} {d:%B}" if d else None


def month_name(m):
    return f"{date.fromisoformat(m + '-01'):%B %Y}"


def when(days):
    if days is None:
        return "No due date"
    if days < 0:
        return f"Date passed {-days} day{'s' * (days != -1)} ago"
    return ["Due today", "Due tomorrow"][days] if days < 2 else f"Due in {days} days"


class LocalOnly:
    """Refuses requests meant for another host, and changes that did not come from our own page."""

    def __init__(self, app, port):
        self.app = app
        self.last_used = time.monotonic()
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = h.get("host", "")
        allowed = host in self.hosts and (scope["method"] in ("GET", "HEAD") or h.get("origin") == f"http://{host}")
        if not allowed:
            return await PlainTextResponse("Not allowed", 403)(scope, receive, send)

        self.last_used = time.monotonic()

        async def with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)
        await self.app(scope, receive, with_headers)


class NoSecrets:
    """Sample mode must never touch the real keychain."""
    def get(self, name): return None
    def put(self, name, value): pass
    def delete(self, name): pass


class Mode:
    """Real bills, or a throwaway database of made-up ones."""

    def __init__(self, path, secret_store):
        self.real = path, secret_store
        self.path, self.secrets, self.sample, self.folder = path, secret_store, False, None

    def switch(self, sample):
        if sample and not self.sample:
            from ..sample import fill
            self.folder = tempfile.TemporaryDirectory()
            self.path, self.secrets = Path(self.folder.name) / "sample.db", NoSecrets()
            db = Database(self.path)
            fill(db)
            db.close()
        elif not sample and self.sample:
            self.path, self.secrets = self.real
            self.folder.cleanup()
        self.sample = sample


def create_app(db_path, port, secret_store, sample=False, today=date.today, setup=None):
    mode = Mode(db_path, secret_store)
    mode.switch(sample)
    templates = Jinja2Templates(HERE / "templates")
    templates.env.globals.update(money=B.money, day=day, month_name=month_name, when=when, QUESTIONS=QUESTIONS)
    token = secrets.token_urlsafe(24)

    def page(handler):
        """Runs a handler in a thread with its own database connection. POST handlers return where to go next."""
        async def endpoint(request):
            form = {}
            if request.method == "POST":
                form = dict(await request.form())
                if not secrets.compare_digest(str(form.get("token", "")), token):
                    return PlainTextResponse("This page is out of date. Go back, reload it and try again.", 403)

            def work():
                db = Database(mode.path)
                try:
                    out = handler(request, db, form) if request.method == "POST" else handler(request, db)
                    if isinstance(out, tuple):
                        name, context, *status = out
                        open_count = db.one("SELECT (SELECT count(DISTINCT c.domain) FROM review_items r JOIN bills b ON b.id = r.bill_id "
                                            "JOIN cards c ON c.id = b.card_id WHERE r.reason = 'new_sender' AND r.resolved_at IS NULL) + "
                                            "(SELECT count(DISTINCT coalesce(bill_id, source_id)) FROM review_items "
                                            "WHERE reason != 'new_sender' AND resolved_at IS NULL) AS n")["n"]
                        context |= {"token": token, "open_count": open_count, "today": today(), "warning": warning(db), "sample": mode.sample}
                        return templates.TemplateResponse(request, name, context, status_code=status[0] if status else 200)
                    return out
                finally:
                    db.close()
            return await run_in_threadpool(work)
        return endpoint

    def warning(db):
        if mode.sample:
            return None
        if is_running(db.path.with_suffix(".lock")):
            return f"Checking email {db.get('progress') or 'now'}. Reload the page to see new bills."
        if db.get("gmail_disconnected"):
            return "Gmail is disconnected, so new bills will not appear. Open setup from Settings to connect it again."
        last = db.get("last_sync")
        if not last:
            return "Your email has not been fully checked yet, so bills may be missing."
        if datetime.now(timezone.utc) - datetime.fromisoformat(last) > timedelta(hours=24):
            return f"Your email was last checked on {day(datetime.fromisoformat(last).astimezone().date())}. Newer bills may be missing."
        return None

    def go(url):
        return RedirectResponse(url, 303)

    def missing():
        return "message.html", {"title": "Bill not found", "text": "It may have been removed."}, 404

    def find(db, bill_id):
        return next((b for b in B.load(db) if b.id == bill_id), None)

    # ---------- pages ----------
    def home(request, db):
        months = [b.month for b in B.load(db)]
        if setup and not mode.sample and not months and not (setup.files_ready() and setup.gmail_ready() and db.get("last_sync")):
            return go("/setup")
        return go(f"/month/{max(months, default=today().isoformat()[:7])}")

    def month(request, db):
        m = request.path_params["month"]
        try:
            date.fromisoformat(m + "-01")
        except ValueError:
            return "message.html", {"title": "Month not found", "text": "Choose a month from the main page."}, 404
        every = B.load(db)
        here = [b for b in every if b.month == m]
        months = sorted({b.month for b in every} | {m})
        i = months.index(m)
        due = B.to_pay(every)
        nxt = next((b for b in due if b.due_date and b.due_date >= today()), None)
        return "month.html", {
            "month": m, "previous": months[i - 1] if i else None, "following": months[i + 1] if i + 1 < len(months) else None,
            "unpaid": sorted((b for b in here if not b.paid), key=B.by_due), "paid": sorted((b for b in here if b.paid), key=B.by_due),
            "due_count": len(due), "totals": B.totals(due), "unknown": sum(b.total_due is None for b in due), "next": nxt, "any": bool(every)}

    def bill(request, db, error=None, values=None):
        b = find(db, request.path_params["id"])
        if not b:
            return missing()
        shown = values or {
            "currency": b.currency or "INR", "due_date": b.due_date.isoformat() if b.due_date else "",
            **{k: "" if getattr(b, k) is None else str(from_minor(getattr(b, k), b.currency)) for k in ("total_due", "minimum_due")}}
        fixed = {r["field"] for r in db.all("SELECT field FROM corrections WHERE bill_id = ?", b.id)}
        proof = []
        saved = {r["field"]: r for r in db.all("SELECT * FROM evidence WHERE bill_id = ?", b.id)}
        for field, label, value in (("total_due", "Total due", B.money(b.total_due, b.currency)), ("minimum_due", "Minimum due", B.money(b.minimum_due, b.currency)),
                                    ("due_date", "Due date", day(b.due_date)), ("card", "Card", b.last4 or None)):
            if value and field in fixed:
                proof.append({"label": label, "value": value, "note": "You entered this."})
            elif value and field in saved:
                before, _, after = saved[field]["quote"].partition(saved[field]["written"])
                proof.append({"label": label, "value": value, "source": saved[field]["source"], "before": before, "written": saved[field]["written"], "after": after})
            elif value and "checked" in saved:
                proof.append({"label": label, "value": value, "note": "This was not found in the email. Please check it."})
        return "bill.html", {"b": b, "proof": proof, "values": shown, "error": error}, 422 if error else 200

    def review(request, db):
        every = B.load(db)
        senders = {}
        for b in every:
            if "new_sender" in b.questions:
                senders.setdefault(b.domain, []).append(b)
        lost = db.all("SELECT DISTINCT source_id FROM review_items WHERE bill_id IS NULL AND resolved_at IS NULL")
        return "review.html", {"senders": sorted(senders.items()), "lost": [r["source_id"] for r in lost],
                               "bills": [b for b in every if set(b.questions) - {"new_sender"}]}

    def settings(request, db, error=None):
        last = db.get("last_sync")
        return "settings.html", {
            "error": error, "auto": setup.is_on() if setup and not mode.sample else None, "last": datetime.fromisoformat(last).astimezone().strftime("%-d %B, %H:%M") if last else None,
            "cards": db.all("SELECT c.* FROM cards c ORDER BY c.domain, c.last4"),
            "senders": db.all("SELECT * FROM senders ORDER BY domain")}, 422 if error else 200

    # ---------- changes ----------
    def paid(request, db, form):
        b = find(db, request.path_params["id"])
        if not b:
            return missing()
        B.set_paid(db, [b.id], form.get("paid") == "1")
        return go(f"/bill/{b.id}" if form.get("back") == "bill" else f"/month/{b.month}")

    def month_paid(request, db, form):
        m = request.path_params["month"]
        ids = {int(i) for i in str(form.get("ids", "")).split(",") if i.isdigit()}  # only the bills that were on screen
        B.set_paid(db, [b.id for b in B.load(db) if b.month == m and b.id in ids], True)
        return go(f"/month/{m}")

    def fix(request, db, form):
        b = find(db, request.path_params["id"])
        if not b:
            return missing()
        text = {k: str(form.get(k, "")).strip() for k in ("currency", "total_due", "minimum_due", "due_date")}
        currency = text["currency"].upper()
        try:
            if len(currency) != 3 or not (currency.isascii() and currency.isalpha()):
                raise ValueError("Use a three-letter currency code, such as INR.")
            values = {"currency": currency}
            for k, label in (("total_due", "total due"), ("minimum_due", "minimum due")):
                try:
                    number = Decimal(text[k].replace(",", "")) if text[k] else None
                    if number is not None and (not number.is_finite() or abs(number) >= 10**12):
                        raise ValueError
                    values[k] = None if number is None else str(to_minor(str(number), currency))
                except (InvalidOperation, ValueError):
                    raise ValueError(f"Write the {label} as a number, such as 12500.00.") from None
            if values["total_due"] is None:
                raise ValueError("Enter the total due.")
            try:
                values["due_date"] = date.fromisoformat(text["due_date"]).isoformat()
            except ValueError:
                raise ValueError("Enter the due date.") from None
        except ValueError as e:
            return bill(request, db, str(e), text)
        B.correct(db, b.id, values)
        return go(f"/month/{b.month}")

    def dismiss(request, db, form):
        b = find(db, request.path_params["id"])
        if not b:
            return missing()
        B.dismiss(db, b.id)
        return go(f"/month/{b.month}")

    def sender(request, db, form):
        if form.get("state") in ("confirmed", "rejected"):
            db.decide_sender(str(form.get("domain", "")), form["state"])
        return go("/settings" if form.get("back") == "settings" else "/review")

    def password(request, db, form):
        b = find(db, request.path_params["id"])
        if not b:
            return missing()
        if not form.get("password"):
            return bill(request, db, "Enter the PDF password.")
        for name in (f"pdf:{b.domain}:{b.last4}", f"pdf:{b.domain}"):
            mode.secrets.put(name, str(form["password"]))
        for r in db.all("SELECT DISTINCT r.source_id FROM review_items r JOIN bills b ON b.id = r.bill_id WHERE b.card_id = ? "
                        "AND r.reason = 'pdf_locked' AND r.resolved_at IS NULL", b.card_id):
            db.read_again(r["source_id"])
        return "message.html", {"title": "Password saved", "text": "It is in your keychain. The PDF will be read at the next email check."}

    def skip_email(request, db, form):
        db.con.execute("UPDATE review_items SET resolved_at = datetime('now') WHERE bill_id IS NULL AND source_id = ?",
                       (str(form.get("source_id", "")),))
        return go("/review")

    def nickname(request, db, form):
        name = str(form.get("nickname", "")).strip()[:40]
        db.con.execute("UPDATE cards SET nickname = ? WHERE id = ?", (name or None, request.path_params["id"]))
        return go("/settings")

    def erase(request, db, form):
        if str(form.get("confirm", "")).strip().lower() != "delete":
            return settings(request, db, "Type delete to confirm. Nothing was deleted.")
        if setup and not mode.sample:
            setup.turn_off()
        erase_everything(db, mode.secrets)
        return "message.html", {"title": "Everything was deleted", "text": "Your bills, saved passwords and Gmail login are gone from this computer."}

    # ---------- setup ----------
    def setup_page(request, db, start_error=None):
        if not setup or mode.sample:
            return go("/")
        stop, warn = setup.problems()
        running = is_running(db.path.with_suffix(".lock"))
        busy = setup.downloading or setup.connecting or running
        return "setup.html", {
            "setup_page": True, "s": setup, "stop": stop, "warn": warn, "files": setup.files_ready(), "gmail": setup.gmail_ready(),
            "has_login": setup.has_login(), "on": setup.is_on(), "running": running, "progress": db.get("progress"),
            "last": db.get("last_sync"), "start_error": start_error, "refresh": 3 if busy else None}, 422 if start_error else 200

    def setup_download(request, db, form):
        if not setup.problems()[0]:
            setup.start_download()
        return go("/setup")

    def setup_gmail(request, db, form):
        upload = form.get("client")
        setup.connect_gmail(upload.file.read(20_000) if hasattr(upload, "file") else b"")  # read in memory, never saved
        return go("/setup")

    def setup_gmail_test(request, db, form):
        setup.connect_gmail(None)
        return go("/setup")

    def setup_start(request, db, form):
        if not (setup.files_ready() and setup.gmail_ready()):
            return setup_page(request, db, "Finish the steps above first.")
        if form.get("every"):
            db.set("check_since", (today() - timedelta(days=90)).isoformat())
        try:
            setup.turn_on()
        except CannotSchedule as e:
            return setup_page(request, db, f"Automatic checks could not start: {e}.")
        time.sleep(1.5)  # long enough for the first check to show up on the page
        return go("/setup")

    def auto(request, db, form):
        try:
            setup.turn_on() if form.get("on") == "1" else setup.turn_off()
        except CannotSchedule as e:
            return settings(request, db, f"Automatic checks could not start: {e}.")
        return go("/settings")

    def sample_mode(request, db, form):
        mode.switch(form.get("on") == "1")
        return go("/")

    real_only = [
        Route("/setup/download", page(setup_download), methods=["POST"]), Route("/setup/gmail", page(setup_gmail), methods=["POST"]),
        Route("/setup/gmail-test", page(setup_gmail_test), methods=["POST"]), Route("/setup/start", page(setup_start), methods=["POST"]),
        Route("/auto", page(auto), methods=["POST"])] if setup else []
    app = Starlette(routes=[
        *real_only, Route("/setup", page(setup_page)), Route("/sample", page(sample_mode), methods=["POST"]),
        Route("/", page(home)), Route("/month/{month}", page(month)), Route("/bill/{id:int}", page(bill)),
        Route("/review", page(review)), Route("/settings", page(settings)),
        Route("/month/{month}/paid", page(month_paid), methods=["POST"]),
        Route("/bill/{id:int}/paid", page(paid), methods=["POST"]), Route("/bill/{id:int}/fix", page(fix), methods=["POST"]),
        Route("/bill/{id:int}/dismiss", page(dismiss), methods=["POST"]), Route("/bill/{id:int}/password", page(password), methods=["POST"]),
        Route("/sender", page(sender), methods=["POST"]), Route("/skip-email", page(skip_email), methods=["POST"]),
        Route("/card/{id:int}", page(nickname), methods=["POST"]), Route("/erase", page(erase), methods=["POST"]),
        Mount("/static", StaticFiles(directory=HERE / "static")),
    ])
    return LocalOnly(app, port)


def erase_everything(db, secret_store):
    for r in db.all("SELECT domain, last4 FROM cards"):
        secret_store.delete(f"pdf:{r['domain']}:{r['last4']}")
        secret_store.delete(f"pdf:{r['domain']}")
    secret_store.delete("gmail-token")
    if hasattr(secret_store, "delete_all"):  # the real keychain
        secret_store.delete_all()
    with db.transaction():
        for table in ("evidence", "review_items", "corrections", "bills", "cards", "senders", "processed_emails", "settings"):
            db.con.execute(f"DELETE FROM {table}")
    db.con.execute("VACUUM")
    db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for backup in db.path.parent.glob(f"{db.path.stem}.*.bak"):
        backup.unlink()
