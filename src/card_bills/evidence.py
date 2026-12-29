"""Finds the line that each saved value came from.

The model is not asked, so a quote can never be made up: it is always real text around the real value.
"""
from .checks import card_span, date_span, from_minor, number_spans

# Only used to choose between several lines that contain the same value.
HINTS = {"total_due": ("total", "due", "balance", "outstanding", "payable", "owe"), "minimum_due": ("min", "least"),
         "due_date": ("due", "pay", "before", "by"), "card": ("card", "ending", "account")}
AGAINST = {"total_due": ("minimum", "min ", "limit", "previous", "last statement"), "due_date": ("statement date", "generated"),
           "minimum_due": ("limit",), "card": ()}
MAX = 160


def _spans(field, value, line):
    if field in ("total_due", "minimum_due"):
        return [(a, b) for a, b, forms in number_spans(line) if abs(value) in forms]
    span = date_span(value, line) if field == "due_date" else card_span(value, line)
    return [span] if span else []


def _around(line, a, b):
    """A piece of a long line, with the value inside it."""
    if len(line) <= MAX:
        return line, a, b
    start = max(0, min(a - (MAX - (b - a)) // 2, len(line) - MAX))
    end = min(len(line), max(b, start + MAX))
    if start:  # do not begin or end in the middle of a word
        start = min(line.find(" ", start) + 1 or start, a)
    if end < len(line):
        end = max(line.rfind(" ", 0, end), b)
    before, after = "… " if start else "", " …" if end < len(line) else ""
    return before + line[start:end] + after, a - start + len(before), b - start + len(before)


def find(field, value, text):
    """Returns (quote, value as written), or None. value is a Decimal, an ISO date or card digits."""
    lines = [" ".join(x.split()) for x in text.splitlines()]
    lines = [x for x in lines if x]
    best = None
    for i, line in enumerate(lines):
        for a, b in _spans(field, value, line):
            label = line
            if not any(c.isalpha() for c in line[:a] + line[b:]) or len(line) - (b - a) < 6:
                # The value stands alone, so its label is probably the line above.
                if i and len(lines[i - 1]) <= 80:
                    label = f"{lines[i - 1]} {line}"
                    a, b = a + len(label) - len(line), b + len(label) - len(line)
            near = label[max(0, a - 60):b + 30].lower()
            score = sum(h in near for h in HINTS[field]) - 2 * sum(h in near for h in AGAINST[field])
            if best is None or score > best[0]:
                quote, qa, qb = _around(label, a, b)
                best = score, quote, quote[qa:qb]
    return best and best[1:]


def record(db, bill_id, sources, finished=False):
    """sources: [("email", text), ("PDF", text)]. Fills in the quotes that are still missing."""
    b = db.one("SELECT b.*, c.last4 FROM bills b JOIN cards c ON c.id = b.card_id WHERE b.id = ?", bill_id)
    have = {r["field"] for r in db.all("SELECT field FROM evidence WHERE bill_id = ?", bill_id)}
    values = {"card": b["last4"] if b["last4"].isdigit() else None, "due_date": b["due_date"]}
    for k in ("total_due", "minimum_due"):
        values[k] = None if b[k] is None else from_minor(b[k], b["currency"])
    for field, value in values.items():
        if value is None or field in have:
            continue
        for where, text in sources:
            if found := find(field, value, text):
                db.con.execute("INSERT INTO evidence VALUES (?, ?, ?, ?, ?)", (bill_id, field, where, *found))
                break
    if finished:  # so that the email is not fetched again just for this
        db.con.execute("INSERT OR IGNORE INTO evidence (bill_id, field) VALUES (?, 'checked')", (bill_id,))
