"""GmailSource against a simulated Gmail. No network."""
import base64
import json

import pytest
import requests

from card_bills.gmail import API, Disconnected, GmailSource
from card_bills.mail import MailUnavailable, MessageGone


class Reply:
    def __init__(self, body=None, status=200):
        self.body, self.status_code, self.ok = body or {}, status, status < 400
        self.text = json.dumps(self.body)

    def json(self):
        return self.body


class Http:
    """Answers each path from a list, in order."""

    def __init__(self, **answers):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls = []

    def get(self, url, params, timeout):
        path = url.removeprefix(API)
        self.calls.append((path, dict(params)))
        a = self.answers[path.replace("/", "_")].pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def source(**answers):
    waits = []
    http = Http(**answers)
    s = GmailSource(http, waits.append)
    s.waits = waits
    return s, http


PROFILE = Reply({"historyId": "900"})
CURSOR = json.dumps({"history": "500", "at": 1_800_000_000})


def test_first_run_searches_all_pages_oldest_first():
    s, http = source(profile=[PROFILE], messages=[Reply({"messages": [{"id": "c"}, {"id": "b"}], "nextPageToken": "p2"}),
                                                  Reply({"messages": [{"id": "a"}]})])
    ids, cursor = s.changes(None)
    assert ids == ["a", "b", "c"] and json.loads(cursor)["history"] == "900"
    assert '"credit card" newer_than:90d' in http.calls[1][1]["q"] and http.calls[2][1]["pageToken"] == "p2"


def test_later_runs_use_history_and_skip_sent_and_spam():
    def added(id, *labels):
        return {"messagesAdded": [{"message": {"id": id, "labelIds": list(labels)}}]}
    s, http = source(profile=[PROFILE], history=[Reply({"history": [added("a", "INBOX"), added("b", "SENT")], "nextPageToken": "n"}),
                                                 Reply({"history": [added("c", "SPAM"), added("a", "INBOX"), added("d")]})])
    assert s.changes(CURSOR)[0] == ["a", "d"]
    assert http.calls[1][1]["startHistoryId"] == "500"


def test_no_changes():
    s, _ = source(profile=[PROFILE], history=[Reply({"historyId": "900"})])
    assert s.changes(CURSOR)[0] == []


def test_expired_history_searches_since_the_last_sync():
    s, http = source(profile=[PROFILE], history=[Reply(status=404)], messages=[Reply({"messages": [{"id": "x"}]})])
    assert s.changes(CURSOR)[0] == ["x"]
    assert http.calls[2][1]["q"].startswith("after:1799913600 ")


def test_preview_and_fetch():
    raw = b"Subject: Hi\n\nbody?>"
    s, _ = source(messages_m1=[
        Reply({"snippet": "Rs 5 &amp; more", "payload": {"headers": [{"name": "SUBJECT", "value": "Hi"}, {"name": "From", "value": "a@b.example"}]}}),
        Reply({"raw": base64.urlsafe_b64encode(raw).decode().rstrip("="), "internalDate": "1796200000000"})])
    p = s.preview("m1")
    assert (p.sender, p.subject, p.snippet) == ("a@b.example", "Hi", "Rs 5 & more")
    f = s.fetch("m1")
    assert f.raw == raw and f.received.year == 2026


def test_busy_gmail_is_retried():
    s, _ = source(profile=[Reply(status=429), requests.ConnectionError(), PROFILE], messages=[Reply()])
    assert s.changes(None)[0] == [] and s.waits == [1, 4]


@pytest.mark.parametrize("answers, error", [
    ([Reply(status=503)] * 4, MailUnavailable), ([Reply(status=403)], MailUnavailable), ([Reply(status=401)], Disconnected)])
def test_errors_stop_the_sync(answers, error):
    s, _ = source(profile=answers)
    with pytest.raises(error):
        s.changes(None)


def test_deleted_email():
    s, _ = source(messages_m1=[Reply(status=404)])
    with pytest.raises(MessageGone):
        s.preview("m1")


def test_since_searches_every_email_from_a_day():
    from datetime import date
    s, http = source(messages=[Reply({"messages": [{"id": "b"}, {"id": "a"}]})])
    assert s.since(date(2026, 10, 1)) == ["a", "b"]
    assert http.calls[0][1]["q"].startswith("after:2026/10/01 -in:sent")
