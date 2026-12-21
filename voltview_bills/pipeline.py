"""One entry point for a file and one for a batch.

Route: unreadable file -> rejected with a reason
       known layout     -> fixed-rules template
       unknown layout   -> AI fallback (only if enabled), else needs review
Every route ends in the same validation, so no number reaches the output
without being checked against the bill's own arithmetic.
"""
import os
import re
from datetime import date
from decimal import Decimal

from . import __version__
from .extract import UnreadableDocument, open_document
from .insights import build_insights
from .templates import find_template
from .templates.unicorn_water import TemplateMismatch
from .payments import assign_payment_status, load_accounts, missing_bill_checks
from .validate import check_batch, check_document, finalise_status, flag, summarise_checks

SCHEMA_VERSION = "1.0"

REJECT_ACTIONS = {
    "NOT_A_PDF": ("This file isn't a PDF.", "Send the bill as the PDF from the supplier's portal or email."),
    "PASSWORD_PROTECTED": ("This PDF is password protected.", "Send an unlocked copy, or tell us the password separately."),
    "CORRUPT_PDF": ("This PDF is damaged and can't be opened.", "Download the bill again from the supplier's portal."),
    "NO_TEXT_LAYER": (
        "This looks like a scan or photo, so there's no text to read.",
        "Send the original PDF from the supplier if you have it. With the AI reader on, scans are read from the page images.",
    ),
}


def _guess_kind(text: str, part_scanned: bool = False) -> tuple[str, str, str]:
    t = text.lower()
    # Gas bills print m3 as well as kWh, so "kWh and no m3" misses them. Look for energy-only words.
    energy_words = ("mprn", "mpan", "calorific value", "climate change levy", "gas invoice",
                    "electricity invoice", "meter point reference", "supply number", "p per kwh", "p/kwh")
    water_words = ("wastewater", "waste water", "sewer", "sewage", "trade effluent", "spid")
    # Whole words only: "mpan" is inside "company".
    has = lambda words: any(re.search(r"\b" + re.escape(w) + r"\b", t) for w in words)
    if has(energy_words) or (has(("kwh",)) and not has(water_words)):
        return ("electricity_or_gas_bill", "This looks like an energy bill, not a water bill.",
                "Energy bills aren't covered by this parser yet. We'll add them if you'd like them included.")
    if "statement of account" in t or ("statement" in t and "bill number" not in t and "invoice" not in t):
        return ("statement", "This looks like an account statement, not a bill.",
                "Statements aren't used for charges, so nothing was added. No action needed.")
    looks_like_a_bill = re.search(r"\b(amount due|total due|balance due|please pay|bill number|invoice number|"
                                  r"invoice no|bill date|tax point|charges for)\b", t)
    if t.strip() and not looks_like_a_bill and not part_scanned:   # the bill words may be on the scanned page
        return ("not_a_bill", "This doesn't look like a bill: there's no bill number or amount to pay. "
                "It may be a letter or notice from the supplier.",
                "Nothing was added to your figures. If it's a bill, resend the full PDF.")
    if "water" in t or "sewer" in t or "wastewater" in t:
        return ("water_bill_unknown_layout", "This is a water bill in a layout we haven't seen before.",
                "We'll add this supplier's layout. Until then a person at VoltView will enter it.")
    return ("unknown", "We couldn't tell what this document is.", "Check it's a utility bill and resend.")


def _empty(filename, sha, pages, doc_type, status):
    return {
        "schema_version": SCHEMA_VERSION,
        "source": {"filename": filename, "sha256": sha, "pages": pages},
        "document": {"document_type": doc_type, "status": status, "supplier": None, "document_number": None,
                     "links": {}, "period": None},
        "supply": {}, "meter_reads": [], "charges": [], "totals": {}, "account": {},
        "extraction": {"method": "none", "parser_version": __version__},
        "validation": {"status": "needs_review", "flags": []},
    }


