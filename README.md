# Card Bills

Card Bills finds the credit card bills in your Gmail and shows what you owe and when it is due. A small
AI model reads the emails **on your own Mac**, so they are not sent to any AI service.

![Card Bills with made-up bills: the total to pay, then each card with its due date and a Mark as paid button](docs/screenshot.png)

- Shows each bill's total, minimum and due date, month by month.
- Works from what the email says, not from a list of banks. It also reads PDF statements, including
  ones that need a password.
- Shows the line of the email behind each value, so you can check it.
- Looks for new bills every 15 minutes and notifies you.
- Lets you mark a bill as paid. It does not make payments or detect them.

## Install

You need a Mac with an Apple chip, macOS 14 or later, 8 GB of memory, 4 GB of free disk space and a
Gmail account.

```sh
curl -LsSf https://raw.githubusercontent.com/Vidit-Ostwal/card-bills/main/install.sh | sh
```

You can [read the script](install.sh) first. It installs into your home folder and does not ask for your
password. Your browser then opens a setup page with four steps:

1. Check that your Mac is supported.
2. Download the model (2.7 GB, once).
3. Connect Gmail. You create your own Google app, so nobody else is involved. This is the longest step,
   and the page shows what to click. [More detail](docs/gmail-setup.md)
4. Find your bills. The first check covers the last 90 days.

To look around before connecting anything, choose **Look around with sample data first**.

Afterwards, open **Card Bills** from the Applications folder in your home folder.

## Check what it finds

The model can make mistakes. It can miss a bill, or pick the wrong amount when an email shows several
balances. So Card Bills:

- keeps an amount or date only if it appears in the email or PDF, and asks you about anything missing
- asks you to confirm each new sender

Do not rely on it as your only reminder to pay. On 64 made-up emails it found all 32 bills, and got
every detail right on 30 of them. Real emails can be harder. [Full results](docs/model-tests.md)

## Privacy

Your emails, bills and passwords stay on your Mac. Card Bills has no server, no account and no tracking.
It can read your Gmail, but cannot send, change or delete anything. [What it stores and connects to](docs/PRIVACY.md)

## Commands

| Command | What it does |
|---|---|
| `card-bills open` | Open your bills |
| `card-bills sync` | Look for new bills now |
| `card-bills auto off` | Stop the automatic checks. `on` starts them again |
| `card-bills doctor` | Find problems |
| `card-bills update` | Install the newest version |
| `card-bills uninstall` | Remove the app and its data |

## Get help

Run `card-bills doctor`, then [open an issue](https://github.com/Vidit-Ostwal/card-bills/issues) with what it
prints. It contains nothing private. Please do not post real emails, statements or card numbers.

## Work on the code

You need [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/Vidit-Ostwal/card-bills
cd card-bills
uv run pytest
uv run card-bills open --sample
```

[design.md](docs/design.md) explains how it works. Use only made-up emails in tests.

## Licence

[MIT](LICENSE). Setup also downloads [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (Apache 2.0) and
[llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT), which have their own licences.
