"""Answers the question the manual run showed matters most: has this bill
already been paid, and what should happen to it now?

Bills don't say "paid". A payment only shows up on the account page of a
LATER bill. So we collect every payment seen on any bill, match each one to
the bill it settled, and give every document a payment status with the
evidence ("paid 15/03/2025, shown on bill 20010472005 page 3").

Recommendation per document:
  pay        -> unpaid, payable, and we know the account pays by transfer
  hold       -> unpaid but we can't safely say pay (e.g. Direct Debit unknown)
  do_not_pay -> already paid, cancelled, or a credit note
  none       -> collected automatically by Direct Debit
"""
import json
from datetime import date, timedelta
from pathlib import Path

from .money import pence_to_str


def load_accounts(path: str | None) -> dict:
    """Per-account settings, e.g. {"7042861": {"payment_method": "direct_debit"}}."""
    if not path or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text()).get("accounts", {})


def _fmt(d: str) -> str:
    return date.fromisoformat(d).strftime("%d/%m/%Y")


def assign_payment_status(docs: list[dict], as_of: date, accounts: dict | None = None) -> list[dict]:
    """Mutates docs (adds doc["payment"]); returns account-level flags."""
    accounts = accounts or {}
    account_flags = []
    live = [d for d in docs if d["document"].get("status") not in ("duplicate", "rejected", "needs_review")
            and d["document"].get("period")]

    # Every payment seen on any account page, once each
    seen = {}
    for d in sorted(live, key=lambda x: x["document"].get("issue_date") or ""):
        for t in d.get("account", {}).get("transactions", []):
            if t["type"] != "payment":
                continue
            key = (d["document"].get("account_number"), t["date"], abs(t["amount_pence"]))
            seen.setdefault(key, {"date": t["date"], "pence": abs(t["amount_pence"]),
                                  "account": d["document"].get("account_number"),
                                  "seen_on": d["document"]["document_number"], "page": t["source"]["page"]})
    payments = sorted(seen.values(), key=lambda p: p["date"])

    payable = sorted(
        (d for d in live if d["document"]["document_type"] == "invoice"
         and d["document"]["status"] in ("current", "replacement")),
        key=lambda d: (d["document"].get("issue_date") or "", d["document"]["document_number"]),
    )
    matched = set()
    for p in payments:
        for d in payable:
            if id(d) in matched or d["document"].get("account_number") != p["account"]:
                continue
            due = d["account"].get("amount_due_pence")
            if due == p["pence"] and (d["document"].get("issue_date") or "") <= p["date"]:
                matched.add(id(d))
                d["payment"] = {
                    "status": "paid", "paid_on": p["date"], "paid_pence": p["pence"],
                    "seen_on": f"Bill {p['seen_on']}, page {p['page']}",
                    "evidence": f"Payment of {pence_to_str(p['pence'])} on {_fmt(p['date'])} shown on bill "
                                f"{p['seen_on']} page {p['page']}.",
                    "recommendation": "do_not_pay", "reason": "Already paid.", "question": None,
                }
                p["matched"] = True
                break
    for p in payments:
        if not p.get("matched"):
            account_flags.append({
                "code": "UNMATCHED_PAYMENT", "severity": "warning", "field": None, "expected": None,
                "found": p["pence"],
                "message": f"A payment of {pence_to_str(p['pence'])} on {_fmt(p['date'])} (shown on bill {p['seen_on']}) "
                           "doesn't match any bill we have.",
                "action": "Check whether it paid a bill we haven't received, or part of a balance.",
            })

    # How does this account pay? Settings first, then a hint from the pattern.
    on_due_date = [d for d in payable if d.get("payment", {}).get("paid_on")
                   and d["payment"]["paid_on"] == d["document"].get("due_date")]
    paid_count = sum(1 for d in payable if d.get("payment"))
    dd_hint = paid_count >= 3 and len(on_due_date) == paid_count

    for d in live:
        doc, acct = d["document"], d["document"].get("account_number")
        method = accounts.get(acct, {}).get("payment_method", "unknown")
        if d.get("payment"):
            continue
        if doc["document_type"] == "credit_note":
            d["payment"] = {"status": "credit", "recommendation": "do_not_pay", "paid_on": None, "paid_pence": None,
                            "reason": f"Credit note. It cancels bill {doc['links'].get('cancels')}, so nothing is paid.",
                            "evidence": None, "question": None}
            continue
        if doc["status"] == "cancelled":
            d["payment"] = {"status": "cancelled", "recommendation": "do_not_pay", "paid_on": None, "paid_pence": None,
                            "reason": (f"Cancelled by credit note {doc['links']['cancelled_by']}"
                                       + (f" and replaced by bill {doc['links']['replaced_by']}." if doc["links"].get("replaced_by") else ".")
                                       if doc["links"].get("cancelled_by")
                                       else f"Replaced by bill {doc['links'].get('replaced_by')}. We haven't received the credit note."),
                            "evidence": None, "question": None}
            continue
        # A later bill that shows nothing owing from before means this one was settled,
        # even if we never saw the payment itself (e.g. the bill in between is missing).
        later_clear = sorted(
            (x for x in live if x is not d and x["document"].get("account_number") == acct
             and x["document"]["document_type"] == "invoice"
             and (x["document"].get("issue_date") or "") > (doc.get("issue_date") or "")
             # nothing owing, or in credit: an overpayment carries forward as a credit, it doesn't unpay the bill
             and x["account"].get("balance_brought_forward_pence") is not None
             and x["account"]["balance_brought_forward_pence"] <= 0
             and x["account"].get("previous_balance_pence") is not None
             # a later bill whose own balance doesn't add up is no proof the earlier one was paid
             and not any(f["code"] == "BALANCE_DOES_NOT_ROLL" for f in x["validation"]["flags"])),
            key=lambda x: x["document"]["issue_date"],
        )
        if later_clear:
            x = later_clear[0]
            d["payment"] = {
                "status": "settled", "recommendation": "do_not_pay", "paid_on": None, "paid_pence": None,
                "reason": "Settled.",
                "evidence": f"Bill {x['document']['document_number']} (issued {_fmt(x['document']['issue_date'])}) "
                            "shows nothing owing from earlier bills (balance brought forward "
                            + (f"{pence_to_str(-x['account']['balance_brought_forward_pence'])} in credit)."
                               if x["account"]["balance_brought_forward_pence"] < 0 else "£0.00)."),
                "question": None,
            }
            continue
        due = doc.get("due_date")
        amount = d["account"].get("amount_due_pence")
        overdue = bool(due and date.fromisoformat(due) < as_of)
        base = {"status": "overdue_no_payment_shown" if overdue else "due", "paid_on": None, "paid_pence": None,
                "days_overdue": (as_of - date.fromisoformat(due)).days if overdue else 0,
                "evidence": "Payments only appear on the next bill's account page, and we don't have a later bill yet."}
        if method == "direct_debit":
            d["payment"] = {**base, "recommendation": "none", "question": None,
                            "reason": f"Collected by Direct Debit on {_fmt(due)}. No action, but check {pence_to_str(amount)} left the bank."}
        elif method == "bank_transfer":
            d["payment"] = {**base, "recommendation": "pay", "question": None,
                            "reason": f"Pay {pence_to_str(amount)} " + (f"now, it was due {_fmt(due)}." if overdue else f"by {_fmt(due)}.")}
        else:
            q = "How does this account pay: Direct Debit or bank transfer?"
            if dd_hint:
                q += (f" Every payment we can see ({paid_count} of {paid_count}) landed exactly on its due date, "
                      "which could be either. Tell us once and we'll stop asking.")
            d["payment"] = {**base, "recommendation": "hold", "question": q,
                            "reason": f"Can't tell yet whether {pence_to_str(amount)} has been paid. Paying by transfer now "
                                      "could pay it twice if it's on Direct Debit."}

    # A bill that's wrong in a way that may cost money stays in front of the customer, even if it's paid.
    for d in docs:
        pay = d.get("payment")
        if not pay or d["document"]["document_type"] != "invoice":
            continue
        problems = [f for f in d["validation"]["flags"]
                    if f["severity"] == "error" and f.get("charged_correctly") is not True]
        if problems:
            already = pay["status"] in ("paid", "settled")
            first = problems[0]["message"]
            pay["recommendation"] = "query"
            pay["reason"] = (("Paid, but there's a problem with this bill: " if already
                              else "Don't pay yet, there's a problem with this bill: ")
                             + first + (f" (and {len(problems) - 1} more on the Checks tab)" if len(problems) > 1 else "")
                             + " Query it with the supplier.")
    return account_flags


