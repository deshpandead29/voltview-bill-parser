"""Turn a parsed batch into a three-tab spreadsheet a non-technical team can use.

Summary: what needs you, what we found, and the numbers. Bills: one row per document, oldest first.
Checks: what we checked on each one. A customer's own column layout (config/columns_*.json) replaces
the built-in Bills tab, so matching their sheet is a config change, not a code change.
"""
import json
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
HEAD_FONT = Font(name=FONT, bold=True, color="FFFFFF", size=10)
BODY = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
GREY = Font(name=FONT, size=10, color="808080")
TITLE = Font(name=FONT, size=14, bold=True)
EXCLUDED_FILL = PatternFill("solid", fgColor="EDEDED")
FLAG_FILL = PatternFill("solid", fgColor="FFF2CC")
THIN = Border(top=Side(style="thin", color="999999"))
GBP = '£#,##0.00;-£#,##0.00;"-"'
M3 = '#,##0.00;-#,##0.00;"-"'
DATE = "dd/mm/yyyy"

STATUS_PLAIN = {
    "current": "Valid bill",
    "replacement": "Replacement bill (replaces {replaces})",
    "cancelled": "Cancelled by credit note {cancelled_by}, replaced by {replaced_by}",
    "credit_note": "Credit note (cancels {cancels})",
    "duplicate": "Duplicate file, ignored",
    "rejected": "Could not be read",
    "needs_review": "Needs review",
}
PAYMENT_PLAIN = {
    "paid": "Paid", "settled": "Settled (later bill shows nothing owing)", "cancelled": "Cancelled",
    "credit": "Credit note", "due": "Not yet due", "overdue_no_payment_shown": "Past due, no payment shown yet",
}
ACTION_PLAIN = {"pay": "Pay", "hold": "Hold: answer the question", "do_not_pay": "Nothing to pay",
                "none": "No action (Direct Debit)", "query": "Query with supplier"}
ACTION_ORDER = {"Query with supplier": 0, "Pay": 1, "Hold: answer the question": 2, "Needs review": 3,
                "No action (Direct Debit)": 4, "Nothing to pay": 5}
DECISIONS = ["Pay now by transfer", "On Direct Debit: don't pay", "Query with supplier", "Hold", "Agree: nothing to do"]
LAST_ROW = 2000          # formulas run to here so rows added later are still counted
INPUT_FILL = PatternFill("solid", fgColor="FFFF00")


def _checks_summary(doc):
    checks = doc["validation"].get("checks") or []
    if not checks:
        return "Not checked: couldn't be read"
    failed = [c["check"] for c in checks if c["result"] == "failed"]
    if not failed:
        return f"{len(checks)} of {len(checks)} checks passed"
    return f"{len(checks) - len(failed)} of {len(checks)} checks passed. Failed: " + "; ".join(failed)


MONEY_FIELDS = {"water_gbp", "wastewater_gbp", "sundry_gbp", "net_gbp", "vat_gbp", "total_gbp", "amount_due_gbp"}
QTY_FIELDS = {"water_m3"}
NO_TOTAL_MONEY = {"paid_gbp", "balance_bf_gbp"}     # money columns shown per row but not added up
DATE_FIELDS = {"issue_date", "due_date", "period_start", "period_end", "paid_on"}


def _gbp(p):
    return None if p is None else p / 100


def _date(s):
    return date.fromisoformat(s) if s else None


