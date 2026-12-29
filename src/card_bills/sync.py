"""One sync: find new bills, read them, check them, save them."""
import fcntl
from contextlib import contextmanager
from dataclasses import dataclass, field

from . import checks, evidence
from .db import now
from .mail import MessageGone, parse
from .model import Amount
from .pdf import read_pdf

MAX_TRIES = 3
MAX_CHARS = 12_000  # keeps the prompt inside the model's context


@dataclass
class NewBill:
    bill_id: int
    domain: str
    last4: str | None
    needs_review: bool


@dataclass
class Report:
    seen: int = 0
    new: list[NewBill] = field(default_factory=list)
    results: dict = field(default_factory=dict)  # message id -> result
    errors: list[str] = field(default_factory=list)  # error types only, never email content


class AlreadyRunning(Exception):
    pass


def is_running(lock_path):
    try:
        with only_one(lock_path):
            return False
    except AlreadyRunning:
        return True


@contextmanager
def only_one(lock_path):
    with open(lock_path, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise AlreadyRunning from e
        yield


def sync(db, source, model, pdf_passwords=lambda domain, last4: [], notify=lambda bill: None,
         progress=lambda done, total: None, since=None):
    """model needs is_likely_bill() and read(). ModelUnavailable stops the sync and keeps the cursor,
    so the same emails are tried again next time. since also checks every email from that day on."""
    report = Report()
    with only_one(db.path.with_suffix(".lock")):
        new_ids, cursor = source.changes(db.get("mail_cursor"))
        if since:
            new_ids = source.since(since) + new_ids
        waiting = [r["message_id"] for r in db.all("SELECT message_id FROM processed_emails WHERE result = 'retry'")]
        done = {r["message_id"] for r in db.all("SELECT message_id FROM processed_emails WHERE result != 'retry'")}
        todo = [i for i in dict.fromkeys(waiting + new_ids) if i not in done]
        for message_id in todo:
            progress(report.seen, len(todo))
            report.seen += 1
            try:
                result, bills = _one_email(db, source, model, message_id, pdf_passwords)
            except MessageGone:
                result, bills = _skip(db, message_id, "gone")
            except (ValueError, LookupError, ArithmeticError) as e:  # this email is the problem
                result, bills = _failed(db, message_id), []
                report.errors.append(type(e).__name__)
            report.results[message_id] = result
            for bill in bills:
                report.new.append(bill)
                notify(bill)
        _add_missing_evidence(db, source, pdf_passwords)
        db.set("mail_cursor", cursor)
        db.set("last_sync", now())
    return report


def _failed(db, message_id):
    with db.transaction():
        row = db.one("SELECT attempts FROM processed_emails WHERE message_id = ?", message_id)
        result = "failed" if row and row["attempts"] + 1 >= MAX_TRIES else "retry"
        db.record_email(message_id, result)
        if result == "failed":
            db.ask_user(message_id, None, "could_not_read")
    return result


def _skip(db, message_id, result):
    with db.transaction():
        db.record_email(message_id, result)
    return result, []


def _one_email(db, source, model, message_id, pdf_passwords):
    p = source.preview(message_id)
    if not model.is_likely_bill(p.sender, p.subject, p.snippet):
        return _skip(db, message_id, "not_bill")
    raw = source.fetch(message_id)
    mail = parse(raw.raw)
    if db.sender_state(mail.domain) == "rejected":
        return _skip(db, message_id, "rejected")
    if not mail.authentic:
        return _skip(db, message_id, "not_authentic")

    received = raw.received.isoformat()
    item = model.read(received, mail.sender, mail.subject, mail.text[:MAX_CHARS])
    if not item.is_bill:
        return _skip(db, message_id, "not_bill")
    text, pdf_problem = f"{mail.subject}\n{mail.text}", None
    sources = [("email", text)]
    if mail.pdfs:  # an amount or date that is not in the email must not stop us from reading the PDF
        checks.keep_only_found(item, text)
    enough = item.has_total and item.due_date
    if mail.pdfs and not (enough and item.card_last4):
        item, pdf_text, pdf_problem = _read_pdfs(model, mail, item, received, pdf_passwords)
        if pdf_text:
            sources.append(("PDF", pdf_text))
            text = f"{text}\n{pdf_text}"
        if enough:
            pdf_problem = None  # only the card number was wanted, and the bill is usable without it
    checks.drop_invented(item, text)
    reasons = checks.problems(item, text, raw.received) + ([pdf_problem] if pdf_problem else [])
    if db.sender_state(mail.domain) == "new":
        reasons.append("new_sender")
    with db.transaction():
        new = _save(db, message_id, mail, item, raw.received, reasons, sources)
        result = "bill" if new else "repeat"
        db.record_email(message_id, result, mail.sender, mail.subject)
    return result, new


def _open_pdf(data, passwords):
    for password in [*passwords, None]:
        status, content = read_pdf(data, password)
        if status != "locked":
            break
    return status, content


def _add_missing_evidence(db, source, pdf_passwords):
    """For bills saved before quotes existed. Fetches the email again, but does not need the model."""
    for b in db.all("SELECT b.id, b.source_id, c.domain, c.last4 FROM bills b JOIN cards c ON c.id = b.card_id "
                    "WHERE NOT EXISTS (SELECT 1 FROM evidence WHERE bill_id = b.id AND field = 'checked')"):
        try:
            mail = parse(source.fetch(b["source_id"]).raw)
            sources = [("email", f"{mail.subject}\n{mail.text}")]
            sources += [("PDF", _open_pdf(d, pdf_passwords(b["domain"], b["last4"]))[1]) for d in mail.pdfs]
        except (MessageGone, ValueError, LookupError):
            sources = []
        with db.transaction():
            evidence.record(db, b["id"], sources, finished=True)


def _read_pdfs(model, mail, item, received, pdf_passwords):
    problem = None
    for data in mail.pdfs:
        status, content = _open_pdf(data, pdf_passwords(mail.domain, item.card_last4))
        if status != "ok":
            problem = problem or f"pdf_{status}"
            continue
        got = model.read(received, mail.sender, mail.subject, content[:MAX_CHARS], "PDF statement")
        if not got.has_total:
            continue  # another document, such as terms and conditions
        got.is_bill = True  # already decided from the email
        if item.has_total:  # the email's own amounts come first
            got.amounts = item.amounts
        for k in ("card_last4", "statement_date", "due_date"):
            setattr(got, k, getattr(item, k) or getattr(got, k))
        return got, content, None
    return item, "", problem


def _save(db, message_id, mail, item, received, reasons, sources):
    """Save each currency as its own bill. Returns only the bills that are new."""
    card_id = db.card(mail.domain, item.card_last4)
    db.move_bills(message_id, card_id)
    # Reading an email again asks its questions afresh. Questions the user answered stay answered.
    db.con.execute("DELETE FROM review_items WHERE source_id = ? AND resolved_at IS NULL AND reason != 'new_sender'", (message_id,))
    new = []
    for a in item.amounts or [Amount(None, None, None)]:
        values = dict(currency=a.currency, total_due=checks.to_minor(a.total_due, a.currency),
                      minimum_due=checks.to_minor(a.minimum_due, a.currency),
                      statement_date=item.statement_date, due_date=item.due_date)
        known = db.find_bill(card_id, a.currency, item.due_date, received)
        if known:
            complete = known["total_due"] is not None and known["due_date"]
            db.fill_bill(known["id"], **values)
            bill_id = known["id"]
            # A repeat of a complete bill adds nothing, so it raises no questions either.
            ask = reasons if known["source_id"] == message_id else \
                [] if complete else [r for r in reasons if not r.startswith("missing")]
            if complete and not item.card_last4 and known["source_id"] != message_id and values["total_due"] not in (None, known["total_due"]):
                ask = ["other_amount"]  # without card numbers, this may be a second card
        else:
            bill_id = db.add_bill(card_id, message_id, received, **values)
            ask = reasons
            new.append(NewBill(bill_id, mail.domain, item.card_last4, bool(reasons)))
        for reason in ask:
            db.ask_user(message_id, bill_id, reason)
        evidence.record(db, bill_id, sources, finished=True)
        db.settle_reviews(bill_id)
    return new
