import re
from datetime import date

import pytest
from starlette.testclient import TestClient

from card_bills import bills as B
from card_bills.db import Database
from card_bills.sample import fill
from card_bills.web import create_app

TODAY = date(2026, 12, 21)
BASE = "http://127.0.0.1:8377"


class Secrets(dict):
    def put(self, k, v): self[k] = v
    def delete(self, k): self.pop(k, None)


@pytest.fixture
def world(tmp_path):
    path = tmp_path / "bills.db"
    db = Database(path)
    fill(db, TODAY)
    secrets = Secrets()
    client = TestClient(create_app(path, 8377, secrets, today=lambda: TODAY), base_url=BASE, headers={"origin": BASE})
    client.token = re.search(r'name="token" value="([^"]+)"', client.get("/settings").text)[1]
    yield client, db, secrets
    db.close()


def post(client, url, **data):
    return client.post(url, data={"token": client.token, **data}, follow_redirects=False)


def bill(db, last4, newest=True):
    found = [b for b in B.load(db) if b.last4 == last4]
    return found[0 if newest else -1]


def test_every_page_opens(world):
    client, db, _ = world
    for url in ["/", "/review", "/settings", *(f"/bill/{b.id}" for b in B.load(db)), *(f"/month/{b.month}" for b in B.load(db))]:
        assert client.get(url).status_code == 200, url
    for url in ("/bill/999", "/month/nonsense", "/month/2026-13"):
        assert client.get(url).status_code == 404


def test_total_uses_only_latest_unpaid_bills(world):
    client, db, _ = world
    text = client.get("/month/2026-12").text
    # 12,500 + 1,04,382.67 + 8,040 + 3,276; not the older unpaid Kestrel bill, nor the paid ones
    assert "₹1,28,198.67 + $843.19 to pay" in text
    assert "1 has no amount yet" in text


def test_mark_as_paid_and_undo(world):
    client, db, _ = world
    b = bill(db, "4821")
    assert post(client, f"/bill/{b.id}/paid", paid="1").headers["location"] == f"/month/{b.month}"
    assert bill(db, "4821").paid and "₹1,15,698.67" in client.get("/month/2026-12").text
    post(client, f"/bill/{b.id}/paid", paid="0")
    assert not bill(db, "4821").paid


def test_mark_all_touches_only_the_bills_on_screen(world):
    client, db, _ = world
    b, other = bill(db, "4821"), bill(db, "7730")
    post(client, f"/month/{b.month}/paid", ids=f"{b.id},999")
    assert bill(db, "4821").paid and not bill(db, "7730").paid and other.month == b.month


def test_correction_wins_and_closes_questions(world):
    client, db, _ = world
    b = bill(db, "7415")
    assert post(client, f"/bill/{b.id}/fix", total_due="31,204.50", minimum_due="", currency="inr", due_date="2027-01-05").status_code == 303
    b = bill(db, "7415")
    assert (b.total_due, b.currency, b.due_date, b.questions) == (3120450, "INR", date(2027, 1, 5), [])
    db.fill_bill(b.id, currency="INR", total_due=1, minimum_due=1, statement_date=None, due_date="2027-01-09")
    assert bill(db, "7415").total_due == 3120450


@pytest.mark.parametrize("change", [dict(total_due="abc"), dict(total_due=""), dict(total_due="NaN"), dict(total_due="1.234"),
                                    dict(due_date="soon"), dict(currency="₹")])
def test_bad_corrections_are_explained_and_not_saved(world, change):
    client, db, _ = world
    b = bill(db, "4821")
    r = post(client, f"/bill/{b.id}/fix", **{**dict(total_due="1", minimum_due="", currency="INR", due_date="2027-01-05"), **change})
    assert r.status_code == 422 and 'role="alert"' in r.text
    assert bill(db, "4821").total_due == 1250000


def test_removed_bill_stays_removed(world):
    client, db, _ = world
    b = bill(db, "0093")
    post(client, f"/bill/{b.id}/dismiss")
    assert not [x for x in B.load(db) if x.last4 == "0093"]
    assert db.find_bill(b.card_id, "USD", b.due_date.isoformat(), b.received_on)["id"] == b.id


def test_confirm_and_reject_sender(world):
    client, db, _ = world
    assert "larkfield.example" in client.get("/review").text
    post(client, "/sender", domain="larkfield.example", state="confirmed")
    assert "larkfield.example" not in client.get("/review").text and bill(db, "9088")
    post(client, "/sender", domain="larkfield.example", state="rejected")
    assert not [x for x in B.load(db) if x.last4 == "9088"]


def test_pdf_password_goes_to_the_keychain_and_queues_the_email(world):
    client, db, secrets = world
    b = bill(db, "7415")
    post(client, f"/bill/{b.id}/password", password="hunter2")
    assert secrets == {"pdf:calder.example:7415": "hunter2", "pdf:calder.example": "hunter2"}
    assert db.one("SELECT result FROM processed_emails WHERE message_id = ?", b.source_id)["result"] == "retry"
    assert b"hunter2" not in db.path.read_bytes()


def test_delete_everything_needs_the_word(world):
    client, db, secrets = world
    secrets.update({"pdf:calder.example:7415": "x", "gmail-token": "y"})
    assert post(client, "/erase", confirm="no").status_code == 422 and B.load(db)
    assert post(client, "/erase", confirm="delete").status_code == 200
    assert B.load(db) == [] and secrets == {}


def test_other_sites_are_refused(world):
    client, db, _ = world
    b = bill(db, "4821")
    data = {"token": client.token, "paid": "1"}
    url = f"/bill/{b.id}/paid"
    assert client.get("/", headers={"host": "evil.example:8377"}).status_code == 403
    assert client.post(url, data=data, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.post(url, data=data, headers={"origin": "null"}).status_code == 403
    assert client.post(url, data={"paid": "1"}).status_code == 403
    assert not bill(db, "4821").paid


def test_browser_may_send_our_own_address(world):
    # With "no-referrer", Chrome sends "Origin: null" on forms, and every button on the page is refused.
    assert world[0].get("/settings").headers["referrer-policy"] == "same-origin"


def test_email_text_is_escaped_and_nothing_external_loads(world):
    client, db, _ = world
    b = bill(db, "9088")
    db.con.execute("UPDATE processed_emails SET subject = '<script>x</script>' WHERE message_id = ?", (b.source_id,))
    for url in (f"/bill/{b.id}", "/review"):
        r = client.get(url)
        assert "<script>" not in r.text and "&lt;script&gt;" in r.text
        assert "default-src 'none'" in r.headers["content-security-policy"]
        assert not re.search(r'(src|<link[^>]+href)="(https?:)?//', r.text)


@pytest.mark.parametrize("value, currency, text", [
    (10438267, "INR", "₹1,04,382.67"), (1250000, "INR", "₹12,500"), (99900, "INR", "₹999"), (123456789, "INR", "₹12,34,567.89"),
    (-64000, "INR", "-₹640"), (123450, "USD", "$1,234.50"), (1500, "JPY", "¥1,500"), (0, "INR", "₹0"), (100, "CHF", "CHF 1")])
def test_money(value, currency, text):
    assert B.money(value, currency) == text