def bill_row(doc: dict) -> dict:
    d, t, a = doc["document"], doc.get("totals", {}), doc.get("account", {})
    links = {k: v or "?" for k, v in (d.get("links") or {}).items()}
    status = d.get("status", "needs_review")
    counted = d.get("document_type") == "invoice" and status in ("current", "replacement")
    reads = doc.get("meter_reads") or []
    period = d.get("period") or {}
    flags = [f for f in doc["validation"]["flags"] if f["severity"] in ("warning", "error")]
    spids = {s["service"]: s["spid"] for s in doc.get("supply", {}).get("supply_points", [])}
    water_m3 = sum(float(r["consumption_m3"]) for r in reads)
    if d.get("document_type") == "credit_note":
        water_m3 = -water_m3
    return {
        "bill_month": date.fromisoformat(period["start"]).strftime("%b %Y") if period.get("start") else "",
        "site": (doc.get("supply", {}).get("site_address") or "").split(",")[0].title(),
        "paid_on": _date((doc.get("payment") or {}).get("paid_on")),
        "paid_gbp": _gbp((doc.get("payment") or {}).get("paid_pence")),
        "paid_seen_on": (doc.get("payment") or {}).get("seen_on") or "",
        "days_overdue": (doc.get("payment") or {}).get("days_overdue") or 0,
        "status_plain": STATUS_PLAIN.get(status, status).format(
            replaces=links.get("replaces", "?"), cancelled_by=links.get("cancelled_by", "?"),
            replaced_by=links.get("replaced_by", "?"), cancels=links.get("cancels", "?")),
        "include_in_totals": "Yes" if counted else "No",
        "document_type_plain": {"invoice": "Bill", "credit_note": "Credit note"}.get(d.get("document_type"), "Unknown"),
        "document_number": d.get("document_number"),
        "issue_date": _date(d.get("issue_date")),
        "due_date": _date(d.get("due_date")),
        "period_start": _date(period.get("start")),
        "period_end": _date(period.get("end")),
        "days": period.get("days"),
        "water_m3": water_m3 if reads else None,
        "water_gbp": _gbp(t.get("water_pence")),
        "wastewater_gbp": _gbp(t.get("wastewater_pence")),
        "sundry_gbp": _gbp(t.get("sundry_pence")),
        "net_gbp": _gbp(t.get("net_pence")),
        "vat_gbp": _gbp(t.get("vat_pence")),
        "total_gbp": _gbp(t.get("gross_pence")),
        "amount_due_gbp": _gbp(a.get("amount_due_pence")),
        "balance_bf_gbp": _gbp(a.get("balance_brought_forward_pence")),
        "closing_read_type": (reads[-1]["to"]["type"].capitalize() if reads else ""),
        "checks_plain": "OK" if not flags else f"{len(flags)} to check, see the Checks tab",
        "supplier": d.get("supplier"),
        "account_number": d.get("account_number"),
        "site_address": doc.get("supply", {}).get("site_address"),
        "meter_serial": reads[0]["meter_serial"] if reads else None,
        "water_spid": spids.get("water"),
        "wastewater_spid": spids.get("wastewater"),
        "source_file": doc["source"]["filename"],
        "payment_status_plain": PAYMENT_PLAIN.get((doc.get("payment") or {}).get("status"), ""),
        "suggested_action": ACTION_PLAIN.get((doc.get("payment") or {}).get("recommendation"), "Needs review"),
        "payment_reason": " ".join(x for x in ((doc.get("payment") or {}).get("reason"),
                                               (doc.get("payment") or {}).get("evidence")) if x),
        "payment_question": (doc.get("payment") or {}).get("question") or "",
        "checks_summary": _checks_summary(doc),
        "_counted": counted,
        "_flagged": bool(flags),
    }


def _header(ws, headers, row=1, widths=None):
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=i, value=h)
        c.font, c.fill = HEAD_FONT, HEAD_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, max(11, min(40, len(h) + 4)))
    ws.row_dimensions[row].height = 30
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def _body(ws, fmt_by_col=None):
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if c.font != HEAD_FONT:
                c.font = BODY
            if fmt_by_col and c.column in fmt_by_col:
                c.number_format = fmt_by_col[c.column]


DEALT_WITH = ("Don't pay", "No action (Direct Debit)")
EVIDENCE_TAB = "A6A6A6"


def _link(cell, bill_links, filename, label="Open"):
    """Link a cell to the bill's PDF, kept next to the spreadsheet in bill_links (e.g. 'Bills/')."""
    if bill_links is None or not filename:
        return
    cell.value = label
    cell.hyperlink = f"{bill_links}{filename}"
    cell.font = Font(name=FONT, size=10, color="0563C1", underline="single")


