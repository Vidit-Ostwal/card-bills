"""Model test: made-up emails go through the real sync, and the saved bills are compared with the answers.

Usage: uv run evals/run.py --split dev|held [--only b01 n02] [--model PATH] [--show]
Each email gets its own empty database, so that repeats do not hide mistakes.
"""
import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "evals"), str(ROOT / "tests")]
from helpers import FakeMail, make_email, make_pdf  # noqa: E402
from samples import S  # noqa: E402

from card_bills.checks import to_minor  # noqa: E402
from card_bills.db import Database  # noqa: E402
from card_bills.model import LocalModel  # noqa: E402
from card_bills.sync import sync  # noqa: E402


def run_one(s, model, folder):
    mail = FakeMail()
    pdf = make_pdf(s.pdf, s.pdf_password) if s.pdf else None
    mail.add(s.id, s.received, make_email(s.sender, s.subject, s.body, pdf=pdf))
    db = Database(folder / f"{s.id}.db")
    report = sync(db, mail, model, pdf_passwords=lambda domain, last4: [s.pdf_password])
    rows = db.all("SELECT b.*, c.last4 FROM bills b JOIN cards c ON c.id = b.card_id")
    reasons = [r["reason"] for r in db.all("SELECT DISTINCT reason FROM review_items WHERE resolved_at IS NULL AND reason != 'new_sender'")]
    db.close()
    got = None
    if rows:
        got = {"last4": rows[0]["last4"] or None, "statement_date": rows[0]["statement_date"], "due_date": rows[0]["due_date"],
               "amounts": sorted([r["currency"], r["total_due"], r["minimum_due"]] for r in rows if r["currency"])}
    return got, reasons, report.results[s.id], bool(mail.fetched)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "held"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--model", default=str(ROOT / "models/Qwen3.5-4B-Q4_K_M.gguf"))
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    rows = [s for s in S if (not a.split or s.split == a.split) and (not a.only or s.id in a.only)]
    missed, false, wrong, flagged, opened, times = [], [], {}, {}, [], []
    with tempfile.TemporaryDirectory() as tmp, LocalModel(a.model) as model:
        model.start()
        for s in rows:
            t = time.monotonic()  # does not count time asleep on macOS
            got, reasons, result, was_opened = run_one(s, model, Path(tmp))
            times.append(time.monotonic() - t)
            if was_opened and not s.is_bill:
                opened.append(s.id)
            if s.is_bill and not got:
                missed.append(f"{s.id}:{result}")
            elif got and not s.is_bill:
                false.append(s.id)
            elif got:
                want = {"last4": s.last4, "statement_date": s.statement_date, "due_date": s.due_date,
                        "amounts": sorted([c, to_minor(x, c), to_minor(y, c)] for c, x, y in s.amounts)}
                bad = {k: {"expected": want[k], "got": got[k]} for k in want if want[k] != got[k]}
                if bad:
                    wrong[s.id] = bad
                if reasons:
                    flagged[s.id] = reasons
    bills = sum(s.is_bill for s in rows)
    print(f"{len(rows)} emails: {bills} bills, {len(rows) - bills} others")
    print(f"missed bills:        {missed or 'none'}")
    print(f"false bills:         {false or 'none'}")
    print(f"bills fully right:   {bills - len(missed) - len(wrong)} of {bills}")
    print(f"wrong values:        {sorted(wrong) or 'none'}")
    print(f"asked user to check: {flagged or 'none'}")
    print(f"others opened:       {opened or 'none'}")
    print(f"seconds per email:   median {statistics.median(times):.1f}, max {max(times):.1f}")
    if a.show and wrong:
        print(json.dumps(wrong, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
