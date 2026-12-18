"""One entry point for a file and one for a batch.

Route: unreadable file -> rejected with a reason
       known layout     -> fixed-rules template
       unknown layout   -> AI fallback (only if enabled), else needs review
Every route ends in the same validation, so no number reaches the output
without being checked against the bill's own arithmetic.
"""
import os
import re

from . import __version__
from .extract import UnreadableDocument, open_document
from .insights import build_insights
from .templates import find_template
from .templates.unicorn_water import TemplateMismatch
from .validate import check_batch, check_document, finalise_status, flag

SCHEMA_VERSION = "1.0"

REJECT_ACTIONS = {
    "NOT_A_PDF": ("This file isn't a PDF.", "Send the bill as the PDF from the supplier's portal or email."),
    "PASSWORD_PROTECTED": ("This PDF is password protected.", "Send an unlocked copy, or tell us the password separately."),
    "CORRUPT_PDF": ("This PDF is damaged and can't be opened.", "Download the bill again from the supplier's portal."),
    "NO_TEXT_LAYER": (
        "This looks like a scan or photo, so there's no text to read.",
        "Send the original PDF from the supplier if you have it. Scans aren't supported yet.",
    ),
}


def _guess_kind(text: str) -> tuple[str, str, str]:
    t = text.lower()
    if "kwh" in t and "m3" not in t:
        return ("electricity_or_gas_bill", "This looks like an energy bill, not a water bill.",
                "Energy bills aren't covered by this parser yet. We'll add them if you'd like them included.")
    if "statement of account" in t or ("statement" in t and "bill number" not in t and "invoice" not in t):
        return ("statement", "This looks like an account statement, not a bill.",
                "Statements aren't used for charges, so nothing was added. No action needed.")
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
        pdf = open_document(filename, data)
    except UnreadableDocument as e:
        out = _empty(filename, sha, None, "unknown", "rejected")
        msg, action = REJECT_ACTIONS.get(e.code, (e.detail, "Resend the document."))
        out["validation"]["flags"].append(flag(e.code, "error", msg, action))
        return out

    try:
        template = find_template(pdf)
        if template:
            try:
                parsed = template.parse(pdf)
            except TemplateMismatch as e:
                out = _empty(filename, sha, pdf.page_count, "invoice", "needs_review")
                out["document"]["supplier"] = template.SUPPLIER
                out["extraction"]["method"] = f"template:{template.TEMPLATE_ID}"
                out["validation"]["flags"].append(flag(
                    "MISSING_SECTION", "error",
                    "We recognised this supplier's bill but couldn't find: " + "; ".join(e.missing) + ".",
                    "Check the file has all its pages, or resend the full bill.",
                ))
                return out
        else:
            text = pdf.all_text()
            kind, msg, action = _guess_kind(text)
            code = {"electricity_or_gas_bill": "UNSUPPORTED_UTILITY", "statement": "NOT_A_BILL"}.get(kind, "UNRECOGNISED_LAYOUT")
            if use_ai and kind in ("water_bill_unknown_layout", "unknown"):
                from .ai_fallback import extract_with_ai
                parsed = extract_with_ai(pdf, text)
            else:
                out = _empty(filename, sha, pdf.page_count, kind, "needs_review")
                out["validation"]["flags"].append(flag(code, "error", msg, action))
                return out
    finally:
        pdf.close()

    doc = {"schema_version": SCHEMA_VERSION,
           "source": {"filename": filename, "sha256": sha, "pages": pdf.page_count}}
    doc.update(parsed)
    doc["extraction"]["parser_version"] = __version__
    doc["document"].setdefault("status", "current")
    if doc["document"]["document_type"] not in ("invoice", "credit_note") or not doc["document"].get("period") \
            or doc["totals"].get("gross_pence") is None:
        doc["document"]["status"] = "needs_review"
        doc["validation"] = {"status": "needs_review", "flags": [flag(
            "NOT_A_USABLE_BILL", "error",
            f"This was read as a '{doc['document']['document_type']}', or it's missing a billing period or total, "
            "so nothing was added to your figures.",
            "A person at VoltView will look at it. No action needed unless it's a bill you expected us to count.",
        )]}
        return doc
    doc["validation"] = {"status": "ok", "flags": check_document(doc)}
    if doc["extraction"]["method"] == "ai":
        doc["validation"]["flags"].append(flag(
            "AI_EXTRACTED", "warning",
            "This bill's layout was new to us, so it was read by AI and then checked against its own arithmetic.",
            "A person at VoltView spot-checks AI-read bills before they're final.",
        ))
    finalise_status(doc)
    return doc


def parse_batch(files: list[tuple[str, bytes]], use_ai: bool | None = None) -> dict:
    docs = [parse_file(name, data, use_ai) for name, data in files]
    readable = [d for d in docs if d["document"]["status"] not in ("rejected",) and d["document"].get("period")]
    account_flags = check_batch(readable)
    for d in docs:
        finalise_status(d)
    for d in docs:
        if d["document"]["status"] in ("rejected", "needs_review") and not d["document"].get("period"):
            d["validation"]["status"] = "needs_review"
    insights = build_insights([d for d in readable if d["document"]["status"] != "duplicate"])
    counted = [d for d in readable if d["document"]["document_type"] == "invoice"
               and d["document"]["status"] in ("current", "replacement")]
    summary = {
        "documents_received": len(docs),
        "bills_counted": len(counted),
        "cancelled_bills": sum(1 for d in docs if d["document"]["status"] == "cancelled"),
        "credit_notes": sum(1 for d in docs if d["document"]["status"] == "credit_note"),
        "duplicates_ignored": sum(1 for d in docs if d["document"]["status"] == "duplicate"),
        "needs_review": sum(1 for d in docs if d["validation"]["status"] == "needs_review"),
        "total_billed_pence": sum(d["totals"]["gross_pence"] for d in counted),
        "total_water_m3": str(sum(int(r["consumption_m3"]) for d in counted for r in d["meter_reads"])),
    }
    return {"schema_version": SCHEMA_VERSION, "parser_version": __version__, "summary": summary,
            "insights": insights, "account_flags": account_flags, "documents": docs}


def sort_key(doc):
    d = doc["document"]
    p = (d.get("period") or {}).get("start") or "9999"
    return (p, d.get("issue_date") or "", d.get("document_number") or "")
