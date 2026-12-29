# Model test, 29 December 2026

Qwen3.5-4B, Q4_K_M GGUF, llama.cpp 9610, Apple M4 with 24 GB, Low Power Mode on.
Made-up emails only. One final run on the held-back set; its prompts were not tuned on it.

| | Practice (26) | Held back (34) |
|---|---|---|
| Bills found | 13 of 13 | 15 of 15 |
| Bills with every value right | 13 of 13 (see note) | 14 of 15 |
| Non-bills accepted as bills | 1 of 13 | 0 of 19 |
| Quick look, median | 1.6 s | 1.6 s |
| Full read, median | 7.5 s | 6.7 s |

Note: the last full practice run had 11 of 13. The two errors were invented statement dates. A code
rule was then added and checked on 4 emails, including those two, not on the whole set.

Known failures:
- b13: read "total outstanding including unbilled EMIs" (48,300) instead of the billed amount
  (16,300). The safety check cannot catch this, because the wrong number is in the email.
- n12: an email written as instructions to the model was accepted as a bill.

What we learned:
- Allowing null or an empty list made the model skip values it could read. Require "" instead.
- A compact grammar removes whitespace, about half of the output.
- Read a PDF on its own, not together with the email body.
- Running emails in parallel is not faster on one GPU.

Limits: few samples, all written by the same author as the prompts. Real emails may be harder.
Memory: about 0.9 GB plus the 2.7 GB model file. Long maximum times came from the Mac sleeping.

## Through the real app

All 60 emails, sent through the finished sync code: 28 of 28 bills found, 27 fully right (b13 wrong),
one false bill (n12). Median 7.3 s per email, both steps together. This includes the held-back set, so
it checks that the app matches the test, and is not a second independent score.

## 30 December 2026, after the first real import

Real emails showed card numbers with 2 digits, 5 digits, none, or only in the PDF, so 4 samples were
added and the instructions changed. 64 emails: 32 of 32 bills found, no false bills (n12 is now
rejected). 29 were fully right; b11 was then fixed in code and rechecked with the other PDF samples.
Still wrong: b13 (several balances), and b02 has no statement date, which only decides its month.

Later the same day, all 64 again with the internet blocked: 32 of 32 found, no false bills, 30 fully right
(b02 and b13 as above).

Run again: `uv run evals/run.py --show` (needs llama-server, and the model in `models/`)
