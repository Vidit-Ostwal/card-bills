"""Made-up mail and a scripted model, so tests need neither Gmail nor the real model."""
import io
from datetime import date
from email.message import EmailMessage

from card_bills.mail import Preview, RawEmail


def make_pdf(text, password=None):
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(text.splitlines()):
        c.drawString(50, 800 - 16 * i, line)
    c.save()
    if not password:
        return buf.getvalue()
    w = PdfWriter(clone_from=PdfReader(buf))
    w.encrypt(password, algorithm="AES-256")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def make_email(sender, subject, body, html=None, pdf=None, auth="pass"):
    domain = sender.rpartition("@")[2].rstrip(">")
    m = EmailMessage()
    if auth:
        m["Authentication-Results"] = f"mx.google.com; dkim={auth} header.i=@{domain}; dmarc={auth} (p=REJECT) header.from={domain}"
    m["From"], m["Subject"] = sender, subject
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="statement.pdf")
    return m.as_bytes()


class FakeMail:
    """Emails are (id, received, raw). The cursor is how many have been seen."""

    def __init__(self):
        self.items, self.fetched = [], []

    def add(self, id, received, raw):
        self.items.append((id, date.fromisoformat(received), raw))

    def _get(self, id):
        return next(i for i in self.items if i[0] == id)

    def changes(self, cursor):
        return [i[0] for i in self.items[int(cursor or 0):]], str(len(self.items))

    def since(self, day):
        return [i[0] for i in self.items if i[1] >= day]

    def preview(self, id):
        from card_bills.mail import parse
        from card_bills.prompts import preview
        m = parse(self._get(id)[2])
        return Preview(id, m.sender, m.subject, preview(m.text))

    def fetch(self, id):
        self.fetched.append(id)
        _, received, raw = self._get(id)
        return RawEmail(id, raw, received)
