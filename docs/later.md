# Later: Payment Tracking

Not part of version 1. This keeps the design we already worked out for deciding whether a bill
has been paid. Requirement numbers here refer to the earlier draft.

Extra pieces it needs:
- Emails from bank accounts and payment apps, not only card issuers.
- Tables: payments, payment_links, payee_rules, notices.
- Tests with many UPI emails, measuring noise mistaken for a payment.

## Design

### Linking payments to bills

| Evidence | Example | Result |
|---|---|---|
| Issuer confirms it | "Payment received for card ending 1234" | Linked |
| Confirmed payee | UPI to an ID the user already tied to this card | Linked |
| Likely card payment | Card bill app or biller as payee, or amount equals what is left on one open bill | Suggested, not counted |
| None of these | Shops, people, purchases made with the card | Noise, details discarded |

- An equal amount alone is never enough to link, because unrelated payments can match by chance.
- A card bill app can pay any card, so its payee ID identifies a card payment but not which card.
- A debit and an issuer confirmation with the same reference, or the same amount within 3 days,
  are merged. If more than one pairing is possible, the user decides.
- A reversal cancels its debit.
- A payment can be split across bills by the user.

### Matching rules
1. A payment belongs to the latest bill for that card and currency dated before the payment.
2. A payment dated on the statement date is ambiguous and goes to Needs review.
3. The same reference number means the same payment. Two emails of the same kind with the same
   card, amount and nearby date, but no reference, are a possible duplicate and go to Needs review.
4. Refunds and cashback are not payments.

Status, first match wins:

| Status | Rule |
|---|---|
| Paid | User marked it paid, total due is zero or less, or payments cover the total due |
| Needs review | An unresolved item could change this bill |
| Carried over | A newer bill exists for this card and currency |
| Overdue | Issuer sent an overdue notice, or user confirmed it |
| Partly paid | Payments are above zero but below the total due |
| Due | No payment found, and the due date has not passed |
| No payment found | No payment found, and the due date has passed |

"Carried over" exists because a new statement normally includes the old unpaid balance. For the
same reason, "left to pay now" adds up only the latest bill per card, never every month.

### Monthly view

| Card | Billed | Paid | Difference | Due | Status |
|---|---|---|---|---|---|
| Card A 1234 | 12,500 | 12,500 | 0 | 20 Dec | Paid |
| Card B 5678 | 8,000 | 5,000 | 3,000 left | 24 Dec | Partly paid |
| Card C 9012 | 4,200 | 0 | 4,200 left | 2 Jan | Needs review: possible payment of 4,200 |

Overpayment shows as "extra". Suggested payments never reduce the amount left.

## Requirements

### Was Requirement 2: Correct, honest status

**User Story:** As a card holder, I want statuses I can trust, so that I never miss a bill because the app guessed.

#### Acceptance Criteria
1. THE app SHALL decide status with fixed rules, never with the LLM.
2. THE app SHALL show Paid only when payments cover the total due, the total due is zero or less, or the user marked it paid.
3. IF payments cover only part of the total due, THEN THE app SHALL show Partly paid.
4. IF the due date has passed and no payment was found, THEN THE app SHALL show No payment found.
5. THE app SHALL show Overdue only when the issuer says so or the user confirms it.
6. THE app SHALL count a payment only once, even when several emails mention it.

### Was Requirement 10: Link payments to bills

**User Story:** As someone who makes many UPI payments, I want the app to pick out the ones that paid a card bill, so that I do not search for them myself.

#### Acceptance Criteria
1. WHEN the issuer confirms a payment for a known card, THE app SHALL link it automatically.
2. WHEN a debit goes to a payee the user has confirmed for that card, THE app SHALL link it automatically.
3. IF a debit only looks like a card payment, THEN THE app SHALL suggest the link and SHALL NOT count it until the user confirms.
4. WHEN the user confirms a link, THE app SHALL offer to remember the payee.
5. THE app SHALL treat a debit and the issuer's confirmation of it as one payment.
6. IF a payment could belong to more than one bill, THEN THE app SHALL ask the user.
7. THE app SHALL keep no amount, payee or text from noise emails, only the ID needed to skip them later.
8. On sample emails, THE app SHALL find every bill and SHALL link no noise automatically (provisional).
