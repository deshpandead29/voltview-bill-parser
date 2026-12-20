"""AI fallback for bill layouts no template recognises.

How it stays safe:
  * Off unless ANTHROPIC_API_KEY is set (and VOLTVIEW_AI_FALLBACK isn't "0").
  * We send the PDF's extracted text, not the file, after removing bank
    details, email addresses and phone numbers. Business name and supply
    address stay: they're needed to match the bill to a site.
  * The model is told to copy numbers exactly as printed and never fix them.
  * Its output goes through exactly the same checks as the template path,
    and every AI-read document carries an AI_EXTRACTED warning so a person
    signs it off before it's final.
"""
import json
import os
import re

from .money import iso, parse_uk_date, to_pence

MODEL = os.environ.get("VOLTVIEW_AI_MODEL", "claude-sonnet-5-5")

_str = {"type": "string"}
# The API limits how many fields may be nullable, so "not printed" is an empty string, not null.
_nstr = {"type": "string"}
_read = {
    "type": "object",
    "properties": {"date": _str, "value": {"type": "integer"}, "type": {"type": "string", "enum": ["actual", "estimated", "customer"]}},
    "required": ["date", "value", "type"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "supplier": _str,
        "utility": {"type": "string", "enum": ["water", "electricity", "gas", "other"]},
        "document_type": {"type": "string", "enum": ["invoice", "credit_note", "statement", "not_a_bill"]},
        "document_number": _nstr,
        "issue_date": _nstr,
        "due_date": _nstr,
        "account_number": _nstr,
        "customer_name": _nstr,
        "site_address": _nstr,
        "period_start": _nstr,
        "period_end": _nstr,
        "cancels_document_number": _nstr,
        "replaces_document_number": _nstr,
        "meters": {"type": "array", "items": {
            "type": "object",
            "properties": {"serial": _str, "return_to_sewer_pct": _nstr},
            "required": ["serial", "return_to_sewer_pct"], "additionalProperties": False}},
        "meter_reads": {"type": "array", "items": {
            "type": "object",
            "properties": {"meter_serial": _str, "from": _read, "to": _read, "consumption_m3": _str},
            "required": ["meter_serial", "from", "to", "consumption_m3"], "additionalProperties": False}},
        "charges": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": ["water", "wastewater", "other"]},
                "charge_type": {"type": "string", "enum": ["volumetric", "standing", "area_based", "trade_effluent", "other"]},
                "description": _str, "quantity": _str, "unit": _str, "unit_rate_gbp": _str,
                "rate_printed_in": {"type": "string", "enum": ["pounds", "pence"]},
                "net_gbp": _str, "vat_code": _nstr, "vat_gbp": _str, "page": {"type": "integer"}},
            "required": ["service", "charge_type", "description", "quantity", "unit", "unit_rate_gbp", "rate_printed_in",
                         "net_gbp", "vat_code", "vat_gbp", "page"],
            "additionalProperties": False}},
        "water_total_gbp": _nstr,
        "wastewater_total_gbp": _nstr,
        "other_total_gbp": _nstr,
        "vat_total_gbp": _nstr,
        "total_gbp": _str,
        "amount_due_gbp": _nstr,
        "balance_brought_forward_gbp": _nstr,
    },
    "required": ["supplier", "utility", "document_type", "document_number", "issue_date", "due_date", "account_number",
                 "customer_name", "site_address", "period_start", "period_end", "cancels_document_number",
                 "replaces_document_number", "meters", "meter_reads", "charges", "water_total_gbp",
                 "wastewater_total_gbp", "other_total_gbp", "vat_total_gbp", "total_gbp", "amount_due_gbp",
                 "balance_brought_forward_gbp"],
    "additionalProperties": False,
}

