"""Fixed-rules template for Unicorn Water invoices and credit notes.

Layout (4 pages): page 1 summary, page 2 general information, page 3 account
transactions, page 4 supply points, meter readings and charge lines.

Every value is read as printed. Nothing is corrected here: arithmetic checks
live in validate.py, so a supplier's own mistake is reported, never hidden.
"""
import re

from ..extract import PdfDoc
from ..money import iso, parse_uk_date, to_pence

TEMPLATE_ID = "unicorn_water"
TEMPLATE_VERSION = "1.0"
SUPPLIER = "Unicorn Water"

MONEY = r"(-?£?[\d,]+\.\d{2}(?: CR)?)"
DATE_NUM = r"(\d{2}/\d{2}/\d{4})"


class TemplateMismatch(Exception):
    """The document looked like this supplier but a required section was missing."""

    def __init__(self, missing: list[str]):
        super().__init__(", ".join(missing))
        self.missing = missing


def matches(doc: PdfDoc) -> bool:
    first = doc.text(0)
    return "UNICORN WATER" in first and ("Bill number" in first or "Credit note" in first)


def _find(pattern: str, text: str, flags=0):
    m = re.search(pattern, text, flags)
    return m.group(1).strip() if m else None


def first_pages(doc: PdfDoc) -> list[int]:
    """1-based numbers of the pages that start a Unicorn document. More than one means
    several bills were saved into one file."""
    out = []
    for i in range(doc.page_count):
        t = doc.text(i)
        if "UNICORN WATER" in t and re.search(r"Page 1 of \d", t) and ("Bill number" in t or "Credit note" in t):
            out.append(i + 1)
    return out


