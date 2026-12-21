"""Checks every document against its own arithmetic, then checks documents
against each other.

Rule: never auto-correct. If two numbers on a bill disagree we keep both,
say which one the supplier actually charged, and tell a person what to do.

Severity:
  error   -> document goes to "needs review"; a number on it can't be trusted as-is
  warning -> usable, but someone should look
  info    -> recorded for context only
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .money import dec, pence_to_str, rate_times_qty_pence


def _num(v):
    """Decimal from a printed number, or None if it isn't one (e.g. a fixed charge with no quantity)."""
    if v is None:
        return None
    try:
        return dec(str(v).replace("£", "").strip())
    except Exception:
        return None

TOLERANCE_PENCE = 1


def flag(code, severity, message, action, field=None, expected=None, found=None,
         money_pence=None, charged_correctly=None):
    """money_pence: how much more (positive) or less the customer was charged than the bill's own lines support.
    charged_correctly: True when the bill is wrong on paper but the amount charged is right; False when the amount
    charged is (or may be) wrong; None when we can't tell. The spreadsheet's money column reads these, not the text."""
    return {
        "code": code,
        "severity": severity,
        "field": field,
        "expected": expected,
        "found": found,
        "message": message,
        "action": action,
        "money_pence": money_pence,
        "charged_correctly": charged_correctly,
    }


def _d(s):
    return date.fromisoformat(s)


# ---------------------------------------------------------------- per document