def _fit_height(ws, row, texts_and_widths, min_h=15):
    """Excel doesn't resize wrapped rows written by a script, so size them from the text length."""
    import math
    lines = max((math.ceil(len(str(t or "")) / max(w * 1.15, 1)) for t, w in texts_and_widths), default=1)
    ws.row_dimensions[row].height = max(min_h, 13 * lines + 4)


def _why(r):
    why = r["payment_reason"]
    if r["payment_question"]:
        why += " Question: " + r["payment_question"]
    return why


def _bills_tab(wb, rows, cfg, bill_links, evidence=False):
    """Totals sit above the table (row 1) and add up to LAST_ROW, so sorting, filtering or typing new bills
    underneath can't knock a bill out of the total or pull the total into a sort."""
    bills = wb.create_sheet(cfg.get("sheet_name", "Bills"))
    if evidence:
        bills.sheet_properties.tabColor = EVIDENCE_TAB
    cols = cfg["columns"]
    head, first = 3, 4
    _header(bills, [c["header"] for c in cols], row=head, widths={c["header"]: c["width"] for c in cols if "width" in c})
    for r_i, row in enumerate(rows, start=first):
        for c_i, col in enumerate(cols, start=1):
            f = col.get("field")
            if f == "open_bill":
                cell = bills.cell(row=r_i, column=c_i)
                cell.font = BODY
                _link(cell, bill_links, row["source_file"])
                if not row["_counted"]:
                    cell.fill = EXCLUDED_FILL
                continue
            val = col["value"] if "value" in col else row.get(f)
            cell = bills.cell(row=r_i, column=c_i, value=val)
            cell.number_format = (GBP if f in MONEY_FIELDS | NO_TOTAL_MONEY else '#,##0;-#,##0;"-"' if f in QTY_FIELDS
                                  else DATE if f in DATE_FIELDS else "General")
            cell.font = BODY
            if not row["_counted"]:
                cell.fill = EXCLUDED_FILL
            elif row["_flagged"] and f == "checks_plain":
                cell.fill = FLAG_FILL
    last = first + len(rows) - 1
    include_col = next((i for i, c in enumerate(cols, 1) if c.get("field") == "include_in_totals"), None)
    bills.cell(row=1, column=1, value="Total of counted bills").font = BOLD
    for c_i, col in enumerate(cols, start=1):
        f = col.get("field")
        if f in MONEY_FIELDS | QTY_FIELDS:
            Lc = get_column_letter(c_i)
            if include_col:
                IL = get_column_letter(include_col)
                formula = f'=SUMIFS({Lc}{first}:{Lc}{LAST_ROW},{IL}{first}:{IL}{LAST_ROW},"Yes")'
            else:
                formula = f"=SUM({Lc}{first}:{Lc}{LAST_ROW})"
            cell = bills.cell(row=1, column=c_i, value=formula)
            cell.font = BOLD
            cell.number_format = GBP if f in MONEY_FIELDS else '#,##0;-#,##0;"-"'
    note = ("Grey rows (cancelled bills and credit notes) are listed but not counted, so nothing is counted twice. "
            "New bills typed below the table are counted if 'Counted in totals' says Yes."
            if include_col else "Note: no 'include in totals' column in this layout, so the total adds every row.")
    bills.cell(row=2, column=1, value=note).font = GREY
    bills.auto_filter.ref = f"A{head}:{get_column_letter(len(cols))}{last}"
    bills.freeze_panes = bills.cell(row=first, column=1)
    return bills


