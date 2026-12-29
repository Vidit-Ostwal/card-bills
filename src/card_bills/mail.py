"""Turns a raw email into text and PDFs, and checks that it really came from its sender."""
import re
from dataclasses import dataclass
from datetime import date
from email import message_from_bytes, policy
from email.utils import getaddresses
from html.parser import HTMLParser
from typing import Protocol


@dataclass
class Preview:
    message_id: str
    sender: str
    subject: str
    snippet: str


@dataclass
class RawEmail:
    message_id: str
    raw: bytes
    received: date


@dataclass
class ParsedEmail:
    sender: str
    domain: str
    subject: str
    text: str
    pdfs: list[bytes]
    authentic: bool


class MailUnavailable(Exception):
    """The mailbox could not be reached. The sync stops and tries again later."""


class MessageGone(Exception):
    """The email was deleted before it could be read."""


class MailSource(Protocol):
    def changes(self, cursor: str | None) -> tuple[list[str], str]:
        """IDs of new emails since the cursor, and the next cursor."""
    def preview(self, message_id: str) -> Preview: ...
    def fetch(self, message_id: str) -> RawEmail: ...


class _Text(HTMLParser):
    SKIP = {"script", "style", "head", "title"}
    LINE = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"}
    VOID = {"br", "img", "hr", "input", "meta", "link", "col", "wbr", "area", "base", "source"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.hidden = [], []

    def handle_starttag(self, tag, attrs):
        if tag in self.LINE:
            self.out.append("\n")
        if tag not in self.VOID:
            style = (dict(attrs).get("style") or "").replace(" ", "").lower()
            if self.hidden or tag in self.SKIP or "display:none" in style:
                self.hidden.append(tag)

    def handle_endtag(self, tag):
        if tag in self.hidden:  # close it, and any tags inside it that were left open
            while self.hidden.pop() != tag:
                pass
        if tag in ("td", "th"):
            self.out.append(" ")
        elif tag in self.LINE:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.out.append("".join(" " if c.isspace() else c for c in data))


def html_to_text(html):
    p = _Text()
    p.feed(html)
    p.close()
    lines = (" ".join(line.split()) for line in "".join(p.out).splitlines())
    return "\n".join(line for line in lines if line)


def _is_authentic(message, domain):
    """Trust only the first Authentication-Results header: Gmail adds its own on top.

    Any lower one may have been written by the sender.
    """
    headers = message.get_all("Authentication-Results") or []
    if not headers or not domain:
        return False
    # A quoted address may contain ";" and so imitate a result. Drop harmless quotes, refuse the rest.
    header = re.sub(r'"[^"\\;()\s]*"', "", str(headers[0]))
    if '"' in header or "\\" in header:
        return False
    parts = [" ".join(p.split()).lower() for p in header.split(";")]
    if parts[0].split()[:1] != ["mx.google.com"]:
        return False
    for part in parts[1:]:
        words = part.replace("(", " ").replace(")", " ").split()
        if not words:
            continue
        if words[0] == "dmarc=pass" and f"header.from={domain}" in words:
            return True
        if words[0] == "dkim=pass":
            for w in words:
                if w.startswith(("header.i=", "header.d=")):
                    signer = w.split("=", 1)[1].rpartition("@")[2]
                    if signer and (domain == signer or domain.endswith("." + signer)):
                        return True
    return False


def parse(raw):
    m = message_from_bytes(raw, policy=policy.default)
    froms = getaddresses([str(h) for h in m.get_all("From") or []])
    address = froms[0][1] if len(froms) == 1 else ""  # several senders is a known trick
    domain = address.rpartition("@")[2].lower()
    html = text = ""
    pdfs = []
    for part in m.walk():
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        name = (part.get_filename() or "").lower()
        if kind == "application/pdf" or name.endswith(".pdf"):
            pdfs.append(part.get_payload(decode=True) or b"")
        elif kind in ("text/html", "text/plain") and part.get_content_disposition() != "attachment":
            try:
                content = part.get_content()
            except (LookupError, UnicodeError):
                content = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
            if kind == "text/html":
                html += content
            else:
                text += content
    body = html_to_text(html) if html.strip() else text
    return ParsedEmail(str(m.get("From", "")), domain, str(m.get("Subject", "")), body or text, pdfs, _is_authentic(m, domain))
