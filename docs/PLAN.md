# Card Bills

An open-source, local app that finds new credit card bills in your email and shows the amount
and last due date. Anyone should be able to install it from GitHub without help.

This is the short overview. Details: `requirements.md`, `design.md`, `tasks.md`.
Postponed work: `later.md`.

## Version 1
1. Notice when a new credit card bill arrives by email.
2. Read the card, total due, minimum due and due date.
3. Notify the user and show the bill on a local web page, grouped by month.
4. Let the user mark a bill as paid, which moves it out of the to-pay list.

The app does **not** check payments itself. "Paid" always means that the user said so.

## Rules
- Email content and bill data stay on the user's computer. No cloud LLMs, no telemetry.
- The LLM only turns an email into JSON. Normal code checks the result.
- Works with any card issuer: no bank list, and no per-bank rules or regex to read emails.
- If a value is uncertain, ask the user instead of guessing.
- Nothing is specific to one person: cards, currency and paths are configuration.
- Development uses made-up emails. Real emails are never shared with a cloud assistant.

## How it works
Gmail (read-only) -> LLM reads sender, subject and preview -> likely bills only: LLM reads the
full email, or its PDF -> checks -> SQLite -> notification and web page

## Parts
1. **Setup:** one install command, then a browser guide: system check, model download,
   sample data, Gmail connection, card confirmation, 3-month import.
2. **Data:** a check every 15 minutes that finds and saves new bills.
3. **Web:** bills by month, items to review, and settings.

First release: Apple Silicon Macs.

## Build order
0. Test the risks: model accuracy, and Gmail Personal mode.
1. Data path on made-up emails.
2. Web page.
3. Real Gmail, background check and notifications.
4. Setup flow.
5. Launch.

## Open
- How well does the model pick out bills from subject and preview alone?
- How often is the amount only in a PDF?