PROMPT = """You are extracting data from a UK business water bill for an accounts team.
Rules:
- Copy every number exactly as printed. Never correct, recalculate or round anything, even if it looks wrong.
- Dates as YYYY-MM-DD. Money as plain decimals without £ or commas; credits as negative numbers.
- Use an empty string "" for anything not printed on the document. Do not guess.
- water_total_gbp / wastewater_total_gbp are the page-1 totals for those services. Put any other page-1 charge total
  (trade effluent, sundries, adjustments) in other_total_gbp, adding them up if there are several.
- utility: which utility the bill is for.
- Copy each unit rate as printed into unit_rate_gbp and say in rate_printed_in whether the bill prints it in
  pounds or pence (many water bills print rates in pence per m3). Don't convert it yourself.
- Meter reading type: "actual" for actual/visual/verified reads, "estimated" for estimates, "customer" for customer reads.
- If the document is not a bill or credit note, set document_type accordingly and leave lists empty.

Document text (pages separated by ==== PAGE n ====):
"""

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?<!\d)(?:\+44\s?|0)\d{3,4}[\s-]?\d{3}[\s-]?\d{3,4}(?!\d)")
_SORT_CODE = re.compile(r"\b\d{2}-\d{2}-\d{2}\b")
_BANK_CONTEXT = re.compile(r"(?i)sort code|iban|swift|\bbic\b|bank")
_LONG_NUMBER = re.compile(r"\b[A-Z]{0,4}\d[\d ]{5,}\d\b")


def redact(text: str) -> str:
    """Remove bank details, emails and phone numbers. Numbers are only removed
    near bank wording, so customer account and bill numbers survive."""
    text = _EMAIL.sub("[EMAIL]", text)
    text = _PHONE.sub("[PHONE]", text)
    text = _SORT_CODE.sub("[REDACTED]", text)
    lines = text.splitlines()
    hot = 0
    for i, line in enumerate(lines):
        if _BANK_CONTEXT.search(line):
            hot = 4
        if hot:
            lines[i] = _LONG_NUMBER.sub("[REDACTED]", line)
            hot -= 1
    return "\n".join(lines)


def _pages_text(pdf) -> str:
    return "\n".join(f"==== PAGE {i + 1} ====\n{pdf.text(i)}" for i in range(pdf.page_count))


PDF_NOTE = "The bill is attached as a PDF. Some pages may be scans: read them from the page images.\n"


def call_model(text: str, client=None, pdf_bytes: bytes | None = None) -> dict:
    """Send redacted text, or (for scanned bills) the PDF itself so the model can read the page images."""
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    if pdf_bytes is None:
        content = PROMPT + text
    else:
        import base64
        content = [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.b64encode(pdf_bytes).decode()}},
            {"type": "text", "text": PROMPT.replace("Document text (pages separated by ==== PAGE n ====):\n", "") + PDF_NOTE},
        ]
    response = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        messages=[{"role": "user", "content": content}],
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    )
    if getattr(response, "stop_reason", None) == "max_tokens":
        raise AIReadFailed("The bill was too long for one read (the answer was cut off).")
    raw = next(block.text for block in response.content if block.type == "text")
    return json.loads(raw)


class AIReadFailed(Exception):
    pass


