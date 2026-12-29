"""What the user sees: saved bills with their own corrections on top, sorted into months."""
from dataclasses import dataclass, field
from datetime import date

from .checks import from_minor
from .db import now

FIELDS = ("currency", "total_due", "minimum_due", "due_date")
SYMBOLS = {"INR": "₹", "USD": "$", "GBP": "£", "EUR": "€", "SGD": "S$", "AUD": "A$", "CAD": "C$", "AED": "AED ", "JPY": "¥"}


@dataclass
class Bill:
    id: int
    card_id: int
    domain: str
    last4: str
    nickname: str | None
    currency: str | None
    total_due: int | None
    minimum_due: int | None
    due_date: date | None
    received_on: date
    month: str
    paid: bool
    source_id: str
    subject: str | None
    replaced: bool = False  # the same card has a newer bill
    questions: list[str] = field(default_factory=list)

    @property
    def name(self):
        return self.nickname or self.domain

    def days_left(self, today):
        return (self.due_date - today).days if self.due_date else None


def load(db):
    """Every bill the user has not dismissed, newest first."""
    fixes = {}
    for r in db.all("SELECT * FROM corrections"):
        fixes.setdefault(r["bill_id"], {})[r["field"]] = r["value"]
    asks = {}
    for r in db.all("SELECT bill_id, reason FROM review_items WHERE resolved_at IS NULL AND bill_id IS NOT NULL ORDER BY id"):
        asks.setdefault(r["bill_id"], []).append(r["reason"])
    out, seen = [], set()
    for r in db.all("SELECT b.*, c.domain, c.last4, c.nickname, p.subject FROM bills b JOIN cards c ON c.id = b.card_id "
                    "LEFT JOIN processed_emails p ON p.message_id = b.source_id ORDER BY b.received_on DESC, b.id DESC"):
        fix = fixes.get(r["id"], {})
        if "dismissed" in fix:
            continue
        v = {k: fix.get(k, r[k]) for k in FIELDS}
        for k in ("total_due", "minimum_due"):
            v[k] = None if v[k] is None else int(v[k])
        bill = Bill(r["id"], r["card_id"], r["domain"], r["last4"], r["nickname"], v["currency"], v["total_due"], v["minimum_due"],
                    date.fromisoformat(v["due_date"]) if v["due_date"] else None, date.fromisoformat(r["received_on"]),
                    (r["statement_date"] or r["received_on"])[:7], bool(r["marked_paid_at"]), r["source_id"], r["subject"],
                    questions=asks.get(r["id"], []))
        # An unknown card number may stand for several cards, so those bills never replace each other.
        key = (bill.card_id, bill.currency)
        bill.replaced = bool(bill.last4) and key in seen
        seen.add(key)
        out.append(bill)
    return out


def to_pay(bills):
    """Unpaid bills that count towards the total, soonest first. A replaced bill's balance is in the newer one."""
    return sorted((b for b in bills if not b.paid and not b.replaced), key=by_due)


def by_due(b):
    return (b.due_date is None, b.due_date or b.received_on, b.id)


def totals(bills):
    out = {}
    for b in bills:
        if b.total_due and b.total_due > 0:
            out[b.currency] = out.get(b.currency, 0) + b.total_due
    return [money(v, c) for c, v in sorted(out.items())]


def money(value, currency):
    if value is None:
        return None
    number = from_minor(abs(value), currency)
    whole, _, cents = f"{number:f}".partition(".")
    if currency == "INR" and len(whole) > 3:  # 1,04,382
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while head:
            parts.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([*parts, tail])
    else:
        whole = f"{int(whole):,}"
    cents = f".{cents}" if cents.strip("0") else ""
    return ("-" if value < 0 else "") + SYMBOLS.get(currency, f"{currency} ") + whole + cents


# ---------- what the user can do ----------
def set_paid(db, bill_ids, paid):
    with db.transaction():
        for i in bill_ids:
            db.con.execute("UPDATE bills SET marked_paid_at = ? WHERE id = ?", (now() if paid else None, i))


def correct(db, bill_id, values):
    """Save the user's values and close the questions, except whether the sender is genuine."""
    with db.transaction():
        for k, v in values.items():
            db.con.execute("INSERT INTO corrections VALUES (?, ?, ?) ON CONFLICT (bill_id, field) DO UPDATE SET value = excluded.value",
                           (bill_id, k, v))
        db.con.execute("UPDATE review_items SET resolved_at = ? WHERE bill_id = ? AND reason != 'new_sender' AND resolved_at IS NULL",
                       (now(), bill_id))


def dismiss(db, bill_id):
    """Hide it but keep the row, so that a reminder email does not bring it back."""
    with db.transaction():
        db.con.execute("INSERT OR REPLACE INTO corrections VALUES (?, 'dismissed', '1')", (bill_id,))
        db.con.execute("UPDATE review_items SET resolved_at = ? WHERE bill_id = ? AND resolved_at IS NULL", (now(), bill_id))
