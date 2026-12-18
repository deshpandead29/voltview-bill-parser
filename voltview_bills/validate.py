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

TOLERANCE_PENCE = 1


def flag(code, severity, message, action, field=None, expected=None, found=None):
    return {
        "code": code,
        "severity": severity,
        "field": field,
        "expected": expected,
        "found": found,
        "message": message,
        "action": action,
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

    # 1. Each line: rate x quantity = amount
    corrected_by_service = defaultdict(int)
    printed_by_service = defaultdict(int)
    bad_lines = []
    for i, c in enumerate(charges):
        expected = rate_times_qty_pence(c["unit_rate_gbp"], c["quantity"])
        printed = abs(c["net_pence"])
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

    # 2. Lines add up to the page 1 service totals
    for service, total_key in (("water", "water_pence"), ("wastewater", "wastewater_pence")):
        page1 = abs(t.get(total_key) or 0)
        if not any(c["service"] == service for c in charges):
            continue
        printed_sum = printed_by_service[service]
        corrected_sum = corrected_by_service[service]
        lines_for_service = [b for b in bad_lines if b[1]["service"] == service]
        for i, c, expected, printed in lines_for_service:
            charged_correctly = abs(page1 - corrected_sum) <= TOLERANCE_PENCE
            if charged_correctly:
                msg = (f"The '{c['description']}' line shows {pence_to_str(printed)}, but "
                       f"{c['quantity']} {c['unit']} x £{Decimal(c['unit_rate_gbp']).normalize()} = {pence_to_str(expected)}. "
                       f"The bill total uses the correct {pence_to_str(expected)}, so you were charged the right amount.")
                action = "No money to recover. Ask the supplier for a corrected copy so your records match."
                sev = "warning"
            else:
                msg = (f"The '{c['description']}' line shows {pence_to_str(printed)}, but "
                       f"{c['quantity']} {c['unit']} x £{Decimal(c['unit_rate_gbp']).normalize()} = {pence_to_str(expected)}, "
                       f"and the bill total includes the higher figure.")
                action = f"Query this line with the supplier and ask for a credit of {pence_to_str(printed - expected)}."
                sev = "error"
            flags.append(flag("LINE_AMOUNT_MISMATCH", sev, msg, action,
                              field=f"charges[{i}].net_pence", expected=expected, found=printed))
        if abs(page1 - printed_sum) > TOLERANCE_PENCE and abs(page1 - corrected_sum) > TOLERANCE_PENCE:
            flags.append(flag(
                "SERVICE_TOTAL_MISMATCH", "error",
                f"The {service} charges on the detail page add up to {pence_to_str(printed_sum)}, "
                f"but page 1 shows {pence_to_str(page1)}.",
                "Query the bill with the supplier before paying.",
                field=total_key, expected=printed_sum, found=page1,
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
                f"but the bill's total before VAT is {pence_to_str(net)}. A charge may be missing from our read.",
                "A person at VoltView will check this bill against the PDF.",
                field="charges", expected=net, found=sum(printed_by_service.values()),
            ))

    # 3. Page 1 parts add up to the page 1 total
    parts = sum(abs(t.get(k) or 0) for k in ("water_pence", "wastewater_pence", "sundry_pence"))
    if t.get("net_pence") is not None and abs(parts - abs(t["net_pence"])) > TOLERANCE_PENCE:
        flags.append(flag(
            "SUMMARY_TOTAL_MISMATCH", "error",
            f"Page 1 lists charges adding to {pence_to_str(parts)} but shows a total of {pence_to_str(abs(t['net_pence']))}.",
            "Query the bill with the supplier before paying.",
            field="totals.net_pence", expected=parts, found=abs(t["net_pence"]),
        ))

    # 4. Detail page total agrees with page 1
    if t.get("detail_page_gross_pence") is not None and t.get("gross_pence") is not None:
        a, b = abs(t["detail_page_gross_pence"]), abs(t["gross_pence"])
        if abs(a - b) > TOLERANCE_PENCE:
            lines_total = sum(printed_by_service.values()) + sum(abs(c.get("vat_pence") or 0) for c in charges)
            which = "page 1 and the charge lines agree" if abs(lines_total - b) <= TOLERANCE_PENCE else "the charge lines don't match either"
            flags.append(flag(
                "DETAIL_TOTAL_MISMATCH", "warning" if "agree" in which else "error",
                f"The total on the detail page is {pence_to_str(a)}, but page 1 says {pence_to_str(b)}; {which}. "
                f"You were billed {pence_to_str(b)}.",
                "No money to recover if you paid the page 1 amount. Ask the supplier for a corrected copy.",
                field="totals.detail_page_gross_pence", expected=b, found=a,
            ))

    # 5. Meter readings: closing - opening = consumption
    rts = None
    for m in doc.get("supply", {}).get("meters", []):
        rts = Decimal(m["return_to_sewer_pct"]) / 100
    for i, r in enumerate(doc.get("meter_reads", [])):
        diff = r["to"]["value"] - r["from"]["value"]
        if Decimal(str(diff)) != abs(dec(r["consumption_m3"])):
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
    reads_m3 = sum((abs(dec(r["consumption_m3"])) for r in doc.get("meter_reads", [])), Decimal(0))
    water_lines = [abs(dec(c["quantity"])) for c in charges
                   if c["service"] == "water" and c["unit"] == "m3" and c["charge_type"] == "volumetric"]
    sewer_lines = [abs(dec(c["quantity"])) for c in charges
                   if c["service"] == "wastewater" and c["unit"] == "m3" and c["charge_type"] == "volumetric"]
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
    standing_days = [abs(dec(c["quantity"])) for c in charges if c["unit"] == "day"]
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
            flags.append(flag(
                "BALANCE_DOES_NOT_ROLL", "warning",
                f"Previous balance {pence_to_str(a['previous_balance_pence'])} plus account transactions "
                f"{pence_to_str(moved)} doesn't equal the balance brought forward "
                f"{pence_to_str(a['balance_brought_forward_pence'])}.",
                "Check your payments against the supplier's account statement.",
                field="account.balance_brought_forward_pence",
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
    for (supplier, number), group in by_number.items():
        distinct = {g["source"]["sha256"] for g in group}
        if len(distinct) > 1:
            for g in group:
                if g["document"]["status"] == "duplicate":
                    continue
                g["validation"]["flags"].append(flag(
                    "CONFLICTING_DOCUMENT_NUMBER", "error",
                    f"Two different files both claim to be {supplier} document {number}.",
                    "Find out which copy is the real one before using either.",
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
        inv["document"]["status"] = "cancelled"
        inv["document"]["links"]["cancelled_by"] = cn["document"]["document_number"]
        if abs(cn["totals"]["gross_pence"] + inv["totals"]["gross_pence"]) > TOLERANCE_PENCE:
            cn["validation"]["flags"].append(flag(
                "CREDIT_NOTE_AMOUNT_MISMATCH", "error",
                f"This credit note is for {pence_to_str(abs(cn['totals']['gross_pence']))} but says it cancels bill "
                f"{target} in full, which was {pence_to_str(inv['totals']['gross_pence'])}.",
                "Ask the supplier to explain the difference.",
                expected=inv["totals"]["gross_pence"], found=abs(cn["totals"]["gross_pence"]),
            ))
    for inv in invoices.values():
        replaces = inv["document"]["links"].get("replaces")
        if replaces:
            inv["document"]["status"] = "replacement"
            if replaces in invoices:
                invoices[replaces]["document"]["links"]["replaced_by"] = inv["document"]["document_number"]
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