def check_document(doc: dict) -> list[dict]:
    flags: list[dict] = []
    d = doc["document"]
    t = doc["totals"]
    is_credit = d["document_type"] == "credit_note"
    charges = doc.get("charges", [])

    # 0. Required fields: a blank here must never pass silently
    required = ["document_number", "issue_date", "account_number"] + (["due_date"] if not is_credit else [])
    for key in required:
        if not d.get(key):
            flags.append(flag(
                "REQUIRED_FIELD_MISSING", "error",
                f"We couldn't read the {key.replace('_', ' ')} on this document.",
                "A person at VoltView will read it from the PDF before this goes into your figures.",
                field=f"document.{key}",
            ))
    if not is_credit and doc.get("account", {}).get("amount_due_pence") is None:
        flags.append(flag(
            "REQUIRED_FIELD_MISSING", "error",
            "We couldn't find the amount to pay on this bill.",
            "A person at VoltView will read it from the PDF. Don't pay it until then.",
            field="account.amount_due_pence",
        ))

    # 1. Each line: rate x quantity = amount
    corrected_by_service = defaultdict(int)
    printed_by_service = defaultdict(int)
    bad_lines = []
    unchecked = []
    for i, c in enumerate(charges):
        printed = abs(c["net_pence"] or 0)
        if _num(c.get("quantity")) is None or _num(c.get("unit_rate_gbp")) is None:
            expected = printed            # nothing to multiply: count it as printed, say so below
            unchecked.append(c["description"])
        else:
            expected = rate_times_qty_pence(c["unit_rate_gbp"], c["quantity"])
        printed_by_service[c["service"]] += printed
        corrected_by_service[c["service"]] += expected
        if abs(expected - printed) > TOLERANCE_PENCE:
            bad_lines.append((i, c, expected, printed))
        vat_expected = {"Z": 0, "E": 0, "S": round(printed * 0.2), "L": round(printed * 0.05)}.get(c["vat_code"])
        if vat_expected is not None and abs(abs(c["vat_pence"]) - vat_expected) > TOLERANCE_PENCE:
            flags.append(flag(
                "LINE_VAT_MISMATCH", "error",
                f"VAT on '{c['description']}' is {pence_to_str(abs(c['vat_pence']))}; "
                f"VAT code {c['vat_code']} implies {pence_to_str(vat_expected)}.",
                "Ask the supplier to confirm the VAT treatment for this line.",
                field=f"charges[{i}].vat_pence", expected=vat_expected, found=abs(c["vat_pence"]),
            ))

    if unchecked:
        flags.append(flag(
            "LINE_NOT_CHECKABLE", "warning",
            f"{len(unchecked)} charge line(s) don't print both a quantity and a rate, so we couldn't recalculate them: "
            + "; ".join(unchecked[:3]) + ("…" if len(unchecked) > 3 else "") + ".",
            "They're still counted in the totals check. Nothing to do unless the total is flagged too.",
        ))

    # 2. Every line whose amount isn't quantity x rate is flagged on its own, then
    #    we work out whether the bill's total used the printed or the correct figure.
    net_total = abs(t["net_pence"]) if t.get("net_pence") is not None else None
    for i, c, expected, printed in bad_lines:
        service_total = t.get("water_pence" if c["service"] == "water" else "wastewater_pence")
        if service_total is not None:
            charged_correctly = abs(abs(service_total) - corrected_by_service[c["service"]]) <= TOLERANCE_PENCE
        else:
            charged_correctly = net_total is not None and \
                abs(net_total - sum(corrected_by_service.values())) <= TOLERANCE_PENCE
        rate = Decimal(c["unit_rate_gbp"]).normalize()
        if charged_correctly:
            msg = (f"The '{c['description']}' line shows {pence_to_str(printed)}, but "
                   f"{c['quantity']} {c['unit']} x £{rate} = {pence_to_str(expected)}. "
                   f"The bill total uses the correct {pence_to_str(expected)}, so you were charged the right amount.")
            action = "No money to recover. Ask the supplier for a corrected copy so your records match."
            sev = "warning"
        else:
            msg = (f"The '{c['description']}' line shows {pence_to_str(printed)}, but "
                   f"{c['quantity']} {c['unit']} x £{rate} = {pence_to_str(expected)}, "
                   f"and the bill total includes the printed figure.")
            action = f"Query this line with the supplier and ask for a credit of {pence_to_str(printed - expected)}."
            sev = "error"
        flags.append(flag("LINE_AMOUNT_MISMATCH", sev, msg, action,
                          field=f"charges[{i}].net_pence", expected=expected, found=printed,
                          money_pence=0 if charged_correctly else printed - expected,
                          charged_correctly=charged_correctly))

    # 2a. Lines add up to the page 1 service totals, where the layout prints them
    for service, total_key in (("water", "water_pence"), ("wastewater", "wastewater_pence")):
        if t.get(total_key) is None or not any(c["service"] == service for c in charges):
            continue
        page1 = abs(t[total_key])
        printed_sum, corrected_sum = printed_by_service[service], corrected_by_service[service]
        # Some layouts print trade effluent as its own page-1 line, outside the sewerage total.
        te = sum(abs(c["net_pence"] or 0) for c in charges if c["service"] == service and c["charge_type"] == "trade_effluent")
        if abs(page1 - printed_sum) > TOLERANCE_PENCE and abs(page1 - corrected_sum) > TOLERANCE_PENCE \
                and not (te and abs(page1 - (printed_sum - te)) <= TOLERANCE_PENCE):
            flags.append(flag(
                "SERVICE_TOTAL_MISMATCH", "error",
                f"The {service} charges on the detail page add up to {pence_to_str(printed_sum)}, "
                f"but page 1 shows {pence_to_str(page1)}.",
                f"Query the bill with the supplier: page 1 charges {pence_to_str(abs(page1 - corrected_sum))} "
                f"{'more' if page1 > corrected_sum else 'less'} than the {service} lines add up to.",
                field=total_key, expected=printed_sum, found=page1,
                money_pence=page1 - corrected_sum, charged_correctly=False,
            ))

    # 2b. All lines together explain the whole bill. Catches a charge line the
    #     parser didn't recognise (it would be missing here) and sundry charges.
    if charges and t.get("net_pence") is not None:
        net = abs(t["net_pence"])
        if abs(sum(printed_by_service.values()) - net) > TOLERANCE_PENCE and \
                abs(sum(corrected_by_service.values()) - net) > TOLERANCE_PENCE:
            flags.append(flag(
                "LINES_DONT_EXPLAIN_TOTAL", "error",
                f"The charge lines we read add up to {pence_to_str(sum(printed_by_service.values()))}, "
                f"but the bill's total before VAT is {pence_to_str(net)}: {pence_to_str(abs(net - sum(corrected_by_service.values())))} "
                f"{'more' if net > sum(corrected_by_service.values()) else 'less'} than the lines. Either a charge is missing "
                "from our read or the bill charges more than its lines show.",
                "A person at VoltView checks this bill against the PDF. If the bill really is out, query it with the supplier.",
                field="charges", expected=net, found=sum(printed_by_service.values()),
                money_pence=net - sum(corrected_by_service.values()), charged_correctly=None,
            ))

    # 3. Page 1 parts add up to the page 1 total
    parts = sum(abs(t.get(k) or 0) for k in ("water_pence", "wastewater_pence", "sundry_pence"))
    has_parts = t.get("water_pence") is not None or t.get("wastewater_pence") is not None
    if has_parts and t.get("net_pence") is not None and abs(parts - abs(t["net_pence"])) > TOLERANCE_PENCE:
        flags.append(flag(
            "SUMMARY_TOTAL_MISMATCH", "error",
            f"Page 1 lists charges adding to {pence_to_str(parts)} but shows a total of {pence_to_str(abs(t['net_pence']))}.",
            "Query the bill with the supplier before paying.",
            field="totals.net_pence", expected=parts, found=abs(t["net_pence"]),
            money_pence=abs(t["net_pence"]) - parts, charged_correctly=False,
        ))

    # 4. Detail page total agrees with page 1
    if t.get("detail_page_gross_pence") is not None and t.get("gross_pence") is not None:
        a, b = abs(t["detail_page_gross_pence"]), abs(t["gross_pence"])
        if abs(a - b) > TOLERANCE_PENCE:
            lines_total = sum(printed_by_service.values()) + sum(abs(c.get("vat_pence") or 0) for c in charges)
            agree = abs(lines_total - b) <= TOLERANCE_PENCE
            if agree:
                flags.append(flag(
                    "DETAIL_TOTAL_MISMATCH", "warning",
                    f"The total at the bottom of the charges page is {pence_to_str(a)}, but page 1 says {pence_to_str(b)}, "
                    f"and the charge lines add up to {pence_to_str(b)}. You were billed {pence_to_str(b)}, the right amount.",
                    "No money to recover. Ask the supplier for a corrected copy so your records match.",
                    field="totals.detail_page_gross_pence", expected=b, found=a,
                    money_pence=0, charged_correctly=True,
                ))
            else:
                flags.append(flag(
                    "DETAIL_TOTAL_MISMATCH", "error",
                    f"Page 1 asks for {pence_to_str(b)}, but the charge lines add up to {pence_to_str(lines_total)} "
                    f"(the charges page total says {pence_to_str(a)}). Page 1 is {pence_to_str(abs(b - lines_total))} "
                    f"{'more' if b > lines_total else 'less'} than the charges behind it.",
                    f"Query this bill with the supplier before treating it as settled. If it's an overcharge, ask for a "
                    f"credit of {pence_to_str(abs(b - lines_total))}.",
                    field="totals.gross_pence", expected=lines_total, found=b,
                    money_pence=b - lines_total, charged_correctly=False,
                ))

    # 5. Meter readings: closing - opening = consumption
    rts = None
    for m in doc.get("supply", {}).get("meters", []):
        if _num(m.get("return_to_sewer_pct")) is not None:   # not every layout prints it; then we can't check
            rts = _num(m["return_to_sewer_pct"]) / 100
    for i, r in enumerate(doc.get("meter_reads", [])):
        diff = r["to"]["value"] - r["from"]["value"]
        if _num(r["consumption_m3"]) is not None and Decimal(str(diff)) != abs(_num(r["consumption_m3"])):
            flags.append(flag(
                "READ_ARITHMETIC", "error",
                f"Meter reading {r['to']['value']} minus {r['from']['value']} is {diff} m3, but the bill says {r['consumption_m3']} m3.",
                "Check the meter readings with the supplier, possibly a meter change or rollover.",
                field=f"meter_reads[{i}].consumption_m3", expected=diff, found=r["consumption_m3"],
            ))
        if diff < 0:
            flags.append(flag(
                "NEGATIVE_CONSUMPTION", "warning",
                f"The meter reading went down ({r['from']['value']} to {r['to']['value']}).",
                "Usually a corrected estimate or a new meter. Confirm with the supplier.",
                field=f"meter_reads[{i}]",
            ))

    # 6. Volumes charged match volumes read (compared in total, so one line
    #    covering several meters or reading periods still reconciles)
    reads_m3 = sum((abs(_num(r["consumption_m3"])) for r in doc.get("meter_reads", [])
                    if _num(r["consumption_m3"]) is not None), Decimal(0))
    water_lines = [abs(_num(c["quantity"])) for c in charges if _num(c.get("quantity")) is not None
                   and c["service"] == "water" and c["unit"] == "m3" and c["charge_type"] == "volumetric"]
    sewer_lines = [abs(_num(c["quantity"])) for c in charges if _num(c.get("quantity")) is not None
                   and c["service"] == "wastewater" and c["unit"] == "m3" and c["charge_type"] == "volumetric"]
    if water_lines and doc.get("meter_reads") and abs(sum(water_lines) - reads_m3) > Decimal("0.01"):
        flags.append(flag(
            "CHARGED_VOLUME_MISMATCH", "error",
            f"Water was charged on {sum(water_lines).normalize()} m3 but the meter readings show {reads_m3.normalize()} m3.",
            "Query the charged volume with the supplier.",
            field="charges.quantity", expected=str(reads_m3), found=str(sum(water_lines)),
        ))
    if sewer_lines and rts is not None and doc.get("meter_reads"):
        expected_sewer = reads_m3 * rts
        if abs(sum(sewer_lines) - expected_sewer) > Decimal("0.01"):
            flags.append(flag(
                "SEWER_VOLUME_MISMATCH", "error",
                f"Sewerage was charged on {sum(sewer_lines).normalize()} m3; at {rts * 100:.0f}% of water used it should be "
                f"{expected_sewer.normalize()} m3.",
                "Query the sewerage volume with the supplier.",
                field="charges.quantity", expected=str(expected_sewer), found=str(sum(sewer_lines)),
            ))

    # 7. Standing charge days match the billing period
    days = d["period"]["days"]
    standing_days = [abs(_num(c["quantity"])) for c in charges if c["unit"] == "day" and _num(c.get("quantity")) is not None]
    for sd in standing_days:
        if sd != days:
            flags.append(flag(
                "STANDING_DAYS_MISMATCH", "warning",
                f"A standing charge covers {sd} days, but the billing period is {days} days.",
                "Check whether you've been charged for the right number of days.",
                field="charges.quantity", expected=days, found=str(sd),
            ))

    # 8. Readings cover the billing period exactly
    reads = doc.get("meter_reads", [])
    if reads:
        first, last = reads[0]["from"]["date"], reads[-1]["to"]["date"]
        if first != d["period"]["start"] or _d(last) != _d(d["period"]["end"]) + timedelta(days=1):
            flags.append(flag(
                "READS_DONT_COVER_PERIOD", "warning",
                f"Readings run {first} to {last}, but the bill covers {d['period']['start']} to {d['period']['end']}.",
                "Check for a missing or overlapping reading period.",
                field="meter_reads",
            ))
    dp = d.get("detail_page_period")
    if dp and (dp["start"] != d["period"]["start"] or dp["end"] != d["period"]["end"]):
        flags.append(flag(
            "PERIOD_MISMATCH", "error",
            "The billing period on page 1 doesn't match the period on the detail page.",
            "Query which period this bill covers.",
            field="document.detail_page_period",
        ))

    # 9. Amount due and balance roll-forward (invoices only)
    a = doc.get("account", {})
    if not is_credit and a.get("amount_due_pence") is not None and t.get("gross_pence") is not None:
        bf = a.get("balance_brought_forward_pence") or 0
        if abs(a["amount_due_pence"] - (t["gross_pence"] + bf)) > TOLERANCE_PENCE:
            flags.append(flag(
                "AMOUNT_DUE_MISMATCH", "error",
                f"The bill asks for {pence_to_str(a['amount_due_pence'])}, but this period's charges plus the balance "
                f"brought forward come to {pence_to_str(t['gross_pence'] + bf)}.",
                "Don't pay until the supplier explains the difference.",
                field="account.amount_due_pence", expected=t["gross_pence"] + bf, found=a["amount_due_pence"],
            ))
    if not is_credit and a.get("previous_balance_pence") is not None and a.get("balance_brought_forward_pence") is not None:
        if a.get("transactions"):
            moved = sum(x["amount_pence"] for x in a["transactions"])
        else:
            moved = a.get("payments_received_pence") or 0
        if abs(a["previous_balance_pence"] + moved - a["balance_brought_forward_pence"]) > TOLERANCE_PENCE:
            gap = a["balance_brought_forward_pence"] - (a["previous_balance_pence"] + moved)
            flags.append(flag(
                "BALANCE_DOES_NOT_ROLL", "error",
                f"Previous balance {pence_to_str(a['previous_balance_pence'])} plus account transactions "
                f"{pence_to_str(moved)} should leave {pence_to_str(a['previous_balance_pence'] + moved)} brought forward, "
                f"but the bill shows {pence_to_str(a['balance_brought_forward_pence'])}: {pence_to_str(abs(gap))} unexplained.",
                "Check your payments against the supplier's account statement. We don't treat earlier bills as settled "
                "on the strength of this one.",
                field="account.balance_brought_forward_pence", money_pence=gap, charged_correctly=None,
            ))
    return flags


