"""Storage. One SQLite file; no secrets and no full emails."""
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

MIGRATIONS = ["""
CREATE TABLE senders (
    domain TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'new' CHECK (state IN ('new', 'confirmed', 'rejected')),
    decided_at TEXT
);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY,
    domain TEXT NOT NULL REFERENCES senders(domain),
    last4 TEXT NOT NULL,              -- '' when the email does not say
    nickname TEXT,
    UNIQUE (domain, last4)
);
CREATE TABLE bills (
    id INTEGER PRIMARY KEY,
    card_id INTEGER NOT NULL REFERENCES cards(id),
    currency TEXT,                    -- null until an amount is known
    total_due INTEGER,                -- smallest unit of the currency
    minimum_due INTEGER,
    statement_date TEXT,
    due_date TEXT,
    received_on TEXT NOT NULL,
    marked_paid_at TEXT,              -- only ever set by the user
    source_id TEXT NOT NULL
);
CREATE UNIQUE INDEX one_bill ON bills (card_id, currency, due_date)
    WHERE currency IS NOT NULL AND due_date IS NOT NULL;
CREATE TABLE corrections (
    bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (bill_id, field)
);
CREATE TABLE review_items (
    id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    bill_id INTEGER REFERENCES bills(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE (source_id, bill_id, reason)
);
CREATE TABLE processed_emails (
    message_id TEXT PRIMARY KEY,
    result TEXT NOT NULL,             -- not_bill, bill, repeat, rejected, not_authentic, retry, failed
    attempts INTEGER NOT NULL DEFAULT 1,
    sender TEXT, subject TEXT,        -- kept only for bills
    processed_at TEXT NOT NULL
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
""", """
CREATE TABLE evidence (
    bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    field TEXT NOT NULL,              -- card, total_due, minimum_due, due_date; 'checked' when the search is done
    source TEXT,                      -- email or PDF
    quote TEXT,
    written TEXT,                     -- the value exactly as the quote has it
    PRIMARY KEY (bill_id, field)
);
"""]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.path.exists()
        self.con = sqlite3.connect(self.path, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        if fresh:
            os.chmod(self.path, 0o600)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def close(self):
        self.con.close()

    def _migrate(self):
        version = self.con.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError("this database was made by a newer version of Card Bills")
        if version == len(MIGRATIONS):
            return
        if version:
            backup = self.path.with_suffix(f".v{version}.bak")
            with sqlite3.connect(backup) as b:
                self.con.backup(b)
            b.close()
            os.chmod(backup, 0o600)
        for i in range(version, len(MIGRATIONS)):
            # One transaction per step, so a failed step leaves the database as it was.
            try:
                self.con.executescript(f"BEGIN; {MIGRATIONS[i]} PRAGMA user_version = {i + 1}; COMMIT;")
            except sqlite3.Error:
                if self.con.in_transaction:
                    self.con.execute("ROLLBACK")
                raise

    @contextmanager
    def transaction(self):
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        self.con.execute("COMMIT")

    def all(self, sql, *args):
        return self.con.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    # settings
    def get(self, key):
        row = self.one("SELECT value FROM settings WHERE key = ?", key)
        return row and row["value"]

    def set(self, key, value):
        self.con.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    # emails
    def record_email(self, message_id, result, sender=None, subject=None):
        self.con.execute(
            "INSERT INTO processed_emails VALUES (?, ?, 1, ?, ?, ?) ON CONFLICT (message_id) DO UPDATE SET "
            "result = excluded.result, attempts = attempts + 1, sender = excluded.sender, "
            "subject = excluded.subject, processed_at = excluded.processed_at",
            (message_id, result, sender, subject, now()))

    def read_again(self, message_id):
        """Queue an email again, for example after the user saves a PDF password."""
        self.con.execute("UPDATE processed_emails SET result = 'retry', attempts = 0 WHERE message_id = ?", (message_id,))

    # senders and cards
    def sender_state(self, domain):
        row = self.one("SELECT state FROM senders WHERE domain = ?", domain)
        return row["state"] if row else "new"

    def decide_sender(self, domain, state):
        with self.transaction():
            self.con.execute("UPDATE senders SET state = ?, decided_at = ? WHERE domain = ?", (state, now(), domain))
            bills = "SELECT b.id FROM bills b JOIN cards c ON c.id = b.card_id WHERE c.domain = ?"
            if state == "rejected":
                self.con.execute(f"DELETE FROM bills WHERE id IN ({bills})", (domain,))
                self.con.execute("DELETE FROM cards WHERE domain = ?", (domain,))
                self.con.execute("UPDATE processed_emails SET sender = NULL, subject = NULL WHERE lower(sender) LIKE '%@' || ? || '%' "
                                 "OR lower(sender) LIKE '%.' || ? || '%'", (domain, domain))
            else:
                self.con.execute(f"UPDATE review_items SET resolved_at = ? WHERE reason = 'new_sender' AND bill_id IN ({bills})",
                                 (now(), domain))

    def card(self, domain, last4):
        self.con.execute("INSERT OR IGNORE INTO senders (domain) VALUES (?)", (domain,))
        if last4:  # XX21 in one email and 4821 in another are the same card, if only one card fits
            same = [c for c in self.all("SELECT id, last4 FROM cards WHERE domain = ? AND last4 != ''", domain)
                    if c["last4"].endswith(last4) or last4.endswith(c["last4"])]
            if len(same) == 1:
                if len(last4) > len(same[0]["last4"]):
                    self.con.execute("UPDATE cards SET last4 = ? WHERE id = ?", (last4, same[0]["id"]))
                return same[0]["id"]
        self.con.execute("INSERT OR IGNORE INTO cards (domain, last4) VALUES (?, ?)", (domain, last4 or ""))
        return self.one("SELECT id FROM cards WHERE domain = ? AND last4 = ?", domain, last4 or "")["id"]

    # bills
    def find_bill(self, card_id, currency, due_date, received):
        """The saved bill that this email is about, if there is one."""
        if currency and due_date:
            same = self.one("SELECT * FROM bills WHERE card_id = ? AND currency = ? AND due_date = ?", card_id, currency, due_date)
            if same:
                return same
        # One of the two is incomplete, such as "your statement is online" followed by a reminder.
        # The window is shorter than a billing month, so that next month's bill is not swallowed.
        low, high = (received - timedelta(days=22)).isoformat(), (received + timedelta(days=22)).isoformat()
        for b in self.all("SELECT * FROM bills WHERE card_id = ? AND received_on BETWEEN ? AND ? ORDER BY received_on DESC, id",
                          card_id, low, high):
            clash = (currency and b["currency"] and currency != b["currency"]) or \
                    (due_date and b["due_date"] and due_date != b["due_date"])
            incomplete = not (currency and due_date and b["currency"] and b["due_date"])
            if incomplete and not clash:
                return b
        return None

    def move_bills(self, source_id, card_id):
        """When an email is read again and names another card, take its bill and the card's name along."""
        for b in self.all("SELECT b.*, c.nickname FROM bills b JOIN cards c ON c.id = b.card_id WHERE source_id = ? AND card_id != ?",
                          source_id, card_id):
            if b["currency"] and b["due_date"] and self.one("SELECT 1 FROM bills WHERE card_id = ? AND currency = ? AND due_date = ?",
                                                             card_id, b["currency"], b["due_date"]):
                continue  # the other card already has this bill, so leave it for the user
            self.con.execute("UPDATE bills SET card_id = ? WHERE id = ?", (card_id, b["id"]))
            self.con.execute("UPDATE cards SET nickname = coalesce(nickname, ?) WHERE id = ?", (b["nickname"], card_id))
            self.con.execute("DELETE FROM cards WHERE id = ? AND NOT EXISTS (SELECT 1 FROM bills WHERE card_id = cards.id)", (b["card_id"],))

    def add_bill(self, card_id, source_id, received: date, **v):
        cur = self.con.execute(
            "INSERT INTO bills (card_id, currency, total_due, minimum_due, statement_date, due_date, received_on, source_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (card_id, v["currency"], v["total_due"], v["minimum_due"], v["statement_date"], v["due_date"],
             received.isoformat(), source_id))
        return cur.lastrowid

    def fill_bill(self, bill_id, **v):
        """Add values that were missing. Known values stay, because a reminder may show a reduced balance."""
        self.con.execute(
            "UPDATE bills SET currency = coalesce(currency, ?), total_due = coalesce(total_due, ?), "
            "minimum_due = coalesce(minimum_due, ?), statement_date = coalesce(statement_date, ?), "
            "due_date = coalesce(due_date, ?) WHERE id = ?",
            (v["currency"], v["total_due"], v["minimum_due"], v["statement_date"], v["due_date"], bill_id))

    def ask_user(self, source_id, bill_id, reason):
        if self.one("SELECT 1 FROM corrections WHERE bill_id = ? AND field = 'dismissed'", bill_id):
            return  # the user removed this bill
        self.con.execute("INSERT OR IGNORE INTO review_items (source_id, bill_id, reason) VALUES (?, ?, ?)", (source_id, bill_id, reason))

    def settle_reviews(self, bill_id):
        """Close questions that later information has answered."""
        b = self.one("SELECT * FROM bills WHERE id = ?", bill_id)
        done = []
        if b["total_due"] is not None:
            done.append("missing_total")
        if b["due_date"]:
            done.append("missing_due_date")
        if len(done) == 2:
            done += ["pdf_locked", "pdf_unreadable"]
        for reason in done:
            self.con.execute("UPDATE review_items SET resolved_at = ? WHERE bill_id = ? AND reason = ? AND resolved_at IS NULL",
                             (now(), bill_id, reason))
