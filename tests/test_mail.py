import pytest
from helpers import make_email, make_pdf

from card_bills.mail import html_to_text, parse
from card_bills.pdf import read_pdf

SENDER = "Test Bank <bills@test.example>"
RAW = make_email(SENDER, "S", "body", auth=None)


def with_auth(*headers):
    return "".join(f"Authentication-Results: {h}\n" for h in headers).encode() + RAW


def test_html_becomes_readable_lines():
    html = """<head><title>x</title><style>p{}</style></head><div style="display: none">hidden<br><b>too</b></div>
    <table><tr><td>Total&nbsp;due</td><td><b>Rs</b> 500</td></tr><tr><td>Due</td><td>5 Jan</td></tr></table><p>Bye<br>now</p>"""
    assert html_to_text(html) == "Total due Rs 500\nDue 5 Jan\nBye\nnow"


def test_html_is_used_when_present_and_pdf_is_found():
    m = parse(make_email(SENDER, "Hello", "plain", html="<p>rich</p>", pdf=make_pdf("x")))
    assert (m.text, m.domain, m.subject, len(m.pdfs), m.authentic) == ("rich", "test.example", "Hello", 1, True)


@pytest.mark.parametrize("headers, ok", [
    (["mx.google.com; dmarc=pass (p=REJECT) header.from=test.example"], True),
    (["mx.google.com; dkim=pass header.i=@test.example header.s=a"], True),
    (["mx.google.com; dkim=pass header.i=@example"], True),
    ([], False),
    (["mx.google.com; dkim=pass header.i=@mailer.example; spf=pass"], False),
    (["mx.google.com; dkim=pass header.i=@est.example"], False),
    (["mx.google.com; dmarc=fail header.from=test.example"], False),
    (["mx.google.com; dmarc=pass header.from=other.example"], False),
    (["evil.example; dmarc=pass header.from=test.example"], False),
    # the sender can add a lower header, but Gmail's is on top
    (["mx.google.com; dmarc=fail header.from=test.example", "mx.google.com; dmarc=pass header.from=test.example"], False),
])
def test_sender_check(headers, ok):
    assert parse(with_auth(*headers)).authentic is ok


def test_two_senders_are_not_trusted():
    raw = make_email("a@test.example, b@bank.example", "S", "x")
    assert not parse(raw).authentic


def test_pdf_states():
    assert read_pdf(make_pdf("Total 500"))[0] == "ok"
    locked = make_pdf("Total 500", "secret")
    assert read_pdf(locked) == ("locked", "")
    assert read_pdf(locked, "wrong") == ("locked", "")
    assert "Total 500" in read_pdf(locked, "secret")[1]
    assert read_pdf(b"not a pdf") == ("unreadable", "")
    assert read_pdf(make_pdf(" ")) == ("unreadable", "")  # like a scanned page