def parse(doc: PdfDoc) -> dict:
    p1 = doc.text(0)
    missing: list[str] = []

    # Pages must be in their printed order: page 3 holds the payments, page 4 the charges.
    printed = []
    for i in range(min(doc.page_count, 4)):
        m = re.search(r"Page (\d+) of (\d+)", doc.text(i))
        printed.append(int(m.group(1)) if m else None)
    if None not in printed and printed != list(range(1, len(printed) + 1)):
        gone = [n for n in range(1, 5) if n not in printed]
        raise TemplateMismatch([f"page {', '.join(map(str, gone))} (it's missing from the file)" if gone else
                                "the pages in their printed order (the file has them as "
                                + ", ".join(map(str, printed)) + ")"])

    is_credit = bool(re.search(r"^Credit note\s+\d", p1, re.M))
    number = _find(r"(?:Bill number|Credit note)\s+(\d{6,})", p1)
    issue = _find(r"Bill Date / Tax Point\s*(\d{1,2} \w+ \d{4})", p1)  # no space in some months' layout
    account = _find(r"Account Number\s+(\d+)", p1)
    period = re.search(r"For the period (\d{1,2} \w+ \d{4}) - (\d{1,2} \w+ \d{4})", p1)
    # The date can sit on the line after "is due by" (revised bills put a heading in between)
    due = _find(r"is due by\s+(?:[^\n]*?\n)?\s*(\d{1,2} [A-Z][a-z]+ \d{4})", p1)
    customer = _find(r"\n([A-Z][A-Z &'.-]+(?:LIMITED|LTD|PLC|LLP))\n", p1)

    summary = {
        "previous_balance": _find(r"Your previous balance\s+" + MONEY, p1),
        "payments_received": _find(r"Payments received\s+" + MONEY, p1),
        "balance_brought_forward": _find(r"Balance brought forward\s+" + MONEY, p1),
        "water": _find(r"Water usage and charges\s+" + MONEY, p1),
        "wastewater": _find(r"Waste usage and charges\s+" + MONEY, p1),
        "sundry": _find(r"Sundry charges\s+" + MONEY, p1),
        "total_charge": _find(r"Total charge\s+" + MONEY, p1),
        "vat": _find(r"\nVAT\s+" + MONEY, p1),
        "total_charges": _find(r"Total Charges\s+" + MONEY, p1),
        "amount_due": _find(r"Please pay\s+" + MONEY, p1),
        "credit_total": _find(r"Credit total\s+" + MONEY, p1),
    }
    for key in ("water", "wastewater", "total_charge"):
        if summary[key] is None:
            missing.append(f"page 1: {key}")
    if not number:
        missing.append("page 1: document number")
    if not period:
        missing.append("page 1: billing period")

    # Page 3: account transactions and adjustment notes
    p3 = doc.text(2) if doc.page_count >= 3 else ""
    transactions = []
    for m in re.finditer(
        r"^(Payment|Credit note|Replacement invoice)\s+(\S+)\s+([\d,]+\.\d{2}(?: CR)?)\s+" + DATE_NUM,
        p3,
        re.M,
    ):
        kind, ref, amount, when = m.groups()
        transactions.append(
            {
                "type": {"Payment": "payment", "Credit note": "credit_note",
                         "Replacement invoice": "replacement_invoice"}[kind],
                "reference": ref,
                "amount_pence": to_pence(amount),
                "date": iso(parse_uk_date(when)),
                "source": {"page": 3},
            }
        )
    adjustment_note = None
    if "Adjustment reference" in p3:
        adjustment_note = " ".join(p3.split("Adjustment reference", 1)[1].split("Unicorn Water Page")[0].split())

    # Page 4: crop off the glossary sidebar so it doesn't bleed into the data
    if doc.page_count < 4:
        missing.append("page 4: meter readings and charges (page missing)")
        raise TemplateMismatch(missing)
    w, h = doc.page_size(3)
    p4 = doc.text(3, crop=(0, 0, w * 0.75, h))

    spids = [
        {"service": "wastewater" if kind.startswith("Waste") else "water", "spid": spid}
        for kind, spid in re.findall(r"(Wastewater SPID|Water SPID):\s+(\S+)", p4)
    ]
    address = _find(r"SPID Address:\s+(.+)", p4)
    tariffs = re.findall(r"(Retail Default \w+ \([^)]+\)|[A-Z][\w ]+ Tariff \([^)]+\))", p4)
    inv_period = re.search(r"Invoice Period:\s+From " + DATE_NUM + r" to " + DATE_NUM, p4)

    meters = [
        {"serial": s, "size_mm": int(size), "consumption_m3": qty, "return_to_sewer_pct": rts}
        for s, size, qty, rts in re.findall(r"^(\d{6,})\s+(\d+)\s+(-?\d+(?:\.\d+)?)\s+(\d+\.\d+)\s*$", p4, re.M)
    ]
    reads = []
    for serial, a_val, a_type, a_date, b_val, b_type, b_date, cons in re.findall(
        r"^(\d{6,})\s+(\d+) ([EVAC])\s+" + DATE_NUM + r"\s+(\d+) ([EVAC])\s+" + DATE_NUM + r"\s+(-?\d+(?:\.\d+)?)\s*$",
        p4,
        re.M,
    ):
        kind = {"E": "estimated", "V": "actual", "A": "actual", "C": "customer"}
        reads.append(
            {
                "meter_serial": serial,
                "from": {"date": iso(parse_uk_date(a_date)), "value": int(a_val), "type": kind[a_type]},
                "to": {"date": iso(parse_uk_date(b_date)), "value": int(b_val), "type": kind[b_type]},
                "consumption_m3": cons,
                "source": {"page": 4},
            }
        )

    charges = []
    section = "volumetric"
    lines = p4.splitlines()
    line_re = re.compile(
        r"^(?P<desc>.+?)\s*\((?P<basis>[RW])\)\s*(?P<rate>\d+\.\d+)\s+(?P<qty>-?[\d.]+)\s+(?P<unit>M3|DAYS)\s+"
        r"(?P<net>-?[\d,]+\.\d{2})\s+(?P<vatcode>[A-Z])\s+(?P<vat>-?[\d,]+\.\d{2})\s+(?P<gross>-?[\d,]+\.\d{2})\s*$"
    )
    for i, line in enumerate(lines):
        if line.startswith("Fixed Charges"):
            section = "standing"
        m = line_re.match(line.strip())
        if not m:
            continue
        desc = m["desc"].strip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if re.fullmatch(r"[A-Z][a-z]+", nxt):  # wrapped description, e.g. "Volumetric"
            desc = f"{desc} {nxt}"
        service = "wastewater" if re.search(r"sewer|waste|drainage", desc, re.I) else "water"
        unit = "m3" if m["unit"] == "M3" else "day"
        charges.append(
            {
                "service": service,
                "charge_type": "volumetric" if unit == "m3" else "standing",
                "description": desc,
                "charge_basis": "retail" if m["basis"] == "R" else "wholesale",
                "quantity": m["qty"],
                "unit": unit,
                "unit_rate_gbp": m["rate"],
                "net_pence": to_pence(m["net"]),
                "vat_code": m["vatcode"],
                "vat_pence": to_pence(m["vat"]),
                "gross_pence": to_pence(m["gross"]),
                "source": {"page": 4},
            }
        )
    detail_total = re.search(
        r"Net \(£\) VAT \(£\) Gross \(£\)\s*\n\s*(-?[\d,]+\.\d{2}(?: CR)?)\s+(-?[\d,]+\.\d{2}(?: CR)?)\s+(-?[\d,]+\.\d{2}(?: CR)?)",
        p4,
    )

    if not reads:
        missing.append("page 4: meter readings")
    if not charges:
        missing.append("page 4: charge lines")
    if missing:
        raise TemplateMismatch(missing)

    sign = -1 if is_credit else 1

    def signed(v):
        return None if v is None else sign * abs(v)

    # Credit notes print positive line amounts; store them negative so a ledger sums to cash.
    if is_credit:
        for c in charges:
            for k in ("net_pence", "vat_pence", "gross_pence"):
                c[k] = signed(c[k])

    total = to_pence(summary["total_charge"])
    vat = to_pence(summary["vat"]) or 0
    cancels = replaces = cancelled_by = None
    if adjustment_note:
        cancels = _find(r"cancels invoice (\d+)", adjustment_note) if is_credit else None
        if not is_credit:
            replaces = _find(r"Invoice (\d+) was cancelled", adjustment_note)
            cancelled_by = _find(r"cancelled by credit note (\d+)", adjustment_note)

    start, end = parse_uk_date(period.group(1)), parse_uk_date(period.group(2))
    return {
        "document": {
            "supplier": SUPPLIER,
            "document_type": "credit_note" if is_credit else "invoice",
            "document_number": number,
            "issue_date": iso(parse_uk_date(issue)) if issue else None,
            "due_date": iso(parse_uk_date(due)) if due and not is_credit else None,
            "account_number": account,
            "customer_name": customer,
            "period": {"start": iso(start), "end": iso(end), "days": (end - start).days + 1},
            "detail_page_period": (
                {"start": iso(parse_uk_date(inv_period.group(1))), "end": iso(parse_uk_date(inv_period.group(2)))}
                if inv_period else None
            ),
            "links": {
                "cancels": cancels,
                "replaces": replaces,
                "replacement_for_credit_note": cancelled_by,
            },
            "supplier_note": adjustment_note,
        },
        "supply": {
            "site_address": address,
            "supply_points": spids,
            "tariffs": tariffs,
            "meters": meters,
        },
        "meter_reads": reads,
        "charges": charges,
        "totals": {
            "water_pence": signed(to_pence(summary["water"])),
            "wastewater_pence": signed(to_pence(summary["wastewater"])),
            "sundry_pence": signed(to_pence(summary["sundry"]) or 0),
            "net_pence": signed(total - vat if total is not None else None),
            "vat_pence": signed(vat),
            "gross_pence": signed(total),
            "detail_page_gross_pence": signed(to_pence(detail_total.group(3))) if detail_total else None,
            "source": {"page": 1},
        },
        "account": {
            "previous_balance_pence": to_pence(summary["previous_balance"]),
            "payments_received_pence": to_pence(summary["payments_received"]),
            "balance_brought_forward_pence": to_pence(summary["balance_brought_forward"]),
            "transactions": transactions,
            "amount_due_pence": 0 if is_credit else to_pence(summary["amount_due"]),
        },
        "extraction": {
            "method": "template",
            "template": f"{TEMPLATE_ID}@{TEMPLATE_VERSION}",
            "confidence": "high",
        },
    }
