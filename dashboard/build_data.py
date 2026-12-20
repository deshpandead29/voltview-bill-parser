"""Builds the dashboard's data files from the parser's checked output (outputs/batch.json).
No figure is typed by hand: every number comes from batch.json, which the parser wrote from the PDFs."""
import json, sys
from pathlib import Path
from datetime import date

batch = json.load(open(sys.argv[1]))
blobs = json.load(open(sys.argv[2]))
out = Path(sys.argv[3]); out.mkdir(exist_ok=True)
imgs = json.load(open(sys.argv[4])) if len(sys.argv) > 4 else {}   # page images: "<file stem>_p1" -> url
by_number = {d["document"].get("document_number"): d["source"]["filename"][:-4] for d in batch["documents"]}
me = Path(__file__).read_text()
meta = [{"label": "build_data.py", "value": me, "type": "code", "lang": "python"},
        {"label": "Input", "value": "outputs/batch.json, written by the VoltView bill parser from the 28 Unicorn Water PDFs"}]
gbp = lambda p: None if p is None else round(p / 100, 2)
ACTION = {"pay": "Pay", "hold": "Hold: answer the question", "do_not_pay": "Nothing to pay",
          "none": "No action (Direct Debit)", "query": "Query with supplier"}
STATUS = {"paid": "Paid", "settled": "Settled", "cancelled": "Cancelled", "credit": "Credit note",
          "due": "Not yet due", "overdue_no_payment_shown": "Past due, no payment shown yet"}

bills = []
for d in batch["documents"]:
    doc, pay, t, a = d["document"], d.get("payment") or {}, d.get("totals", {}), d.get("account", {})
    per = doc.get("period") or {}
    is_bill = doc.get("document_type") == "invoice"
    counted = is_bill and doc.get("status") in ("current", "replacement")
    action = ACTION.get(pay.get("recommendation"), "Needs review")
    needs = action not in ("Nothing to pay", "No action (Direct Debit)")
    checks = d["validation"].get("checks") or []
    failed = [c for c in checks if c["result"] == "failed"]
    reason = " ".join(x for x in (pay.get("reason"), pay.get("evidence")) if x)
    bills.append({
        "bill": doc.get("document_number"),
        "kind": "Bill" if is_bill else "Credit note",
        "site": (d.get("supply", {}).get("site_address") or "").split(",")[0].title(),
        "account": doc.get("account_number"),
        "issued": doc.get("issue_date"),
        "due": doc.get("due_date"),
        "period_from": per.get("start"),
        "period_to": per.get("end"),
        "usage_month": date.fromisoformat(per["start"]).strftime("%b %Y") if per.get("start") else None,
        "amount": gbp(a.get("amount_due_pence")) if is_bill else gbp(t.get("gross_pence")),
        "total": gbp(t.get("gross_pence")),
        "water": gbp(t.get("water_pence")),
        "wastewater": gbp(t.get("wastewater_pence")),
        "m3": sum(int(r["consumption_m3"]) for r in d.get("meter_reads", [])) * (1 if is_bill else -1),
        "counted": "Yes" if counted else "No",
        "status": STATUS.get(pay.get("status"), "Needs review"),
        "action": action,
        "needs_you": "Yes" if needs else "No",
        "why": reason,
        "question": pay.get("question") or "",
        "paid_on": pay.get("paid_on"),
        "paid": gbp(pay.get("paid_pence")),
        "seen_on": pay.get("seen_on") or "",
        "days_overdue": pay.get("days_overdue") or 0,
        "checks_passed": len(checks) - len(failed),
        "checks_run": len(checks),
        "checks_failed": "; ".join(c["check"] for c in failed),
        "pdf": "/_blob/" + blobs[d["source"]["sha256"]],
        "img_bill": imgs.get(d["source"]["filename"][:-4] + "_p1"),
        # the page where this bill's payment is listed: "Bill N, page 3" -> that bill's page image
        "img_proof": (imgs.get(by_number.get(pay["seen_on"].split(",")[0].replace("Bill ", "").strip(), "") + "_p"
                               + pay["seen_on"].rsplit(" ", 1)[-1]) if pay.get("seen_on") else None),
        "file": d["source"]["filename"],
    })
bills.sort(key=lambda r: (r["issued"] or "", r["bill"] or ""), reverse=True)

leak = next((i for i in batch["insights"] if i["code"] == "LIKELY_CONTINUOUS_USE"), None)
usage = [{"from": e["from"], "to": e["to"], "this_year": e["litres_per_day_this_year"],
          "last_year": e["litres_per_day_last_year"], "extra": e["difference_litres_per_day"]}
         for e in (leak or {}).get("evidence", [])]

findings, n = [], 0
for ins in batch["insights"]:
    hi, lo = ins.get("impact_gbp_per_year"), ins.get("impact_low_gbp_per_year")
    n += 1
    findings.append({"n": n, "kind": "Finding", "title": ins["title"], "detail": ins["message"], "todo": ins["action"],
                     "stake": (f"£{lo:,} to £{hi:,} a year" if lo and hi else f"£{hi:,} a year" if hi
                               else "No money lost" if hi == 0 else "Depends on quotes"), "bill": "All bills"})
for d in batch["documents"]:
    for f in d["validation"]["flags"]:
        if f["severity"] == "info":
            continue
        n += 1
        ok, m = f.get("charged_correctly"), f.get("money_pence")
        findings.append({"n": n, "kind": "Supplier mistake" if ok is True else "Problem", "title": f["message"].split(". ")[0],
                         "detail": f["message"], "todo": f["action"],
                         "stake": "None: charged correctly" if ok is True else (f"£{abs(m)/100:,.2f}" if m else "Check"),
                         "bill": d["document"].get("document_number")})
for f in batch.get("account_flags", []):
    if f["severity"] == "info":
        continue
    n += 1
    findings.append({"n": n, "kind": "Account", "title": f["message"].split(". ")[0], "detail": f["message"],
                     "todo": f["action"], "stake": "Check", "bill": "Account"})

leak_row = [{"extra_litres_per_day": round(sum(u["extra"] for u in usage) / len(usage)) if usage else None,
             "low_per_day": min(u["extra"] for u in usage) if usage else None,
             "high_per_day": max(u["extra"] for u in usage) if usage else None,
             "periods": len(usage), "since": (leak or {}).get("seen_since"),
             "extra_m3_per_year": (leak or {}).get("extra_m3_per_year"),
             "cost_high": (leak or {}).get("impact_gbp_per_year"), "cost_low": (leak or {}).get("impact_low_gbp_per_year"),
             "meter": usage and (leak or {}).get("evidence", [{}])[0].get("meter"),
             "todo": (leak or {}).get("action")}] if leak else []

for name, rows in (("bills", bills), ("usage", usage), ("findings", findings), ("leak", leak_row)):
    (out / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta}, indent=1))
    print(name, len(rows))
