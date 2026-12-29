# Implementation Plan

## Project Boundaries

- **Must Have:** everything in `requirements.md`, on Apple Silicon Macs.
- **Nice to Have:** shared Google sign-in, Linux and Windows.
- **Out of Scope:** detecting payments (see `later.md`), cloud LLMs, hosted version.

## Deliverables

| Phase | Result | Success Criteria |
|---|---|---|
| 0 | Two risks answered | Go or change decision recorded for model and Gmail |
| 1 | Data path on samples | Sample emails become correct bills in SQLite |
| 2 | Web page | Bills visible and correctable with sample data |
| 3 | Real Gmail | Every bill from the last 3 months found |
| 4 | Setup flow | Works on a clean Mac |
| 5 | Public release | New user succeeds using only the README |

## Tasks

- [ ] 0. Test the risks

  - [x] 0.1 Write about 60 made-up emails with expected answers
    - Bills in many issuer styles, some with the amount only in a PDF, some locked
    - Receipts, UPI alerts, offers, loan and utility bills, newsletters and fakes
    - Hold back some styles for the final test
    - _Requirements: REQ-3, REQ-9_
    - _Components: COMP-3, COMP-8_
    - _Dependencies: none_
  - [x] 0.2 Measure Qwen3.5-4B on them
    - Done: 28 of 28 bills found; see `docs/model-tests.md`
    - Test both steps: finding likely bills from previews, then reading values
    - Report bills missed, false bills, accuracy per field, time and memory
    - Compare another model if below target
    - _Requirements: REQ-3_
    - _Components: COMP-3_
    - _Dependencies: 0.1_
  - [x] 0.3 Test Gmail Personal mode (user creates the Google project)
    - Steps: `docs/gmail-setup.md`. Read-only access works; the 8-day login check is due 6 January 2027
    - Confirm read-only access works; time the steps; check login still works after 8 days
    - _Requirements: REQ-5, REQ-8_
    - _Components: COMP-1_
    - _Dependencies: none_
  - [ ] 0.4 Record results and update `design.md`
    - Done except the 8-day login check on 6 January 2027
    - _Requirements: REQ-3, REQ-5_
    - _Components: COMP-1, COMP-3_
    - _Dependencies: 0.2, 0.3 (the 8-day check may finish later)_

- [x] 1. Build the data path

  - [x] 1.1 Project skeleton, tests, database and migrations
    - _Requirements: REQ-6_
    - _Components: COMP-5_
    - _Dependencies: 0.2_
  - [x] 1.2 Finder: pick likely bills from previews
    - _Requirements: REQ-3, REQ-5, REQ-9_
    - _Components: COMP-8_
    - _Dependencies: 1.1_
  - [x] 1.3 Parser: sender check, HTML, open and locked PDFs
    - _Requirements: REQ-3, REQ-5_
    - _Components: COMP-2_
    - _Dependencies: 1.2_
  - [x] 1.4 Extractor, validator and repeat-bill check
    - _Requirements: REQ-1, REQ-3_
    - _Components: COMP-3, COMP-4_
    - _Dependencies: 1.1_
  - [x] 1.5 Full sync on sample emails, including crash and repeat tests
    - _Requirements: REQ-1, REQ-6_
    - _Components: COMP-1, COMP-5_
    - _Dependencies: 1.3, 1.4_

- [ ] 2. Build the web page

  - [x] 2.1 Local server with Host, Origin and CSRF checks
    - _Requirements: REQ-7_
    - _Components: COMP-6_
    - _Dependencies: 1.1_
  - [x] 2.2 Bills by month, bill details, Mark as paid and Undo
    - _Requirements: REQ-2, REQ-10_
    - _Components: COMP-6_
    - _Dependencies: 1.5, 2.1_
  - [x] 2.3 Needs review, corrections, sender confirmation and PDF password
    - _Requirements: REQ-3, REQ-4, REQ-5_
    - _Components: COMP-6_
    - _Dependencies: 2.2_
  - [x] 2.4 Settings and sample-data mode
    - _Requirements: REQ-8, REQ-9_
    - _Components: COMP-6_
    - _Dependencies: 2.2_
  - [x] 2.5 Show the exact line of the email behind each value
    - Code finds the line, not the model, so a quote cannot be made up
    - Bills saved earlier get their quotes at the next check, without running the model
    - _Requirements: REQ-2_
    - _Components: COMP-4, COMP-6_
    - _Dependencies: 2.2_

