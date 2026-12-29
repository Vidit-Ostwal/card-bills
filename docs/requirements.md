# Requirements

## Introduction

Card Bills is an open-source app that tells the user when a new credit card bill arrives by
email, how much it is, and the last due date. It reads Gmail and runs a local LLM on the user's
own computer. The user marks bills as paid; detecting payments is postponed, see `later.md`.

Numbers marked (provisional) are targets to confirm in Phase 0.

## Glossary

- **Issuer**: the bank or company that issued a card.
- **Bill**: one card's statement for one billing period and currency.
- **Total due / minimum due**: the full amount, and the least the issuer accepts by the due date.
- **Likely bill**: an email that looks like a card bill from its sender, subject and preview.
- **Confirmed sender**: an email domain the user has confirmed as their card issuer.
- **Evidence**: the short piece of email text that an extracted value came from.
- **Sync**: one run that fetches and processes new emails.

## Requirements

### Requirement 1: Know about new bills

**User Story:** As a card holder, I want to be told when a new bill arrives, so that I do not have to search my email.

#### Acceptance Criteria
1. WHEN a new bill is saved, THE app SHALL send one local notification saying that a bill arrived.
2. THE app SHALL treat repeat emails and reminders for the same bill as one bill.
3. THE first import SHALL send one summary, not a notification per old bill.

### Requirement 2: See bills by month

**User Story:** As a card holder, I want a simple page of my bills, so that I can see what to pay and by when.

#### Acceptance Criteria
1. THE main page SHALL show, for a chosen month, each bill's card, total due, minimum due and due date.
2. THE main page SHALL place a bill in the month of its statement date, or the month its email arrived if there is none.
3. THE main page SHALL list bills to pay by due date, and mark those whose due date has passed.
4. THE main page SHALL show the total to pay, using only each card's latest bill and leaving out bills marked paid.
5. WHEN the user opens a bill, THE app SHALL show the evidence for its values.
6. IF Gmail is disconnected or the last successful sync is over 24 hours old, THEN THE page SHALL show a warning.

### Requirement 3: Read bills from emails

**User Story:** As a card holder, I want bill details read automatically, so that I do not type them in.

#### Acceptance Criteria
1. THE app SHALL use the local LLM, not regex or per-bank rules, to find bills and read their values.
2. THE app SHALL extract card digits, total due, minimum due, currency, statement date and due date where present.
3. IF the total due, due date or card is missing or not in the source text, THEN THE app SHALL send the bill to Needs review.
4. WHERE details are only in a PDF, THE app SHALL read it locally, asking the user once for its password if it is locked.
5. IF the PDF cannot be read, THEN THE app SHALL still show the bill, with a link to the email and a way to type the amount and due date.
6. On sample emails, THE app SHALL find every bill, and get every field right on at least 95% of them (provisional).

### Requirement 4: Review and correct

**User Story:** As a card holder, I want to fix mistakes, so that the page stays correct.

#### Acceptance Criteria
1. THE app SHALL list uncertain bills with their evidence.
2. THE user SHALL be able to confirm, edit or dismiss a bill.
3. THE app SHALL NOT overwrite a user's correction during a later sync.

### Requirement 5: Read Gmail safely

**User Story:** As a user, I want limited Gmail access, so that the app cannot change or misuse my email.

#### Acceptance Criteria
1. THE app SHALL request only read-only Gmail access.
2. THE app SHALL read only the sender, subject and preview of new emails, and download full content only for likely bills.
3. THE app SHALL reject emails that fail sender authentication.
4. WHEN a bill comes from a new sender, THE app SHALL ask the user to confirm the sender before treating the bill as genuine.
5. THE app SHALL store the Gmail token and PDF passwords in the system keychain.

### Requirement 6: Stay up to date automatically

**User Story:** As a user, I want new emails picked up without my help, so that the page is always current.

#### Acceptance Criteria
1. THE app SHALL sync every 15 minutes while the computer is awake, and after it wakes.
2. THE app SHALL process each email once, including after a crash or a full re-sync.

### Requirement 7: Keep data private

**User Story:** As a user, I want my financial data to stay on my computer, so that nobody else receives it.

#### Acceptance Criteria
1. THE app SHALL connect only to Google, the model download host and the update source.
2. THE app SHALL NOT send email content, bill data or usage data to any of them.
3. THE web page SHALL be reachable only from the same computer and SHALL reject requests from other sites.
4. THE app SHALL store short evidence, not full emails, and SHALL keep private data out of logs.
5. THE user SHALL be able to delete all data and credentials with one action.

### Requirement 8: Easy setup

**User Story:** As a new user, I want to install this without technical help, so that I can actually use it.

#### Acceptance Criteria
1. THE README SHALL need only one install command; all later steps SHALL happen in the browser.
2. THE setup SHALL check chip, memory and disk space before downloading the model.
3. IF the model download is interrupted, THEN THE setup SHALL resume it, and SHALL verify the finished file.
4. THE user SHALL be able to try sample data before connecting Gmail.
5. THE setup SHALL guide each Gmail step with a direct link and test the connection.
6. A new user SHALL finish setup in 15 minutes, excluding the model download (provisional).
7. THE app SHALL provide doctor, update and uninstall commands; doctor output SHALL contain no private data.

### Requirement 9: Work with any card issuer

**User Story:** As a user, I want my cards to work whatever bank issued them, so that I do not wait for support to be added.

#### Acceptance Criteria
1. THE app SHALL NOT need a list of banks or any setup per bank.
2. THE sample emails SHALL cover many issuer styles, and SHALL include styles held back until the final test.

### Requirement 10: Mark as paid

**User Story:** As a card holder, I want to mark a bill as paid, so that my list shows only what is left.

#### Acceptance Criteria
1. WHEN the user clicks "Mark as paid", THE app SHALL move the bill to the month's Paid list and update the total.
2. THE user SHALL be able to undo this.
3. THE app SHALL show that "Paid" was set by the user, and SHALL NOT set it by itself.
4. THE app SHALL keep the mark after later syncs and reminder emails.
