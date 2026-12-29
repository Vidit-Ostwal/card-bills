# Design

## Overview

A small Python app with two entry points: a scheduled sync and a local web page. Both use one
SQLite file. The LLM decides whether an email is a bill and reads its values as JSON. It has no
tools, and normal code checks its output. There are no per-bank rules. It is written in Python, with Starlette for the web page.

## System Boundaries

- **In Scope:** new credit card bills from Gmail, one user per install, Apple Silicon Macs.
- **Out of Scope:** making payments, cloud LLMs, hosted version, bank logins, spending analysis.
- **Later:** payment tracking (`later.md`), SMS, other email providers, Linux and Windows.

## System Architecture

```text
 launchd, every 15 min
        |
        v
   Gmail COMP-1 -> Finder COMP-8 -> Parser COMP-2 -> Extractor COMP-3 -> Validator COMP-4
        ^               |                                 |                    |
   Google API           +--------- llama-server ----------+                    v
                                   (local only)        notification <- Database COMP-5
                                                                               ^
 Browser <-> Web page COMP-6 --------------------------------------------------+

 Supporting: Setup COMP-7 | Mac services COMP-9
```

### Component Map

| Component ID | Name | Responsibility | Does not |
|---|---|---|---|
| COMP-1 | Gmail | Fetch email previews, then full likely bills | Interpret content |
| COMP-2 | Parser | Check sender; turn HTML and PDF into text | Call the model |
| COMP-3 | Extractor | Run the local model, return fixed JSON | Decide what is saved |
| COMP-4 | Validator | Check values, detect repeat bills | Guess missing values |
| COMP-5 | Database | Store records and migrations | Hold secrets |
| COMP-6 | Web | Show pages, accept corrections | Accept outside connections |
| COMP-7 | Setup | Install flow, doctor, update, uninstall | Process bills |
| COMP-8 | Finder | Ask the model which previews are likely bills | Open full emails |
| COMP-9 | Mac services | Keychain, launchd, notifications | Leak Mac details elsewhere |

## Data Flow

### Sync
1. Take a lock so that two syncs cannot overlap.
2. Ask Gmail for changes since the saved history ID. On HTTP 404, list emails since the last sync.
3. Give the model each new email's sender, subject and preview. When unsure, it answers "likely".
   Download the full email only for likely bills.
4. Check Gmail's authentication result, then convert the email or PDF to text.
   Open the PDF only if the email lacks the total or due date.
5. Extract JSON, validate it, and check whether the bill is already known.
6. Save the bill and message ID in one transaction, then notify if the bill is new.
7. Save the new history ID only after every message is stored or queued for retry.

**First import:** a broad Gmail search for "credit card" over the last 90 days narrows the list first,
because running the model on every old email could take hours. The same steps then follow.

llama-server starts only when there is something to process, and stops afterwards to free memory.

### Extraction output
```json
{
  "is_bill": true,
  "card_last4": "1234",
  "amounts": [{"currency": "INR", "total_due": "12500.00", "minimum_due": "625.00"}],
  "statement_date": "2026-12-01",
  "due_date": "2026-12-20"
}
```
Inside the model step, a grammar forces compact JSON with short names and "" for missing values; the
app then converts it to the form above, with null for missing. Code finds the evidence text by
locating each value in the source. A statement date that is not in the text, or equals the due date,
is dropped. Test results: `docs/model-tests.md`.

Known gap: if an email shows several balances, the model may pick the wrong one, and validation
cannot tell. Open question: how to flag these for review.

Validation compares normalised values, so `12,500.00` matches
`12500.00`, and `20 Dec 2026` matches `2026-12-20`.

### Is this bill new?
0. Card numbers are kept as the bank shows them, from 2 to 6 digits. `XX21` and `4821` from one sender
   are the same card if only one card fits. A number that is not in the text is dropped, and a bill
   without one is fine.
1. Same card, currency and due date as a saved bill: it is a repeat. Keep the first amounts,
   because a later reminder may show a reduced balance.
2. Otherwise, save it as a new bill.
3. Card, total due or due date missing: save what is known and send it to Needs review. A later email
   for the same card within 22 days fills in the gaps instead of making a second bill.
4. New sender: ask "Is this your card issuer?" once. Without a bank list, this is the main
   protection against fake bills from properly signed but unrelated domains.

### PDF statements

Opening a locked PDF is simple once the password is known. The app never guesses passwords.
1. Try the password saved for that sender or card.
2. If there is none, show the bill as "Amount is in the PDF", with a link to the email. Quote the
   email's own password instructions if it has any.
3. The user enters the password once, or types the amount and due date instead.
4. A saved password is reused for later statements. If it stops working, ask again.

Scanned, image-only PDFs are not read in version 1; the user types the values.

### Main page

**To pay: 12,200**

| Card | Total due | Minimum due | Last due date | |
|---|---|---|---|---|
| Card B 5678 | 8,000 | 400 | 24 Dec (in 3 days) | Mark as paid |
| Card C 9012 | 4,200 | 210 | 2 Jan (in 12 days) | Mark as paid |