- [ ] 3. Connect real Gmail

  - [x] 3.1 Sign-in and Keychain storage
    - _Requirements: REQ-5_
    - _Components: COMP-1, COMP-9_
    - _Dependencies: 0.3, 1.5_
  - [x] 3.2 Incremental sync and full-search fallback
    - _Requirements: REQ-6_
    - _Components: COMP-1_
    - _Dependencies: 3.1_
  - [ ] 3.3 Import 3 months; user checks every bill was found
    - Done: 318 emails that mention a credit card. 37 bills from 10 senders, 15 repeats
    - Running: every other email since 1 October 2026 (3,079)
    - Waiting: the user's check for missing, wrong and false bills
    - Run locally; share only counts and redacted errors
    - _Requirements: REQ-3_
    - _Components: COMP-3, COMP-4_
    - _Dependencies: 2.3, 3.2_
  - [ ] 3.4 Background sync and new-bill notifications
    - Built and scheduled; still to confirm: a full scheduled check, once the first import is done
    - _Requirements: REQ-1, REQ-6_
    - _Components: COMP-9_
    - _Dependencies: 3.2_
  - [ ] 3.5 Reduce the bills that need checking by hand
    - First import: 25 of 37 bills have a question besides the sender
    - Card number 23 (14 missing, 9 not in the email), total 7, due date 7, locked PDF 6
    - Also: emails that show several balances (b13 in `docs/model-tests.md`)
    - Card numbers fixed: 2 to 6 digits, none, or only in the PDF. Invented numbers are dropped
    - Still to do: re-read the 23 real emails, and look at the 4 that show 4 digits
    - _Requirements: REQ-3, REQ-4_
    - _Components: COMP-3, COMP-4_
    - _Dependencies: 3.3_

- [ ] 4. Build setup

  - [x] 4.1 Install command and system check
    - `install.sh`; tested in an empty home folder without Homebrew or uv
    - Before launch: make the GitHub project public, then test the `curl` command
    - _Requirements: REQ-8_
    - _Components: COMP-7_
    - _Dependencies: 2.4_
  - [x] 4.2 Model download with resume and checksum
    - _Requirements: REQ-8_
    - _Components: COMP-7_
    - _Dependencies: 4.1_
  - [ ] 4.3 Guided Gmail, card confirmation and first import
    - Built. Still to do: one real run through every step on another Mac or user account
    - _Requirements: REQ-5, REQ-8_
    - _Components: COMP-6, COMP-7_
    - _Dependencies: 3.4, 4.1_
  - [x] 4.4 Doctor, update, uninstall and delete all data
    - _Requirements: REQ-7, REQ-8_
    - _Components: COMP-7, COMP-9_
    - _Dependencies: 4.1_

- [ ] 5. Launch

  - [ ] 5.1 README, licence, privacy page and issue template
    - Done: README, MIT licence, privacy page. Left: issue template
    - _Requirements: REQ-8, REQ-9_
    - _Components: COMP-7, COMP-8_
    - _Dependencies: 4.3_
  - [x] 5.2 Network, security and git-history checks
    - 30 December 2026: all samples pass with the internet blocked; reading Gmail contacts only Google;
      no private data in history; no known vulnerabilities. Fixed: a crafted address could imitate a verified sender
    - _Requirements: REQ-7_
    - _Components: COMP-6_
    - _Dependencies: 4.4_
  - [ ] 5.3 Someone new installs it on a clean Mac
    - _Requirements: REQ-8_
    - _Components: COMP-7_
    - _Dependencies: 5.1, 5.2_
  - [ ] 5.4 Record the launch video with sample data, then publish
    - _Requirements: REQ-7, REQ-8_
    - _Components: COMP-6_
    - _Dependencies: 5.3_
