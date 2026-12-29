"""Gmail access: read-only, straight from Google to this computer."""
import base64
import html
import json
import time
from datetime import datetime

import requests
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from . import secret_store
from .mail import MailUnavailable, MessageGone, Preview, RawEmail

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
API = "https://gmail.googleapis.com/gmail/v1/users/me/"
TOKEN = "gmail-token"


class ApiOff(RuntimeError):
    pass


class Disconnected(Exception):
    """The user needs to sign in again."""


def connect(client_file):
    """Open Google's sign-in page, then keep the login in the keychain."""
    with open(client_file) as f:
        connect_with(json.load(f))


def connect_with(config):
    if "installed" not in config:
        raise ValueError("this is not a Desktop app client file")
    flow = InstalledAppFlow.from_client_config(config, SCOPES)
    creds = flow.run_local_server(host="127.0.0.1", port=0, access_type="offline", prompt="consent",
                                  timeout_seconds=600, success_message="Card Bills is connected. You can close this tab.")
    if not creds.refresh_token:
        raise Disconnected("Google did not return a lasting login")
    secret_store.put(TOKEN, creds.to_json())


def session():
    saved = secret_store.get(TOKEN)
    if not saved:
        raise Disconnected("Gmail is not connected")
    creds = Credentials.from_authorized_user_info(json.loads(saved), SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise Disconnected("Google ended this login") from e
        secret_store.put(TOKEN, creds.to_json())
    return AuthorizedSession(creds)


def check():
    """Prove that read access works. Returns counts only: no address, subject or content."""
    s = session()
    r = s.get(API + "messages", params={"q": '"credit card" newer_than:90d', "maxResults": 500}, timeout=30)
    if not r.ok:
        reason = r.json().get("error", {}).get("status", "")
        if r.status_code == 403:
            raise ApiOff("the Gmail API is not turned on for your Google project")
        raise RuntimeError(f"Gmail answered {r.status_code} {reason}")
    found = r.json().get("messages", [])
    readable = False
    if found:
        one = s.get(API + f"messages/{found[0]['id']}", params={"format": "raw", "fields": "id,raw"}, timeout=30)
        readable = one.ok and bool(one.json().get("raw"))
    return len(found), readable


# ---------- reading mail ----------
FIRST_SEARCH = '"credit card" newer_than:90d'
NOT_MINE = "-in:sent -in:drafts -in:chats"
SKIP_LABELS = {"SENT", "DRAFT", "SPAM", "TRASH", "CHAT"}


class GmailSource:
    """The cursor holds Gmail's history ID and the time, in case Gmail has dropped that history."""

    def __init__(self, http=None, wait=time.sleep):
        self.http, self.wait = http or session(), wait

    def _get(self, path, **params):
        for delay in (1, 4, 15, None):
            try:
                r = self.http.get(API + path, params=params, timeout=30)
            except RefreshError as e:
                raise Disconnected("Google ended this login") from e
            except (requests.RequestException, TransportError) as e:
                if delay is None:
                    raise MailUnavailable("could not reach Gmail") from e
            else:
                if r.ok:
                    return r.json()
                if r.status_code == 404:
                    raise MessageGone(path)
                if r.status_code == 401:
                    raise Disconnected("Google ended this login")
                busy = r.status_code in (429, 500, 502, 503, 504) or (r.status_code == 403 and "ateLimitExceeded" in r.text)
                if not busy or delay is None:
                    raise MailUnavailable(f"Gmail answered {r.status_code}")
            self.wait(delay)

    def _pages(self, path, key, **params):
        while True:
            page = self._get(path, **params)
            yield page, page.get(key, [])
            if not page.get("nextPageToken"):
                return
            params["pageToken"] = page["nextPageToken"]

    def _search(self, query):
        found = [m["id"] for _, ms in self._pages("messages", "messages", q=f"{query} {NOT_MINE}", maxResults=500) for m in ms]
        return found[::-1]  # oldest first, so that a statement comes before its reminder

    def changes(self, cursor):
        # Taken before searching, so that mail arriving meanwhile is seen next time.
        here = json.dumps({"history": self._get("profile")["historyId"], "at": int(time.time())})
        if cursor is None:
            return self._search(FIRST_SEARCH), here
        last = json.loads(cursor)
        ids = []
        try:
            for _, records in self._pages("history", "history", startHistoryId=last["history"], historyTypes="messageAdded", maxResults=500):
                for m in (added["message"] for r in records for added in r.get("messagesAdded", [])):
                    if not SKIP_LABELS & set(m.get("labelIds", [])):
                        ids.append(m["id"])
        except MessageGone:  # Gmail no longer has this history: look at everything since then, with a day to spare
            return self._search(f"after:{last['at'] - 86400}"), here
        return list(dict.fromkeys(ids)), here

    def since(self, day):
        """Every email from this day on, whatever it says."""
        return self._search(f"after:{day:%Y/%m/%d}")

    def preview(self, message_id):
        m = self._get(f"messages/{message_id}", format="metadata", metadataHeaders=["From", "Subject"])
        headers = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
        return Preview(message_id, headers.get("from", ""), headers.get("subject", ""), html.unescape(m.get("snippet", "")))

    def fetch(self, message_id):
        m = self._get(f"messages/{message_id}", format="raw")
        raw = base64.urlsafe_b64decode(m["raw"] + "=" * (-len(m["raw"]) % 4))
        return RawEmail(message_id, raw, datetime.fromtimestamp(int(m["internalDate"]) / 1000).date())