**Paid (marked by you)**

| Card | Total due | Last due date | |
|---|---|---|---|
| Card A 1234 | 12,500 | 20 Dec | Undo |

An older bill left unmarked stays visible but is not added to the total once the same card has a
newer bill, because the new one normally includes the old balance.

## Integration Points

| System | Use | If it fails |
|---|---|---|
| Gmail API | Read-only OAuth, desktop client | Retry with backoff; if access is revoked, show "Reconnect Gmail" |
| llama-server | Grammar-limited JSON output on 127.0.0.1 | Restart once, then leave emails queued |
| Model host | One download, pinned version and checksum | Resume; reject a bad checksum |
| macOS | Keychain, launchd, notifications | `doctor` reports the problem and the fix |

**Gmail setup:** each user creates a Google project in Personal mode (`docs/gmail-setup.md`). Google
says this mode allows desktop apps and has no 7-day login expiry. Tested on 29 December 2026:
`gmail.readonly` works. Fallback: an External project set to
"In production", with an unverified-app warning.

## Components and Interfaces

```python
class MailSource:   # COMP-1; sample data uses the same interface
    def changes(self, cursor: str | None) -> tuple[list[MessageRef], str]: ...
    def preview(self, ref: MessageRef) -> Preview: ...
    def fetch(self, ref: MessageRef) -> RawEmail: ...

class LocalModel:
    def is_likely_bill(self, sender, subject, snippet) -> bool: ...              # COMP-8
    def read(self, received, sender, subject, text, source) -> Extraction: ...  # COMP-3

def problems(item, text, received) -> list[str]: ...             # COMP-4, checks.py
def find_bill(card_id, currency, due_date, received) -> Bill | None: ...  # COMP-5, db.py
def sync(db, source, model, pdf_password, notify) -> Report: ...  # joins the steps, sync.py
```

## Data Models

| Table | Main fields |
|---|---|
| cards | id, sender domain, last4, nickname |
| bills | id, card_id, currency, total_due, minimum_due, statement_date, due_date, received_at, marked_paid_at, source_id |
| evidence | bill_id, field, source (email or PDF), quote of about 160 characters at most, value as written |
| senders | domain, state (confirmed, rejected), decided_at |
| corrections | bill_id, field, value; also marks bills the user removed |
| processed_emails | message_id (unique), result, attempts, processed_at; sender and subject only for bills |
| review_items | id, source_id, bill_id, reason, resolved_at |
| settings | key, value |

- Amounts are whole numbers in the currency's smallest unit, never floats.
- Emails that are not likely bills leave only their message ID, never the subject or preview.
- Corrections are separate from extracted values and always win.
- Payment tables can be added later without changing these.

## Error Handling

- **One bad email:** record the error, retry on later syncs up to 3 times, then Needs review.
- **Unknown card:** ask the user to confirm it, and still show the bill in Needs review.
- **Locked or unreadable PDF:** show the bill without an amount and ask the user.
- **Failed migration:** back up the database first, and restore it on failure.

**Not built yet:** showing the exact quote behind each value (Requirement 2). For
now, the bill page shows the sender, subject and date, and links to the email in Gmail.

## Security Considerations

- Email is untrusted input. The model has no tools, and its output is validated and escaped.
- The web server binds to 127.0.0.1, checks the Host and Origin headers, and protects every
  change with a CSRF token.
- PDFs are parsed with size, page and time limits.
- Notifications leave out amounts by default, because they can appear on a locked screen.
- The database relies on macOS account permissions and FileVault; it is not separately encrypted.

## Testing Strategy

- **Finding bills:** many issuer styles, mixed with receipts, UPI alerts, offers, loan and utility
  bills, newsletters and fakes. A missed bill is the worst failure.
- **Reading bills:** amounts in the email, in an open PDF, in a locked PDF, and nowhere.
  Include text that tries to instruct the model.
- **Repeat bills:** statement, reminder and re-sent email produce one bill and one notification.
- **Sync:** crash halfway, repeat a message, expire the history, revoke access.
- **Privacy:** run with outbound network blocked except the allowed hosts.
- **Setup:** clean Mac, using only the README.

## Performance Targets

All provisional until measured in Phase 0:
- Preview check: under 2 seconds per email on an M4.
- Extraction: under 10 seconds per email on an M4.
- Main page: under 500 ms.
- Sync with no new emails: under 5 seconds, without loading the model.

## Deployment

Runs directly on macOS, without Docker, so that it can use the GPU, Keychain and launchd.
- App data: `~/Library/Application Support/card-bills/`
- Commands: `card-bills setup | open | sync | auto | doctor | update | uninstall`. Update and uninstall close
  the web page first, and refuse to start while email is being checked.
- `install.sh` gets uv if needed, installs the app, and opens `/setup` in the browser.
- Setup downloads the official llama.cpp build b9610 and the model, both pinned by checksum. No
  Homebrew needed.
- "Card Bills" in the Applications folder of the user's home opens the page without Terminal, and stops
  30 minutes after it was last used.