# ---------------------------------------------------------------- across documents

def check_batch(docs: list[dict]) -> list[dict]:
    """Resolve statuses (current / cancelled / replacement), find duplicates,
    gaps, overlaps and broken reading chains. Mutates docs to set status and
    links, returns account-level flags."""
    account_flags = []
    by_number = defaultdict(list)
    by_hash = defaultdict(list)
    for doc in docs:
        d = doc["document"]
        d.setdefault("status", "current")
        by_hash[doc["source"]["sha256"]].append(doc)
        if d.get("document_number"):
            by_number[(d.get("supplier"), d["document_number"])].append(doc)

    # Duplicates
    for sha, group in by_hash.items():
        for dup in group[1:]:
            dup["document"]["status"] = "duplicate"
            dup["validation"]["flags"].append(flag(
                "DUPLICATE_FILE", "warning",
                f"This file is identical to {group[0]['source']['filename']}.",
                "Ignored so it isn't counted twice. No action needed.",
                found=dup["source"]["filename"], expected=group[0]["source"]["filename"],
            ))
    def fingerprint(x):
        # What makes two files the same bill, whatever their bytes (a re-download, a re-save, a scan of the PDF).
        d, t, a = x["document"], x.get("totals", {}), x.get("account", {})
        # Every line and reading counts: a copy with one line changed but the same totals is not "the same bill".
        lines = tuple((c.get("description"), c.get("quantity"), c.get("unit_rate_gbp"), c.get("net_pence"),
                       c.get("gross_pence")) for c in x.get("charges", []))
        reads = tuple((r["meter_serial"], r["from"]["value"], r["to"]["value"], r["consumption_m3"])
                      for r in x.get("meter_reads", []))
        return (d.get("document_type"), d.get("account_number"), d.get("issue_date"), (d.get("period") or {}).get("start"),
                (d.get("period") or {}).get("end"), t.get("gross_pence"), a.get("amount_due_pence"), lines, reads)

    for (supplier, number), group in by_number.items():
        group = [g for g in group if g["document"]["status"] != "duplicate"]
        if len(group) < 2:
            continue
        first = group[0]
        if all(fingerprint(g) == fingerprint(first) for g in group[1:]):
            for dup in group[1:]:
                dup["document"]["status"] = "duplicate"
                dup["validation"]["flags"].append(flag(
                    "DUPLICATE_DOCUMENT", "warning",
                    f"This is the same bill as {first['source']['filename']} ({supplier} {number}, same dates and "
                    "amounts), saved as a different file.",
                    "Ignored so it isn't counted twice. No action needed.",
                    found=dup["source"]["filename"], expected=first["source"]["filename"],
                ))
        else:
            # Same number, different content: we can't know which is real, so neither is counted.
            for g in group:
                g["document"]["status"] = "needs_review"
                g["validation"]["flags"].append(flag(
                    "CONFLICTING_DOCUMENT_NUMBER", "error",
                    f"{len(group)} files claim to be {supplier} document {number} but show different dates or amounts.",
                    "Neither is counted or paid until the supplier confirms which copy is the real one.",
                    charged_correctly=None,
                ))

    live = [x for x in docs if x["document"]["status"] != "duplicate"]
    invoices = {x["document"]["document_number"]: x for x in live if x["document"]["document_type"] == "invoice"}

    # Credit notes cancel invoices; replacement invoices replace them
    for cn in (x for x in live if x["document"]["document_type"] == "credit_note"):
        target = cn["document"]["links"].get("cancels")
        cn["document"]["status"] = "credit_note"
        if not target:
            cn["validation"]["flags"].append(flag(
                "CREDIT_NOTE_UNLINKED", "warning",
                "This credit note doesn't say which bill it cancels.",
                "Ask the supplier which bill this credit relates to.",
            ))
            continue
        inv = invoices.get(target)
        if not inv:
            cn["validation"]["flags"].append(flag(
                "CREDIT_NOTE_UNMATCHED", "warning",
                f"This credit note cancels bill {target}, which we haven't received.",
                f"Send us bill {target} so the credit can be matched.",
                expected=target,
            ))
            continue
        cn_gross, inv_gross = cn["totals"].get("gross_pence") or 0, inv["totals"].get("gross_pence") or 0
        if abs(cn_gross + inv_gross) > TOLERANCE_PENCE:
            # A credit for part of the bill doesn't cancel it. The bill stays counted and goes to query,
            # so a small credit can't quietly wipe a large bill out of the figures.
            short = inv_gross + cn_gross
            cn["validation"]["flags"].append(flag(
                "CREDIT_NOTE_AMOUNT_MISMATCH", "error",
                f"This credit note is for {pence_to_str(abs(cn_gross))} but says it cancels bill "
                f"{target} in full, which was {pence_to_str(inv_gross)}.",
                "Ask the supplier to explain the difference.",
                expected=inv_gross, found=abs(cn_gross), money_pence=short, charged_correctly=None,
            ))
            inv["validation"]["flags"].append(flag(
                "PARTLY_CREDITED", "error",
                f"Credit note {cn['document']['document_number']} credits {pence_to_str(abs(cn_gross))} of this bill's "
                f"{pence_to_str(inv_gross)}, so on its own it doesn't cancel this bill. Unless a replacement bill says "
                "otherwise, the full bill stays in your figures.",
                "Ask the supplier whether the bill is cancelled, and for a replacement or the rest of the credit.",
                money_pence=short, charged_correctly=None,
            ))
            continue
        inv["document"]["status"] = "cancelled"
        inv["document"]["links"]["cancelled_by"] = cn["document"]["document_number"]
    for inv in invoices.values():
        replaces = inv["document"]["links"].get("replaces")
        if replaces:
            inv["document"]["status"] = "replacement"
            if replaces in invoices:
                old_bill = invoices[replaces]
                old_bill["document"]["links"]["replaced_by"] = inv["document"]["document_number"]
                credited = any(c["document"]["links"].get("cancels") == replaces for c in live
                               if c["document"]["document_type"] == "credit_note")
                if old_bill["document"]["status"] in ("current", "replacement"):
                    # The replacement says the old bill was cancelled. Without its credit note the old bill
                    # would otherwise be counted alongside its replacement.
                    old_bill["document"]["status"] = "cancelled"
                    if not credited:
                        old_bill["validation"]["flags"].append(flag(
                            "CREDIT_NOTE_NOT_RECEIVED", "warning",
                            f"Bill {inv['document']['document_number']} says it replaces this bill, so we've treated this "
                            "one as cancelled. We haven't received the credit note that cancels it.",
                            "Ask the supplier for the credit note, so the account balance can be checked.",
                        ))
            else:
                inv["validation"]["flags"].append(flag(
                    "REPLACED_BILL_MISSING", "info",
                    f"This bill replaces bill {replaces}, which we haven't received.",
                    "No action needed unless you paid the original.",
                ))
    for inv in invoices.values():
        if inv["document"]["status"] == "cancelled" and not inv["document"]["links"].get("replaced_by"):
            inv["validation"]["flags"].append(flag(
                "CANCELLED_WITHOUT_REPLACEMENT", "warning",
                "This bill was cancelled but we haven't received a replacement for the same period.",
                "Check whether a replacement bill was issued.",
            ))

    # Gaps, overlaps and meter reading continuity, per account and meter, on bills that count
    counted = sorted(
        (x for x in live if x["document"]["document_type"] == "invoice" and x["document"]["status"] in ("current", "replacement")),
        key=lambda x: (x["document"].get("account_number") or "", x["document"]["period"]["start"]),
    )
    for prev, nxt in zip(counted, counted[1:]):
        if prev["document"].get("account_number") != nxt["document"].get("account_number"):
            continue
        p_end, n_start = _d(prev["document"]["period"]["end"]), _d(nxt["document"]["period"]["start"])
        if n_start > p_end + timedelta(days=1):
            account_flags.append(flag(
                "MISSING_PERIOD", "warning",
                f"No bill covers {p_end + timedelta(days=1)} to {n_start - timedelta(days=1)}.",
                "Send us the bill for this period, or ask the supplier if one was issued.",
                field="document.period",
            ))
        elif n_start <= p_end:
            nxt["validation"]["flags"].append(flag(
                "OVERLAPPING_PERIOD", "error",
                f"This bill's period overlaps bill {prev['document']['document_number']} "
                f"({prev['document']['period']['start']} to {prev['document']['period']['end']}).",
                "Check you haven't been billed twice for the same days.",
            ))
        pr, nr = prev.get("meter_reads") or [], nxt.get("meter_reads") or []
        if pr and nr and pr[-1]["meter_serial"] == nr[0]["meter_serial"]:
            if pr[-1]["to"]["value"] != nr[0]["from"]["value"]:
                nxt["validation"]["flags"].append(flag(
                    "READ_CHAIN_BREAK", "warning",
                    f"This bill starts from meter reading {nr[0]['from']['value']}, but the previous bill ended at "
                    f"{pr[-1]['to']['value']}.",
                    "Check the readings with the supplier: water may be billed twice or not at all.",
                    expected=pr[-1]["to"]["value"], found=nr[0]["from"]["value"],
                ))
        elif pr and nr:
            nxt["validation"]["flags"].append(flag(
                "METER_CHANGED", "info",
                f"Meter changed from {pr[-1]['meter_serial']} to {nr[0]['meter_serial']}.",
                "Confirm the final reading on the old meter.",
            ))
    return account_flags