def _strings_from(obj, out):
    if isinstance(obj, str):
        if obj.startswith("="):
            out.add(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _strings_from(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _strings_from(v, out)
    return out


def _neutralise_formulas(wb, batch):
    """Text from a file (its name, or anything printed in it) that starts with '=' would be stored as a live
    formula, e.g. =HYPERLINK(...) in a filename. Store those cells as plain text. Our own formulas never
    come from the documents, so they're left alone."""
    from_docs = _strings_from(batch, set())
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f" and c.value in from_docs:
                    c.data_type = "s"        # keep the text exactly as it was, just not as a formula




# ---------------------------------------------------------------- the three tabs

NEEDS_YOU = ("To decide", "To pay", "Query with supplier", "Needs review", "Couldn't read")


def _status(doc):
    """One short word or phrase per document, so the Summary can count them with a formula."""
    d, pay = doc["document"], doc.get("payment") or {}
    if d.get("document_type") == "credit_note":
        return "Credit note"
    st = d.get("status")
    simple = {"cancelled": "Cancelled", "duplicate": "Duplicate", "rejected": "Couldn't read", "needs_review": "Needs review"}
    if st in simple:
        return simple[st]
    if pay.get("recommendation") == "query":       # paid or not, an overcharge is what needs you
        return "Query with supplier"
    if pay.get("status") in ("paid", "settled"):
        return "Paid"
    return {"pay": "To pay", "query": "Query with supplier", "hold": "To decide"}.get(pay.get("recommendation"),
                                                                                     "Not yet due" if pay.get("status") == "due" else "To decide")


def _note(doc, status):
    d, pay = doc["document"], doc.get("payment") or {}
    links = d.get("links") or {}
    if status == "Paid":
        return ("A later bill shows nothing owing" if pay.get("status") == "settled"
                else f"Payment shown on {pay['seen_on'][0].lower()}{pay['seen_on'][1:]}" if pay.get("seen_on") else "")
    if status == "Cancelled":
        parts = [f"cancelled by credit note {links['cancelled_by']}" if links.get("cancelled_by") else "",
                 f"replaced by bill {links['replaced_by']}" if links.get("replaced_by") else ""]
        return " and ".join(p for p in parts if p).capitalize() or pay.get("reason") or ""
    if status == "Credit note":
        return f"Cancels bill {links['cancels']}" if links.get("cancels") else ""
    if status in NEEDS_YOU:
        late = f"{pay['days_overdue']} days past due. " if pay.get("days_overdue") else ""
        return late + (pay.get("question") or pay.get("reason") or "")
    if d.get("status") == "replacement" and links.get("replaces"):
        return f"Replaces bill {links['replaces']}"
    return pay.get("reason") or ""


def _findings(batch):
    """What we'd act on, and anything on the bills that didn't add up. Money problems first."""
    items = []

    def money(f):
        m, ok = f.get("money_pence"), f.get("charged_correctly")
        if ok is True:
            return "None: charged correctly"
        if m:
            return f"£{abs(m) / 100:,.2f} {'over' if m > 0 else 'under'}charged on this bill"
        return "Check"

    for ins in batch.get("insights", []):
        hi, lo = ins.get("impact_gbp_per_year"), ins.get("impact_low_gbp_per_year")
        stake = (f"£{lo:,} to £{hi:,} a year" if lo and hi else f"£{hi:,} a year" if hi
                 else "None: no money lost" if hi == 0 else "Depends on quotes")
        items.append((0, f"{ins['title']}. {ins['message']}", ins["action"], stake, "Every bill"))
    for doc in batch["documents"]:
        shown = False          # one bill's problem often trips several checks: show its money once
        for f in doc["validation"]["flags"]:
            if f["severity"] == "info":
                continue
            rank = 0 if f.get("charged_correctly") is False else 1 if f["severity"] == "error" else 2
            stake = money(f)
            if stake.startswith("£"):
                if shown:
                    stake = "Same problem as above"
                shown = True
            items.append((rank, f["message"], f["action"], stake,
                          doc["document"].get("document_number") or doc["source"]["filename"]))
    for f in batch.get("account_flags", []):
        if f["severity"] != "info":
            items.append((1, f["message"], f["action"], "Check", "Account"))
    return [x[1:] for x in sorted(items, key=lambda x: x[0])]


def _section(ws, row, text):
    c = ws.cell(row=row, column=1, value=text)
    c.font = Font(name=FONT, size=12, bold=True)
    ws.row_dimensions[row].height = 22
    return row + 1


def _summary(ws, batch, rows, statuses, bills_cols):
    """bills_cols: column letters on the Bills tab, or None for a customer layout (then the numbers are fixed values)."""
    s = batch["summary"]
    ws.title = "Summary"
    ws["A1"] = "Your water bills"
    ws["A1"].font = TITLE
    sites = sorted({(r["account_number"], r["site"]) for r in rows if r["account_number"]})
    where = "; ".join(f"{site}, account {acct}" for acct, site in sites)
    ws["A2"] = (f"{where}. Prepared {date.fromisoformat(s['as_of']):%d %B %Y} from the {s['documents_received']} documents "
                "you sent. Nothing is paid until you say so.")
    ws["A2"].font = BODY
    widths = {"A": 40, "B": 14, "C": 14, "D": 46, "E": 46}
    for k, w in widths.items():
        ws.column_dimensions[k].width = w

    # 1. What needs you
    r = _section(ws, 4, "What needs you")
    needs = [(row, st) for row, st in zip(rows, statuses) if st in NEEDS_YOU]
    if needs:
        for j, h in enumerate(["Bill", "Amount (£)", "Due", "What to do", "Why"], start=1):
            ws.cell(row=r, column=j, value=h).font = BOLD
        r += 1
        for row, st in needs:
            todo = {"To decide": "Tell us: Direct Debit or bank transfer?" if row["payment_question"] else "Decide whether to pay",
                    "To pay": "Pay it", "Query with supplier": "Query it with the supplier",
                    "Needs review": "We're checking this one by hand", "Couldn't read": "Send a clearer copy"}[st]
            vals = [row["document_number"] or row["source_file"], row["amount_due_gbp"], row["due_date"], todo, _why(row)]
            for j, v in enumerate(vals, start=1):
                c = ws.cell(row=r, column=j, value=v)
                c.font = BOLD if j in (2, 4) else BODY
                c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.cell(row=r, column=2).number_format = GBP
            ws.cell(row=r, column=3).number_format = DATE
            _fit_height(ws, r, [(vals[4], 46), (vals[3], 46)])
            r += 1
    else:
        ws.cell(row=r, column=1, value="Nothing. Every bill is paid, cancelled or credited.").font = BODY
        r += 1

    # 2. What we found
    r = _section(ws, r + 1, "What we found")
    found = _findings(batch)
    if found:
        for j, h in enumerate(["Bill", "Money at stake", "", "What we found", "What to do"], start=1):
            ws.cell(row=r, column=j, value=h).font = BOLD
        r += 1
        for text, todo, stake, bill in found:
            for j, v in ((1, bill), (2, stake), (4, text), (5, todo)):
                c = ws.cell(row=r, column=j, value=v)
                c.font, c.alignment = BODY, Alignment(wrap_text=True, vertical="top")
            ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=3)
            _fit_height(ws, r, [(text, 46), (todo, 46)])
            r += 1
    else:
        ws.cell(row=r, column=1, value="Nothing: every bill added up.").font = BODY
        r += 1

    # 3. The numbers
    r = _section(ws, r + 1, "The numbers")
    ws.cell(row=r, column=2, value="Bills").font = BOLD
    ws.cell(row=r, column=3, value="Amount (£)").font = BOLD
    r += 1
    counted = [(row, st) for row, st in zip(rows, statuses) if row["_counted"]]
    if bills_cols:
        B = lambda k: f"Bills!${bills_cols[k]}${BILLS_FIRST}:${bills_cols[k]}${LAST_ROW}"
        lines = [
            ("All bills", f'=COUNTIFS({B("counted")},"Yes")', f'=SUMIFS({B("amount")},{B("counted")},"Yes")'),
            ("Paid: we found the payment", f'=COUNTIFS({B("counted")},"Yes",{B("paid_on")},"<>")',
             f'=SUMIFS({B("paid")},{B("counted")},"Yes",{B("paid_on")},"<>")'),
            ("Not paid yet, or not shown yet", f'=COUNTIFS({B("counted")},"Yes",{B("paid_on")},"")',
             f'=SUMIFS({B("amount")},{B("counted")},"Yes",{B("paid_on")},"")'),
            ("Ticked off on your bank statement", f'=COUNTIFS({B("found")},"Yes")', None),
            ("Cancelled bills and credit notes (not counted)", f'=COUNTIFS({B("counted")},"No")', None),
        ]
    else:
        paid = [row for row, _ in counted if row["paid_on"]]
        lines = [
            ("All bills", len(counted), sum(row["amount_due_gbp"] or 0 for row, _ in counted)),
            ("Paid: we found the payment", len(paid), sum(row["paid_gbp"] or 0 for row in paid)),
            ("Not paid yet, or not shown yet", len(counted) - len(paid),
             sum(row["amount_due_gbp"] or 0 for row, _ in counted if not row["paid_on"])),
            ("Cancelled bills and credit notes (not counted)", sum(1 for row in rows if not row["_counted"]), None),
        ]
    for label, n, amt in lines:
        ws.cell(row=r, column=1, value=label).font = BODY
        ws.cell(row=r, column=2, value=n).font = BOLD
        if amt is not None:
            c = ws.cell(row=r, column=3, value=amt)
            c.font, c.number_format = BOLD, GBP
        r += 1
    note = ws.cell(row=r + 1, column=1,
                   value="Every bill is on the Bills tab, oldest first, with a link to the PDF. What we checked on each "
                         "is on the Checks tab. These numbers stay right if you sort the Bills tab or add bills below it.")
    note.font = GREY
    ws.sheet_view.showGridLines = False


BILLS_HEAD, BILLS_FIRST = 3, 4


def _simple_bills(wb, rows, statuses, notes, bill_links):
    ws = wb.create_sheet("Bills")
    heads = ["Month", "Bill number", "Period", "Amount (£)", "Due", "Status", "Note", "Paid on", "Paid (£)",
             "Found on bank statement", "Open the bill", "Counted"]
    widths = {"Month": 10, "Bill number": 13, "Period": 23, "Amount (£)": 12, "Due": 11, "Status": 13, "Note": 48,
              "Paid on": 11, "Paid (£)": 12, "Found on bank statement": 14, "Open the bill": 10, "Counted": 9}
    _header(ws, heads, row=BILLS_HEAD, widths=widths)
    col = {h: i for i, h in enumerate(heads, start=1)}
    L = {h: get_column_letter(i) for h, i in col.items()}
    for i, (r, st, note) in enumerate(zip(rows, statuses, notes), start=BILLS_FIRST):
        period = f"{r['period_start']:%d/%m/%Y} to {r['period_end']:%d/%m/%Y}" if r["period_start"] else ""
        amount = r["amount_due_gbp"] if r["document_type_plain"] == "Bill" else r["total_gbp"]
        vals = {"Month": r["bill_month"], "Bill number": r["document_number"] or r["source_file"], "Period": period,
                "Amount (£)": amount, "Due": r["due_date"] if r["document_type_plain"] == "Bill" else None,
                "Status": st, "Note": note, "Paid on": r["paid_on"], "Paid (£)": r["paid_gbp"],
                "Counted": "Yes" if r["_counted"] else "No"}
        for h, j in col.items():
            c = ws.cell(row=i, column=j, value=vals.get(h))
            c.font = BOLD if st in NEEDS_YOU and h in ("Status", "Amount (£)") else BODY
            c.alignment = Alignment(wrap_text=h == "Note", vertical="top")
            c.number_format = GBP if h in ("Amount (£)", "Paid (£)") else DATE if h in ("Due", "Paid on") else "General"
            if not r["_counted"]:
                c.fill = EXCLUDED_FILL
            elif st in NEEDS_YOU and h in ("Status", "Note"):
                c.fill = FLAG_FILL
            if h == "Found on bank statement" and r["paid_on"]:
                c.fill = INPUT_FILL
        _link(ws.cell(row=i, column=col["Open the bill"]), bill_links, r["source_file"])
        _fit_height(ws, i, [(note, 48)])
    last = BILLS_FIRST + len(rows) - 1
    ws["A1"] = ("Every document you sent, oldest first. Grey rows are cancelled bills and credit notes: listed, "
                "but not counted, so nothing is counted twice.")
    ws["A1"].font = GREY
    ws["A2"] = ("Finance: tick each yellow box Yes once you've found that payment on your bank statement. "
                "Click Open to see the bill.")
    ws["A2"].font = GREY
    from openpyxl.worksheet.datavalidation import DataValidation
    tick = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(tick)
    f = L["Found on bank statement"]
    tick.add(f"{f}{BILLS_FIRST}:{f}{LAST_ROW}")
    ws.cell(row=BILLS_HEAD, column=col["Counted"]).fill = PatternFill("solid", fgColor="808080")
    ws.auto_filter.ref = f"A{BILLS_HEAD}:{get_column_letter(len(heads))}{last}"
    ws.freeze_panes = ws.cell(row=BILLS_FIRST, column=3)
    return {"amount": L["Amount (£)"], "status": L["Status"], "paid": L["Paid (£)"], "paid_on": L["Paid on"],
            "found": L["Found on bank statement"], "counted": L["Counted"]}


def _checks_tab(wb, batch, rows, bill_links):
    ws = wb.create_sheet("Checks")
    ws["A1"] = ("Up to 17 checks on every bill: each line's maths, the totals on every page, meter readings, days and "
                "balances, and duplicates, credit notes and gaps across bills. We never change a number.")
    ws["A1"].font = GREY
    heads = ["Month", "Bill number", "Result", "What didn't add up", "What to do", "Open the bill"]
    _header(ws, heads, row=3, widths={"Month": 10, "Bill number": 13, "Result": 26, "What didn't add up": 60,
                                      "What to do": 44, "Open the bill": 10})
    for i, (doc, r) in enumerate(zip(batch["documents"], rows), start=4):
        flags = [f for f in doc["validation"]["flags"] if f["severity"] in ("warning", "error")]
        checks = doc["validation"].get("checks") or []
        failed = sum(1 for c in checks if c["result"] == "failed")
        result = (f"{len(checks) - failed} of {len(checks)} checks passed" if checks else "Not checked: couldn't be read")
        found = " ".join(f["message"] for f in flags)
        todo = " ".join(dict.fromkeys(f["action"] for f in flags if f.get("action")))
        vals = [r["bill_month"], r["document_number"] or r["source_file"], result, found, todo]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(row=i, column=j, value=v)
            c.font = BODY
            c.alignment = Alignment(wrap_text=j >= 4, vertical="top")
            if flags or failed:
                c.fill = FLAG_FILL
        _link(ws.cell(row=i, column=6), bill_links, r["source_file"])
        _fit_height(ws, i, [(found, 60), (todo, 44)])
    ws.auto_filter.ref = f"A3:F{max(3 + len(rows), 4)}"
    ws.freeze_panes = "C4"


def write_workbook(batch: dict, path, columns_config: str | None = None, bill_links: str | None = None):
    """Three tabs: Summary, Bills, Checks.

    bill_links: folder (relative to the spreadsheet) holding the bill PDFs, e.g. 'Bills/'. Adds 'Open' links.
    columns_config: a customer's own column layout for the Bills tab. config/columns_default.json, or nothing,
    gives the built-in Bills tab."""
    docs = batch["documents"]
    rows = [bill_row(d) for d in docs]
    statuses = [_status(d) for d in docs]
    notes = [_note(d, st) for d, st in zip(docs, statuses)]
    custom = columns_config and Path(columns_config).name != "columns_default.json"
    wb = Workbook()
    summary = wb.active
    if custom:
        cfg = json.loads(Path(columns_config).read_text())
        cfg = {**cfg, "sheet_name": "Bills"}
        _bills_tab(wb, rows, cfg, bill_links)
        cols = None
    else:
        cols = _simple_bills(wb, rows, statuses, notes, bill_links)
    _summary(summary, batch, rows, statuses, cols)
    _checks_tab(wb, batch, rows, bill_links)

    for sheet in wb.worksheets:
        sheet.page_setup.orientation = "landscape"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    _neutralise_formulas(wb, batch)
    wb.save(path)
    return path
