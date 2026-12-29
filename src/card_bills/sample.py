"""Made-up bills, dated around today, for trying the app before connecting Gmail."""
from datetime import date, timedelta
from decimal import Decimal

from . import evidence
from .checks import from_minor
from .db import now


def fill(db, today=None):
    today = today or date.today()

    def add(domain, last4, name, days, total, minimum, currency="INR", ago=0, paid=False, reasons=(), state="confirmed"):
        """days: from today to the due date. ago: how many billing months back."""
        card = db.card(domain, last4)
        db.con.execute("UPDATE cards SET nickname = ? WHERE id = ?", (name, card))
        db.con.execute("UPDATE senders SET state = ? WHERE domain = ?", (state, domain))
        due = today + timedelta(days=days - 30 * ago)
        arrived = due - timedelta(days=18)
        source = f"sample-{domain}-{last4}-{ago}-{currency}"
        db.record_email(source, "bill", f"<bills@{domain}>", f"Your {name or 'credit card'} statement is ready")
        bill = db.add_bill(card, source, arrived, currency=currency if total else None, total_due=total, minimum_due=minimum,
                           statement_date=(arrived - timedelta(days=1)).isoformat(), due_date=due.isoformat() if total else None)
        if paid:
            db.con.execute("UPDATE bills SET marked_paid_at = ? WHERE id = ?", (now(), bill))
        if total:
            def written(v):
                return f"{'Rs' if currency == 'INR' else '$'} {Decimal(from_minor(v, currency)):,.2f}"
            evidence.record(db, bill, [("email", f"Statement for your card ending {last4}\nTotal amount due: {written(total)}\n"
                                                 f"Minimum amount due: {written(minimum)}\nPlease pay by {due.day} {due:%B %Y} to avoid charges.")], True)
        for r in reasons:
            db.ask_user(source, bill, r)
    with db.transaction():
        for ago in (2, 1):
            add("cards.norvale.example", "4821", "Norvale Travel", 3, 1840000 - 310000 * ago, 92000, ago=ago, paid=True)
            add("kestrel.example", "7730", "Kestrel Everyday", 9, 642050 + 98000 * ago, 32100, ago=ago, paid=ago == 2)
        add("cards.norvale.example", "4821", "Norvale Travel", 3, 1250000, 62500)
        add("kestrel.example", "7730", "Kestrel Everyday", 9, 10438267, 521913)
        add("harborone.example", "0093", "Harbor One", 14, 84319, 3500, "USD")
        add("meridian.example", "5512", "Meridian Platinum", -2, 804000, 40200)
        add("larkfield.example", "9088", None, 11, 327600, 16400, reasons=["new_sender"], state="new")
        add("calder.example", "7415", "Calder Gold", 15, None, None, reasons=["missing_total", "missing_due_date", "pdf_locked"])
        add("ostrava.example", "3147", "Ostrava Signature", 1, 986550, 49328, paid=True)
        db.set("last_sync", now())