def finalise_status(doc: dict) -> None:
    sev = {f["severity"] for f in doc["validation"]["flags"]}
    doc["validation"]["status"] = "needs_review" if "error" in sev else ("check" if "warning" in sev else "ok")


# ---------------------------------------------------------------- audit trail

# (plain-English check, flag codes that mean it failed, when it applies)
CHECK_CATALOGUE = [
    ("Bill number, dates and account number all found", {"REQUIRED_FIELD_MISSING"}, lambda d: True),
    ("Each charge line: quantity x rate = amount", {"LINE_AMOUNT_MISMATCH"}, lambda d: bool(d.get("charges"))),
    ("VAT on each line matches its VAT code", {"LINE_VAT_MISMATCH"}, lambda d: bool(d.get("charges"))),
    ("Charge lines add up to the water and wastewater totals on page 1", {"SERVICE_TOTAL_MISMATCH"},
     lambda d: bool(d.get("charges"))),
    ("All charge lines together explain the bill total", {"LINES_DONT_EXPLAIN_TOTAL"}, lambda d: bool(d.get("charges"))),
    ("Page 1 charges add up to the page 1 total", {"SUMMARY_TOTAL_MISMATCH"}, lambda d: True),
    ("Detail page total matches page 1", {"DETAIL_TOTAL_MISMATCH"},
     lambda d: d.get("totals", {}).get("detail_page_gross_pence") is not None),
    ("Meter readings: closing minus opening = usage", {"READ_ARITHMETIC", "NEGATIVE_CONSUMPTION"},
     lambda d: bool(d.get("meter_reads"))),
    ("Water charged = water the meter recorded", {"CHARGED_VOLUME_MISMATCH"}, lambda d: bool(d.get("meter_reads"))),
    ("Sewerage charged = water used x return-to-sewer %", {"SEWER_VOLUME_MISMATCH"},
     lambda d: bool(d.get("meter_reads")) and bool(d.get("supply", {}).get("meters"))),
    ("Standing charge days = days in the billing period", {"STANDING_DAYS_MISMATCH"},
     lambda d: any(c["unit"] == "day" for c in d.get("charges", []))),
    ("Readings cover exactly the billing period", {"READS_DONT_COVER_PERIOD", "PERIOD_MISMATCH"},
     lambda d: bool(d.get("meter_reads"))),
    ("Amount due = this bill + balance brought forward", {"AMOUNT_DUE_MISMATCH"},
     lambda d: d["document"]["document_type"] == "invoice"),
    ("Balance carried over correctly from the last bill", {"BALANCE_DOES_NOT_ROLL"},
     lambda d: d["document"]["document_type"] == "invoice"),
]
BATCH_CHECKS = [
    ("Not a duplicate of another file", {"DUPLICATE_FILE", "DUPLICATE_DOCUMENT", "CONFLICTING_DOCUMENT_NUMBER"}, lambda d: True),
    ("Opening reading = previous bill's closing reading", {"READ_CHAIN_BREAK"},
     lambda d: d["document"]["document_type"] == "invoice" and bool(d.get("meter_reads"))),
    ("Doesn't overlap another bill's period", {"OVERLAPPING_PERIOD"},
     lambda d: d["document"]["document_type"] == "invoice"),
    ("Credit note matches the bill it cancels", {"CREDIT_NOTE_AMOUNT_MISMATCH", "CREDIT_NOTE_UNMATCHED",
                                                 "CREDIT_NOTE_UNLINKED"},
     lambda d: d["document"]["document_type"] == "credit_note"),
]


def summarise_checks(doc: dict, include_batch: bool) -> None:
    """Record every check that applied to this document and whether it passed."""
    if not doc["document"].get("period"):
        doc["validation"]["checks"] = []
        return
    failed_codes = {f["code"] for f in doc["validation"]["flags"]}
    out = []
    for name, codes, applies in CHECK_CATALOGUE + (BATCH_CHECKS if include_batch else []):
        try:
            if not applies(doc):
                continue
        except (KeyError, TypeError):
            continue
        out.append({"check": name, "result": "failed" if codes & failed_codes else "passed"})
    doc["validation"]["checks"] = out