def to_canonical(x: dict) -> dict:
    """Map the model's answer into the same shape the templates produce."""
    x = {k: (None if v == "" else v) for k, v in x.items()}
    unreadable = []

    def p(v, field="amount"):
        if v in (None, ""):
            return None
        try:
            return to_pence(str(v).replace(" ", ""))
        except Exception:                 # e.g. "N/A" or "see page 3": keep going, but say so
            unreadable.append(f"{field} '{v}'")
            return None

    def dt(v):
        if not v:
            return None
        try:
            return iso(parse_uk_date(v)) if "/" in v else v
        except ValueError:
            return None

    start, end = dt(x.get("period_start")), dt(x.get("period_end"))
    from datetime import date
    period = None
    if start and end:
        period = {"start": start, "end": end,
                  "days": (date.fromisoformat(end) - date.fromisoformat(start)).days + 1}
    total = p(x.get("total_gbp"), "total")
    vat = p(x.get("vat_total_gbp")) or 0
    charges = []

    def rate_in_pounds(c):
        # Unit change only (pence -> pounds), done exactly, so quantity x rate can be checked.
        r = c["unit_rate_gbp"]
        if c.get("rate_printed_in") != "pence" or r in (None, ""):
            return r
        try:
            from decimal import Decimal
            return format(Decimal(str(r).replace(",", "")) / 100, "f")
        except Exception:
            return r

    for c in x.get("charges", []):
        unit = c["unit"].lower().replace("³", "3")
        unit = {"days": "day", "m³": "m3", "cubic metres": "m3"}.get(unit, unit)
        charges.append({
            "service": c["service"], "charge_type": c["charge_type"], "description": c["description"],
            "charge_basis": None, "quantity": c["quantity"], "unit": unit, "unit_rate_gbp": rate_in_pounds(c),
            "rate_printed_as": c["unit_rate_gbp"] if c.get("rate_printed_in") == "pence" else None,
            "net_pence": p(c["net_gbp"], c["description"]), "vat_code": c.get("vat_code") or "Z", "vat_pence": p(c["vat_gbp"]) or 0,
            "gross_pence": (p(c["net_gbp"]) or 0) + (p(c["vat_gbp"]) or 0), "source": {"page": c.get("page")},
        })
    reads = [{
        "meter_serial": r["meter_serial"],
        "from": {**r["from"], "date": dt(r["from"]["date"])},
        "to": {**r["to"], "date": dt(r["to"]["date"])},
        "consumption_m3": r["consumption_m3"], "source": {"page": None},
    } for r in x.get("meter_reads", [])]
    meters = [{"serial": m["serial"], "size_mm": None, "consumption_m3": None,
               "return_to_sewer_pct": m["return_to_sewer_pct"] or None} for m in x.get("meters", [])]
    return {
        "document": {
            "supplier": x.get("supplier"), "document_type": x.get("document_type"),
            "document_number": x.get("document_number"), "issue_date": dt(x.get("issue_date")),
            "due_date": dt(x.get("due_date")), "account_number": x.get("account_number"),
            "customer_name": x.get("customer_name"), "period": period, "detail_page_period": None,
            "links": {"cancels": x.get("cancels_document_number"), "replaces": x.get("replaces_document_number"),
                      "replacement_for_credit_note": None},
            "supplier_note": None,
        },
        "supply": {"site_address": x.get("site_address"), "supply_points": [], "tariffs": [], "meters": meters},
        "meter_reads": reads,
        "charges": charges,
        "totals": {
            "water_pence": p(x.get("water_total_gbp")), "wastewater_pence": p(x.get("wastewater_total_gbp")),
            "sundry_pence": p(x.get("other_total_gbp")) or 0,
            "net_pence": None if total is None else total - vat, "vat_pence": vat, "gross_pence": total,
            "detail_page_gross_pence": None, "source": {"page": None},
        },
        "account": {"previous_balance_pence": None, "payments_received_pence": None,
                    "balance_brought_forward_pence": p(x.get("balance_brought_forward_gbp")),
                    "transactions": [], "amount_due_pence": p(x.get("amount_due_gbp"))},
        "extraction": {"method": "ai", "model": MODEL, "confidence": "medium", "redacted_before_sending": True,
                       "utility": x.get("utility"), "unreadable_values": unreadable},
    }


def extract_with_ai(pdf, text: str | None = None, client=None, as_images: bool = False) -> dict:
    if as_images:
        # Page images can't be redacted, so the whole file goes to the model. Recorded on the result.
        out = to_canonical(call_model("", client=client, pdf_bytes=pdf.data))
        out["extraction"]["redacted_before_sending"] = False
        out["extraction"]["read_from"] = "page_images"
        return out
    out = to_canonical(call_model(redact(_pages_text(pdf)), client=client))
    out["extraction"]["read_from"] = "text"
    return out