def parse_file(filename: str, data: bytes, use_ai: bool | None = None) -> dict:
    if use_ai is None:
        use_ai = bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get("VOLTVIEW_AI_FALLBACK", "1") == "1"
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    try:
        pdf = open_document(filename, data, allow_scanned=bool(use_ai))
    except UnreadableDocument as e:
        out = _empty(filename, sha, None, "unknown", "rejected")
        msg, action = REJECT_ACTIONS.get(e.code, (e.detail, "Resend the document."))
        out["validation"]["flags"].append(flag(e.code, "error", msg, action))
        return out

    try:
        template = find_template(pdf)
        starts = template.first_pages(pdf) if template and hasattr(template, "first_pages") else []
        if len(starts) > 1:
            out = _empty(filename, sha, pdf.page_count, "invoice", "needs_review")
            out["document"]["supplier"] = template.SUPPLIER
            out["extraction"]["method"] = f"template:{template.TEMPLATE_ID}"
            out["validation"]["flags"].append(flag(
                "SEVERAL_DOCUMENTS_IN_FILE", "error",
                f"This file holds {len(starts)} bills or credit notes (they start on pages "
                + ", ".join(map(str, starts)) + "). We read one document per file, so none of them were counted.",
                "Save each bill as its own PDF and send them again.",
            ))
            return out
        if template:
            try:
                parsed = template.parse(pdf)
            except (TemplateMismatch, ValueError) as e:
                # ValueError: a value we found but couldn't read, such as the date "31 June 2026"
                if not isinstance(e, TemplateMismatch):
                    e = TemplateMismatch([f"a value we could read ({str(e)[:100]})"])
                out = _empty(filename, sha, pdf.page_count, "invoice", "needs_review")
                out["document"]["supplier"] = template.SUPPLIER
                out["extraction"]["method"] = f"template:{template.TEMPLATE_ID}"
                odd = []
                if pdf.rotated_pages():
                    odd.append("page " + ", ".join(map(str, pdf.rotated_pages())) + " is turned sideways or upside down")
                if pdf.pages_without_text():
                    odd.append("page " + ", ".join(map(str, pdf.pages_without_text())) + " is a scan with no readable text")
                out["validation"]["flags"].append(flag(
                    "MISSING_SECTION", "error",
                    "We recognised this supplier's bill but couldn't find: " + "; ".join(e.missing) + "."
                    + (" Likely reason: " + "; ".join(odd) + "." if odd else ""),
                    "Resend the original PDF from the supplier." if odd else "Check the file has all its pages, or resend the full bill.",
                ))
                return out
            scanned = pdf.pages_without_text()
            if scanned:
                parsed.setdefault("_extra_flags", []).append(flag(
                    "PAGE_NOT_READ", "warning",
                    f"Page {', '.join(map(str, scanned))} of this bill is a scan with no readable text, so nothing on it was "
                    "read. On Unicorn bills page 3 lists the payments received, so earlier bills may show as unconfirmed.",
                    "Resend the original PDF from the supplier if you have it.",
                ))
        else:
            text = pdf.all_text()
            scanned = pdf.pages_without_text()
            kind, msg, action = _guess_kind(text, part_scanned=bool(scanned))
            code = {"electricity_or_gas_bill": "UNSUPPORTED_UTILITY", "statement": "NOT_A_BILL",
                    "not_a_bill": "NOT_A_BILL"}.get(kind, "UNRECOGNISED_LAYOUT")
            if pdf.rotated_pages() and kind in ("water_bill_unknown_layout", "unknown", "not_a_bill"):
                msg += f" Page {', '.join(map(str, pdf.rotated_pages()))} is turned sideways or upside down, which can stop us recognising it."
                action = "Resend the original PDF from the supplier."
            if use_ai and kind in ("water_bill_unknown_layout", "unknown"):
                from .ai_fallback import extract_with_ai
                # Any scanned page means the text alone is incomplete (often the front page with the
                # total is the scan), so the AI gets the page images instead of partial text.
                try:
                    parsed = extract_with_ai(pdf, text, as_images=bool(scanned))
                except Exception as e:      # network, cut-off answer, bad JSON: hold this bill, don't stop the batch
                    out = _empty(filename, sha, pdf.page_count, kind, "needs_review")
                    out["validation"]["flags"].append(flag(
                        "AI_READ_FAILED", "error",
                        "The AI reader couldn't read this bill ("
                        + ("it isn't set up on this server" if "api_key" in str(e).lower() or "auth" in type(e).__name__.lower()
                           else str(e)[:120] or type(e).__name__) + ").",
                        "A person at VoltView will enter it. Nothing was added to your figures.",
                    ))
                    return out
            elif scanned and kind in ("water_bill_unknown_layout", "unknown"):
                out = _empty(filename, sha, pdf.page_count, kind, "needs_review")
                out["validation"]["flags"].append(flag(
                    "PARTLY_SCANNED", "error",
                    f"Page(s) {', '.join(map(str, scanned))} of {pdf.page_count} are scanned images with no readable text, "
                    "so we can't read the whole bill from its text.",
                    "Turn on the AI reader (it reads page images), or ask the supplier for the original PDF.",
                ))
                return out
            else:
                out = _empty(filename, sha, pdf.page_count, kind, "needs_review")
                out["validation"]["flags"].append(flag(code, "error", msg, action))
                return out
    finally:
        pdf.close()

    doc = {"schema_version": SCHEMA_VERSION,
           "source": {"filename": filename, "sha256": sha, "pages": pdf.page_count}}
    extra_flags = parsed.pop("_extra_flags", [])
    doc.update(parsed)
    doc["extraction"]["parser_version"] = __version__
    doc["document"].setdefault("status", "current")
    if doc["extraction"].get("utility") not in (None, "water"):
        doc["document"]["status"] = "needs_review"
        doc["validation"] = {"status": "needs_review", "flags": [flag(
            "UNSUPPORTED_UTILITY", "error",
            f"This is a {doc['extraction']['utility']} bill, not a water bill.",
            "Energy bills aren't covered by this parser yet. We'll add them if you'd like them included.")]}
        return doc
    if doc["document"]["document_type"] not in ("invoice", "credit_note") or not doc["document"].get("period") \
            or doc["totals"].get("gross_pence") is None:
        doc["document"]["status"] = "needs_review"
        doc["validation"] = {"status": "needs_review", "flags": [flag(
            "NOT_A_USABLE_BILL", "error",
            ("This has no billing period printed (often a re-bill or account adjustment)"
             if doc["document"]["document_type"] in ("invoice", "credit_note") and not doc["document"].get("period")
             else f"This was read as a '{doc['document']['document_type']}', or it's missing a total")
            + ", so nothing was added to your figures.",
            "A person at VoltView will look at it. No action needed unless it's a bill you expected us to count.",
        )]}
        return doc
    doc["validation"] = {"status": "ok", "flags": check_document(doc) + extra_flags}
    if doc["extraction"]["method"] == "ai":
        doc["validation"]["flags"].append(flag(
            "AI_EXTRACTED", "warning",
            "This bill's layout was new to us, so it was read by AI and then checked against its own arithmetic.",
            "A person at VoltView spot-checks AI-read bills before they're final.",
        ))
        if doc["extraction"].get("unreadable_values"):
            doc["validation"]["flags"].append(flag(
                "AI_VALUE_UNREADABLE", "error",
                "Some printed amounts weren't numbers we could use: " + "; ".join(doc["extraction"]["unreadable_values"][:3]) + ".",
                "A person at VoltView will check these lines against the PDF.",
            ))
        if doc["extraction"].get("read_from") == "page_images":
            doc["validation"]["flags"].append(flag(
                "READ_FROM_SCAN", "warning",
                "Some pages were scans, so the AI read them from the page images. Bank details on those pages "
                "couldn't be blanked out before sending.",
                "Check the totals against the paper bill before paying.",
            ))
    finalise_status(doc)
    summarise_checks(doc, include_batch=False)
    return doc


