# Privacy

Card Bills runs on your Mac. It has no server, no account and no tracking, and its author cannot see
your data.

## What it reads

You give it read-only access to Gmail. It cannot send, change or delete email.

1. For each email it checks, it gets the sender, subject and Gmail's short preview.
2. If that looks like a card bill, it gets the whole email and any PDF attached.

The first check covers emails from the last 90 days that mention a credit card. Later checks cover all new
email. You can also choose to check every email from a date you pick.

The model that reads them runs on your Mac.

## What it saves on your Mac

| What | Where |
|---|---|
| Bills: amounts, dates, the card digits shown in the email, and the names you give cards | Database |
| Bill emails: sender, subject, and up to four short quotes showing where the values came from | Database |
| Other emails: only Gmail's ID and the result, so they are not checked twice | Database |
| Senders you confirmed or rejected | Database |
| Gmail login and PDF passwords | macOS keychain |

It does not save full emails or PDFs. Rejecting a sender deletes its bills, and their senders and subjects.

The database is in `~/Library/Application Support/card-bills`. Only your Mac user account can open it, but
Card Bills does not encrypt it. FileVault, in System Settings, encrypts your whole disk. Before some
updates the app keeps a copy of the database in the same folder.

## What it connects to

| Service | When | Why |
|---|---|---|
| Google | Each check | Read your email |
| Hugging Face | Setup | Download the model |
| GitHub | Install, setup and update | Download the app and the model engine |
| Astral and PyPI | Install and update | Download uv, Python and the libraries the app uses |

These services can see your internet address, as with any download. Only Google is involved with your
email, and it already has it. The Google app you create belongs to you.

The web page works only on your own Mac and loads nothing from the internet. If other people are logged in
to the same Mac with their own accounts, they could open it while it is running. Notifications name the card
or sender but never the amount, because they can appear on a locked screen.

## How to delete everything

- **Delete the data, keep the app:** open Settings and choose **Erase now**.
- **Remove both:** run `card-bills uninstall`.

Both delete your bills, the copies of the database, your PDF passwords and the Gmail login. Then remove the
app's access at <https://myaccount.google.com/connections>. Backups you made yourself, such as Time Machine,
are not changed.