def missing_bill_checks(docs: list[dict], as_of: date) -> list[dict]:
    """Gaps in the supplier's bill numbers, and a next bill that's late."""
    flags = []
    bills = [d for d in docs if d["document"]["document_type"] == "invoice"
             and d["document"].get("status") not in ("duplicate", "rejected", "needs_review")
             and d["document"].get("document_number", "").isdigit()]
    # Bills we received but are holding for review aren't missing: they're in front of a person already.
    held = {(d["document"].get("account_number"), int(d["document"]["document_number"])) for d in docs
            if d["document"].get("status") == "needs_review" and (d["document"].get("document_number") or "").isdigit()}
    by_account = {}
    for d in bills:
        by_account.setdefault(d["document"].get("account_number"), []).append(d)
    for acct, group in by_account.items():
        nums = sorted(int(d["document"]["document_number"]) for d in group)
        width = len(group[0]["document"]["document_number"])
        # Small gaps are missing bills. A big jump is usually a new numbering run (e.g. a re-bill), not 70 lost bills.
        missing, jumps = [], []
        for a, b in zip(nums, nums[1:]):
            if 1 < b - a <= 6:
                missing += [n for n in range(a + 1, b) if (acct, n) not in held]
            elif b - a > 6:
                jumps.append((a, b))
        for a, b in jumps:
            flags.append({
                "code": "BILL_NUMBER_JUMP", "severity": "info", "field": None, "expected": None, "found": None,
                "message": f"Bill numbers jump from {str(a).zfill(width)} to {str(b).zfill(width)}. That's usually a new "
                           "numbering run, such as a re-bill, rather than missing bills.",
                "action": "No action unless you know of bills we haven't seen.",
                "money_pence": None, "charged_correctly": None,
            })
        if missing:
            shown = ", ".join(str(n).zfill(width) for n in missing[:12]) + (" ..." if len(missing) > 12 else "")
            flags.append({
                "code": "MISSING_BILL_NUMBERS", "severity": "warning", "field": None, "expected": None,
                "found": len(missing),
                "message": f"The supplier's bill numbers jump: {len(missing)} bill(s) in the sequence are missing ({shown}).",
                "action": "Send us these bills, or download them from the supplier's portal, so nothing is missed or paid twice.",
            })
        counted = sorted((d for d in group if d["document"]["status"] in ("current", "replacement")),
                         key=lambda d: d["document"]["period"]["end"])
        if len(counted) >= 3:
            lengths = [d["document"]["period"]["days"] for d in counted]
            typical = sorted(lengths)[len(lengths) // 2]
            last_end = date.fromisoformat(counted[-1]["document"]["period"]["end"])
            expected_by = last_end + timedelta(days=typical + 10)
            if as_of > expected_by:
                flags.append({
                    "code": "NEXT_BILL_LATE", "severity": "warning", "field": None, "expected": expected_by.isoformat(),
                    "found": None,
                    "message": f"The last bill we have ends {last_end:%d/%m/%Y}. Bills come every {typical} days or so, "
                               f"so the next one was expected by {expected_by:%d/%m/%Y}.",
                    "action": "Check whether a newer bill has arrived and send it to us.",
                })
    return flags