def parse_file_safely(filename: str, data: bytes, use_ai: bool | None) -> dict:
    """One file that breaks the parser in a way nobody foresaw is held for a person,
    and the rest of the batch still goes through."""
    try:
        return parse_file(filename, data, use_ai)
    except Exception as e:
        import hashlib
        out = _empty(filename, hashlib.sha256(data).hexdigest(), None, "unknown", "needs_review")
        out["validation"]["flags"].append(flag(
            "PARSER_ERROR", "error",
            f"Something in this file stopped us reading it ({type(e).__name__}: {str(e)[:100]}).",
            "A person at VoltView will enter it. Nothing from this file was added to your figures.",
        ))
        return out


def parse_batch(files: list[tuple[str, bytes]], use_ai: bool | None = None, as_of: date | None = None,
                accounts_config: str | None = None) -> dict:
    """as_of: the date "overdue" and "late" are judged against (default: today).
    accounts_config: per-account settings such as payment method (config/accounts.json)."""
    as_of = as_of or date.today()
    docs = [parse_file_safely(name, data, use_ai) for name, data in files]
    readable = [d for d in docs if d["document"]["status"] not in ("rejected",) and d["document"].get("period")]
    account_flags = check_batch(readable)
    account_flags += assign_payment_status(readable, as_of, load_accounts(accounts_config))
    account_flags += missing_bill_checks(readable, as_of)
    for d in docs:
        finalise_status(d)
        summarise_checks(d, include_batch=True)
    for d in docs:
        if d["document"]["status"] in ("rejected", "needs_review") and not d["document"].get("period"):
            d["validation"]["status"] = "needs_review"
    accounts = sorted({(d["document"].get("account_number"), d.get("supply", {}).get("site_address"))
                       for d in readable if d["document"]["status"] in ("current", "replacement", "cancelled", "credit_note")
                       and d["document"].get("account_number")})
    if len({a for a, _ in accounts}) > 1:
        account_flags.append(flag(
            "SEVERAL_ACCOUNTS", "warning",
            f"These documents cover {len({a for a, _ in accounts})} accounts: "
            + "; ".join(f"{a} ({(site or '').splitlines()[0] if site else 'no address'})" for a, site in accounts)
            + ". Totals add them together; the Site column shows which is which.",
            "Check every account here is one of yours.",
        ))
    insights = build_insights([d for d in readable if d["document"]["status"] != "duplicate"])
    counted = [d for d in readable if d["document"]["document_type"] == "invoice"
               and d["document"]["status"] in ("current", "replacement")]
    rec = lambda r: [d for d in docs if d.get("payment", {}).get("recommendation") == r]
    summary = {
        "documents_received": len(docs),
        "bills_counted": len(counted),
        "cancelled_bills": sum(1 for d in docs if d["document"]["status"] == "cancelled"),
        "credit_notes": sum(1 for d in docs if d["document"]["status"] == "credit_note"),
        "duplicates_ignored": sum(1 for d in docs if d["document"]["status"] == "duplicate"),
        "needs_review": sum(1 for d in docs if d["validation"]["status"] == "needs_review"),
        "total_billed_pence": sum(d["totals"].get("gross_pence") or 0 for d in counted),
        "total_water_m3": str(sum((Decimal(str(r["consumption_m3"])) for d in counted for r in d["meter_reads"]),
                                  Decimal(0))),
        "as_of": as_of.isoformat(),
        "to_pay": len(rec("pay")),
        "to_pay_pence": sum(d["account"].get("amount_due_pence") or 0 for d in rec("pay")),
        "on_hold": len(rec("hold")),
        "on_hold_pence": sum(d["account"].get("amount_due_pence") or 0 for d in rec("hold")),
        "to_query": len(rec("query")),
        "already_paid": sum(1 for d in docs if d.get("payment", {}).get("status") == "paid"),
    }
    return {"schema_version": SCHEMA_VERSION, "parser_version": __version__, "summary": summary,
            "insights": insights, "account_flags": account_flags, "documents": docs}


def sort_key(doc):
    d = doc["document"]
    p = (d.get("period") or {}).get("start") or "9999"
    return (p, d.get("issue_date") or "", d.get("document_number") or "")
