"""The local web page. It answers only this computer and loads nothing from the internet."""
import secrets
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
from ..db import Database

HERE = Path(__file__).parent
QUESTIONS = {
    "missing_card": "The email does not give the card number.",
    "card_not_in_text": "The card number could not be confirmed in the email.",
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
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = h.get("host", "")
        allowed = host in self.hosts and (scope["method"] in ("GET", "HEAD") or h.get("origin") == f"http://{host}")
        if not allowed:
            return await PlainTextResponse("Not allowed", 403)(scope, receive, send)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)
        await self.app(scope, receive, with_headers)


def create_app(db_path, port, secret_store, sample=False, today=date.today):
    templates = Jinja2Templates(HERE / "templates")
    templates.env.globals.update(money=B.money, day=day, month_name=month_name, when=when, QUESTIONS=QUESTIONS, sample=sample)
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
                db = Database(db_path)
                try:
                    out = handler(request, db, form) if request.method == "POST" else handler(request, db)
                    if isinstance(out, tuple):
                        name, context, *status = out
                        open_count = db.one("SELECT (SELECT count(DISTINCT c.domain) FROM review_items r JOIN bills b ON b.id = r.bill_id "
                                            "JOIN cards c ON c.id = b.card_id WHERE r.reason = 'new_sender' AND r.resolved_at IS NULL) + "
                                            "(SELECT count(DISTINCT coalesce(bill_id, source_id)) FROM review_items "
                                            "WHERE reason != 'new_sender' AND resolved_at IS NULL) AS n")["n"]
                        context |= {"token": token, "open_count": open_count, "today": today(), "warning": warning(db)}
                        return templates.TemplateResponse(request, name, context, status_code=status[0] if status else 200)
                    return out
                finally:
                    db.close()
            return await run_in_threadpool(work)
        return endpoint

    def warning(db):
        if sample:
            return None
        if db.get("gmail_disconnected"):
            return "Gmail is disconnected, so new bills will not appear. Connect it again to continue."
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
        return "bill.html", {"b": b, "values": shown, "error": error}, 422 if error else 200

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
            "error": error, "last": datetime.fromisoformat(last).astimezone().strftime("%-d %B, %H:%M") if last else None,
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
        secret_store.put(f"pdf:{b.domain}:{b.last4}", str(form["password"]))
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
        erase_everything(db, secret_store)
        return "message.html", {"title": "Everything was deleted", "text": "Your bills, saved passwords and Gmail login are gone from this computer."}

    app = Starlette(routes=[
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
    secret_store.delete("gmail-token")
    with db.transaction():
        for table in ("review_items", "corrections", "bills", "cards", "senders", "processed_emails", "settings"):
            db.con.execute(f"DELETE FROM {table}")
    db.con.execute("VACUUM")
    db.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for backup in db.path.parent.glob(f"{db.path.stem}.v*.bak"):
        backup.unlink()
