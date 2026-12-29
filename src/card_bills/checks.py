"""Normal code that checks what the model read. It never guesses a missing value.

The patterns here find numbers so they can be compared with the model's answer. They do not read bills.
"""
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

NO_DECIMALS = {"JPY", "KRW", "VND", "CLP", "ISK", "UGX", "XAF", "XOF"}
THREE_DECIMALS = {"KWD", "BHD", "OMR", "JOD", "TND"}
_NUMBER = re.compile(r"\d[\d.,']*")
_SPACED = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?(?!\d)")


def _places(currency):
    return 0 if currency in NO_DECIMALS else 3 if currency in THREE_DECIMALS else 2


def from_minor(value, currency):
    return Decimal(value).scaleb(-_places(currency))


def to_minor(value, currency):
    """'12500.00' INR -> 1250000. Whole numbers avoid rounding errors."""
    if value is None:
        return None
    minor = Decimal(value).scaleb(_places(currency))
    if minor != minor.to_integral_value():
        raise ValueError(f"too many decimals for {currency}")
    return int(minor)


def number_spans(text):
    """(start, end, values) for every number, read both as 1,234.50 and as 1.234,50."""
    out = []
    for pattern in (_NUMBER, _SPACED):
        for m in pattern.finditer(text):
            written = m.group().rstrip(".,'")
            token = re.sub(r"[ \u00a0\u202f']", "", written)
            values = set()
            for form in (token.replace(",", ""), token.replace(".", "").replace(",", ".")):
                try:
                    values.add(Decimal(form))
                except InvalidOperation:
                    pass
            out.append((m.start(), m.start() + len(written), values))
    return out


def numbers_in(text):
    return set().union(*(values for _, _, values in number_spans(text)))


def date_span(iso, text):
    """Where a date is written in the text, in any common form."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return None
    days = {str(d.day), f"{d.day:02}"}
    months = {str(d.month), f"{d.month:02}"}
    names = {d.strftime("%B").lower(), d.strftime("%b").lower()} | ({"sept"} if d.month == 9 else set())
    forms = {f"{a}{s}{b}" for x in days for y in months for a, b in ((x, y), (y, x)) for s in "/-."}
    forms |= {f"{x}{o}{s}{n}" for x in days for o in ("", "st", "nd", "rd", "th") for s in (" ", "-", "/", " of ") for n in names}
    forms |= {f"{n}{s}{x}" for x in days for n in names for s in (" ", "-", ". ")}
    either = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
    m = re.search(rf"(?<!\d)(?:{either})(?!\d)(?:[a-z]*,?[ /.-]*{d.year}|[/.-]{d.year % 100:02}(?!\d))?", text, re.I)
    return m and m.span()


def date_in(iso, text):
    return bool(date_span(iso, " ".join(text.split())))


def card_span(digits, text):
    if len(digits) >= 4:
        m = re.search(rf"{digits}(?!\d)", text)
    else:  # Two digits appear everywhere, so they must follow hidden digits or the word "ending".
        m = re.search(rf"(?:[Xx*•●∙·#][ -]?|\bend(?:ing|s)?\b[^\d\n]{{0,15}})(?P<n>{digits})(?!\d)", text)
    return m and m.span("n" if len(digits) < 4 else 0)


def card_in(digits, text):
    return bool(card_span(digits, text))


def drop_invented(item, text):
    """Remove a card number or statement date that is not in the text. A bill is still useful without them,
    and some banks never give a card number, so this raises no question."""
    if item.card_last4 and not card_in(item.card_last4, text):
        item.card_last4 = None
    if item.statement_date and (item.statement_date == item.due_date or not date_in(item.statement_date, text)):
        item.statement_date = None


def keep_only_found(item, text):
    present = numbers_in(text)
    item.amounts = [a for a in item.amounts if a.total_due and abs(Decimal(a.total_due)) in present]
    if item.due_date and not date_in(item.due_date, text):
        item.due_date = None


def problems(item, text, received):
    """Reasons a person should look at this bill. An empty list means it passed."""
    out = []
    if not item.has_total:
        out.append("missing_total")
    present = numbers_in(text)
    for a in item.amounts:
        for name in ("total_due", "minimum_due"):
            v = getattr(a, name)
            if v is not None and abs(Decimal(v)) not in present:
                out.append(f"{name}_not_in_text")
        if a.total_due and a.minimum_due and Decimal(a.minimum_due) > max(Decimal(a.total_due), 0):
            out.append("minimum_above_total")
    if not item.due_date:
        out.append("missing_due_date")
    elif not date_in(item.due_date, text):
        out.append("due_date_not_in_text")
    elif not received - timedelta(days=45) <= date.fromisoformat(item.due_date) <= received + timedelta(days=90):
        out.append("due_date_unlikely")
    return list(dict.fromkeys(out))
