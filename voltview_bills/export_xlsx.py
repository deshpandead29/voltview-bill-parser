"""Turn a parsed batch into a spreadsheet a non-technical team can use.

The Bills tab is driven by a column mapping (config/columns_*.json), so a
customer's own layout is a config change, not a code change.
"""
import json
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.comments import Comment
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
        return f"All {len(checks)} checks passed"
    return f"{len(checks) - len(failed)} of {len(checks)} passed. Failed: " + "; ".join(failed)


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
        "checks_plain": "OK" if not flags else f"{len(flags)} to check, see Worth a look",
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


def _to_approve(ws, batch, rows, bill_links):
    from openpyxl.worksheet.datavalidation import DataValidation
    s = batch["summary"]
    ws["A1"] = "Your water bills: what needs you"
    ws["A1"].font = TITLE
    sites = sorted({(r["account_number"], r["site"]) for r in rows if r["account_number"]})
    where = "; ".join(f"{site}, account {acct}" for acct, site in sites)
    ws["A2"] = (f"{where}. Prepared {date.fromisoformat(s['as_of']):%d %B %Y} from the {s['documents_received']} documents "
                "you sent. These are suggestions: nothing is paid until you approve it.")
    ws["A2"].font = BODY

    table = [r for r in rows if r["document_number"] or r["suggested_action"] == "Needs review"]
    order = lambda r: (ACTION_ORDER.get(r["suggested_action"], 9), -(r["period_start"].toordinal() if r["period_start"] else 0))
    dealt_actions = ("Nothing to pay", "No action (Direct Debit)")
    decide = sorted((r for r in table if r["suggested_action"] not in dealt_actions), key=order)
    dealt = sorted((r for r in table if r["suggested_action"] in dealt_actions), key=order)

    heads = ["What to do", "Amount (£)", "Due", "Why, and where we saw it", "Your decision", "Your notes", "Bill", "Site",
             "Period", "Open the bill", "Our checks", "Paid on", "Paid (£)", "Payment seen on", "Ticked against bank",
             "Needs you"]
    col = {h: i for i, h in enumerate(heads, start=1)}
    L = lambda h: get_column_letter(col[h])
    head_row, first = 16, 17
    rng = lambda h: f"{L(h)}{first}:{L(h)}{LAST_ROW}"

    ws["A4"], ws["B4"], ws["C4"] = "Summary", "Bills", "Amount (£)"
    for c in ("A4", "B4", "C4"):
        ws[c].font = BOLD
    summary = [
        ("Needs your decision", f'=COUNTIF({rng("Needs you")},"Yes")', f'=SUMIF({rng("Needs you")},"Yes",{rng("Amount (£)")})', True),
        ("Already paid (we found the payment)", f'=COUNT({rng("Paid on")})', f'=SUM({rng("Paid (£)")})', False),
        ("Cancelled, credited or settled", f'=COUNTIF({rng("Needs you")},"No")-COUNT({rng("Paid on")})', None, False),
        ("You've marked 'Pay now by transfer'", f'=COUNTIF({rng("Your decision")},"Pay now by transfer")',
         f'=SUMIF({rng("Your decision")},"Pay now by transfer",{rng("Amount (£)")})', False),
    ]
    for i, (label, n, amt, bold) in enumerate(summary, start=5):
        ws.cell(row=i, column=1, value=label).font = BOLD if bold else BODY
        ws.cell(row=i, column=2, value=n).font = BOLD if bold else BODY
        if amt is not None:
            c = ws.cell(row=i, column=3, value=amt)
            c.font, c.number_format = (BOLD if bold else BODY), GBP

    ws["A10"] = "Check our work"
    ws["A10"].font = BOLD
    checks = [
        "1. Click 'Open' on any row to see the bill. The amount is on its page 1. For a paid bill, 'Payment seen on' names "
        "the later bill and page where the payment is listed.",
        "2. Tick off the 'Paid on' and 'Paid (£)' columns against your bank statement, and mark 'Ticked against bank'. "
        "That checks us against your own records, not ours.",
        "3. 'Worth a look' lists anything on your bills that didn't add up, and what we'd act on.",
    ]
    for i, t in enumerate(checks, start=11):
        ws.cell(row=i, column=1, value=t).font = BODY
    ws["A14"] = ("The 'Your decision' column (yellow) has a dropdown. Sorting or filtering this table, or adding rows below it, "
                 "keeps the summary right.")
    ws["A14"].font = GREY

    widths = {"What to do": 30, "Amount (£)": 12, "Due": 11, "Why, and where we saw it": 58, "Your decision": 24,
              "Your notes": 26, "Bill": 13, "Site": 16, "Period": 23, "Open the bill": 12, "Our checks": 16,
              "Paid on": 11, "Paid (£)": 11, "Payment seen on": 22, "Ticked against bank": 12, "Needs you": 9}
    _header(ws, heads, row=head_row, widths=widths)

    def put(i, r, needs_you):
        period = f"{r['period_start']:%d/%m/%Y} to {r['period_end']:%d/%m/%Y}" if r["period_start"] else ""
        amount = r["amount_due_gbp"] if r["document_type_plain"] == "Bill" else r["total_gbp"]
        cs = r["checks_summary"]
        checks_short = (cs.replace(" checks passed", " passed") if cs.startswith("All ")
                        else "Not checked" if cs.startswith("Not checked") else "See 'Worth a look'")
        action = r["suggested_action"]
        if r["days_overdue"] and action.startswith("Hold"):
            action += f" ({r['days_overdue']} days past due)"
        if r["document_type_plain"] == "Credit note" and action == "Nothing to pay":
            action = "Nothing to pay (credit note)"
        vals = {"What to do": action, "Amount (£)": amount, "Due": r["due_date"], "Why, and where we saw it": _why(r),
                "Bill": r["document_number"] or r["source_file"], "Site": r["site"], "Period": period,
                "Our checks": checks_short, "Paid on": r["paid_on"], "Paid (£)": r["paid_gbp"],
                "Payment seen on": r["paid_seen_on"], "Needs you": "Yes" if needs_you else "No"}
        for h, j in col.items():
            c = ws.cell(row=i, column=j, value=vals.get(h))
            c.font = BOLD if (needs_you and h in ("What to do", "Amount (£)")) else BODY
            c.alignment = Alignment(wrap_text=h in ("Why, and where we saw it", "What to do"), vertical="top")
            if h in ("Amount (£)", "Paid (£)"):
                c.number_format = GBP
            if h in ("Due", "Paid on"):
                c.number_format = DATE
            if h == "Your decision":
                c.fill = INPUT_FILL
            if h == "Our checks" and not str(vals[h]).endswith("passed"):
                c.fill = FLAG_FILL
            if h == "What to do" and r["days_overdue"] and needs_you:
                c.font = Font(name=FONT, size=10, bold=True, color="C00000")
        _link(ws.cell(row=i, column=col["Open the bill"]), bill_links, r["source_file"])
        _fit_height(ws, i, [(vals["Why, and where we saw it"], 58)], min_h=28)

    i = first
    for r in decide:
        put(i, r, True)
        i += 1
    divider = i
    ws.cell(row=divider, column=1,
            value=f"Already dealt with: {len(dealt)} bills paid, cancelled or credited. "
                  "Click the + in the margin on the left to show them.").font = BOLD
    for j in range(1, len(heads) + 1):
        ws.cell(row=divider, column=j).fill = EXCLUDED_FILL
    i += 1
    for r in dealt:
        put(i, r, False)
        ws.row_dimensions[i].outlineLevel = 1
        ws.row_dimensions[i].hidden = True
        i += 1
    last = i - 1
    # Excel only shows the +/- control when the sheet declares its outline depth and the summary row is marked.
    ws.sheet_format.outlineLevelRow = 1
    ws.sheet_properties.outlinePr.summaryBelow = False
    ws.row_dimensions[divider].collapsed = True

    dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"', allow_blank=True)
    tick = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(dv)
    ws.add_data_validation(tick)
    dv.add(f"{L('Your decision')}{first}:{L('Your decision')}{LAST_ROW}")
    tick.add(f"{L('Ticked against bank')}{first}:{L('Ticked against bank')}{LAST_ROW}")
    for h in ("Needs you",):
        ws.cell(row=head_row, column=col[h]).fill = PatternFill("solid", fgColor="808080")
    ws.freeze_panes = ws.cell(row=first, column=2)
    ws.auto_filter.ref = f"A{head_row}:{get_column_letter(len(heads))}{last}"
    ws.column_dimensions["A"].width = 34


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


def write_workbook(batch: dict, path, columns_config: str | None = None, bill_links: str | None = None):
    """bill_links: folder (relative to the spreadsheet) holding the bill PDFs, e.g. 'Bills/'. Adds 'Open' links.

    Tab order is by audience. Hannah's tabs first (To approve, Worth a look, Your bills, Usage trend), then the
    evidence a checker uses, in grey."""
    root = Path(__file__).resolve().parent.parent / "config"
    cfg = json.loads(Path(columns_config or root / "columns_default.json").read_text())
    full_cfg = json.loads((root / "columns_full.json").read_text())
    docs = batch["documents"]
    rows = [bill_row(d) for d in docs]
    wb = Workbook()

    # ---------------- 1. To approve
    ta = wb.active
    ta.title = "To approve"
    _to_approve(ta, batch, rows, bill_links)

    # ---------------- 2. Worth a look
    chk = wb.create_sheet("Worth a look")
    chk["A1"] = "Worth a look"
    chk["A1"].font = TITLE
    chk["A2"] = "What we'd act on, and anything on your bills that didn't add up. Most important first."
    chk["A2"].font = BODY
    heads = ["#", "What we found", "What to do", "Money at stake", "Bill"]
    _header(chk, heads, row=4, widths={"#": 5, "What we found": 75, "What to do": 55, "Money at stake": 20, "Bill": 15})
    r_i = 5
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
        items.append((0, f"{ins['title']}. {ins['message']}", ins["action"], stake, "All bills"))
    for doc in docs:
        shown = False          # one bill's problem often trips several checks: show its money once, not three times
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
    items = [x[1:] for x in sorted(items, key=lambda x: x[0])]   # money problems first, then errors, then notes
    for k, (found, todo, money, bill) in enumerate(items, start=1):
        for j, v in enumerate([k, found, todo, money, bill], start=1):
            c = chk.cell(row=r_i, column=j, value=v)
            c.alignment = Alignment(wrap_text=True, vertical="top")
        _fit_height(chk, r_i, [(found, 75), (todo, 55)])
        r_i += 1
    if not items:
        chk.cell(row=5, column=2, value="Nothing: every bill added up and we found nothing to act on.")
    _body(chk, {})
    for rr in range(1, 4):
        chk.cell(row=rr, column=1).font = TITLE if rr == 1 else BODY
    chk.freeze_panes = "A5"

    # ---------------- 3. Your bills (her layout, from the column config)
    _bills_tab(wb, rows, cfg, bill_links)

    # ---------------- Usage trend
    trend = wb.create_sheet("Usage trend")
    leak = next((i for i in batch.get("insights", []) if i["code"] == "LIKELY_CONTINUOUS_USE"), None)
    heads = ["Reading period (this year)", "Litres per day, this year", "Litres per day, same period last year", "Difference"]
    _header(trend, heads, widths={heads[0]: 26, heads[1]: 16, heads[2]: 20, heads[3]: 12})
    series = leak["evidence"] if leak else []
    for i, s in enumerate(series, start=2):
        trend.cell(row=i, column=1, value=f"{date.fromisoformat(s['from']):%d %b} to {date.fromisoformat(s['to']):%d %b %Y}")
        trend.cell(row=i, column=2, value=s["litres_per_day_this_year"])
        trend.cell(row=i, column=3, value=s["litres_per_day_last_year"])
        trend.cell(row=i, column=4, value=f"=B{i}-C{i}")
    _body(trend, {2: "#,##0", 3: "#,##0", 4: "#,##0"})
    if series:
        n = len(series) + 1
        note = trend.cell(row=n + 2, column=1,
                          value="Daily use between two actual meter readings, compared with the matching period a year earlier. "
                                "A gap that stays the same size all year points to something running all the time.")
        note.font = GREY
        note.alignment = Alignment(wrap_text=True, vertical="top")
        trend.merge_cells(start_row=n + 2, start_column=1, end_row=n + 2, end_column=4)
        trend.row_dimensions[n + 2].height = 42
        ch = LineChart()
        ch.title = "Daily water use: this year vs last year"
        ch.y_axis.title = "Litres per day"
        ch.height, ch.width = 9, 20
        ch.add_data(Reference(trend, min_col=2, min_row=1, max_col=3, max_row=n), titles_from_data=True)
        ch.set_categories(Reference(trend, min_col=1, min_row=2, max_row=n))
        ch.roundedCorners = False
        ch.legend.position = "b"
        ch.legend.overlay = False
        ch.title.overlay = False
        ch.y_axis.title.overlay = False
        ch.x_axis.delete = False
        ch.y_axis.delete = False
        lows = [min(x["litres_per_day_this_year"], x["litres_per_day_last_year"]) for x in series]
        ch.y_axis.scaling.min = max(0, (min(lows) // 1000 - 1) * 1000)
        trend.add_chart(ch, "F2")
        bar = BarChart()
        bar.title = "Extra litres per day compared with last year"
        bar.y_axis.title = "Litres per day"
        bar.height, bar.width = 7, 20
        bar.add_data(Reference(trend, min_col=4, min_row=1, max_row=n), titles_from_data=True)
        bar.set_categories(Reference(trend, min_col=1, min_row=2, max_row=n))
        bar.legend = None
        bar.y_axis.scaling.min = 0
        bar.roundedCorners = False
        bar.title.overlay = False
        bar.y_axis.title.overlay = False
        bar.x_axis.delete = False
        bar.y_axis.delete = False
        trend.add_chart(bar, "F21")

    # ---------------- Evidence (grey tabs)
    ev = wb.create_sheet("Evidence >")
    ev.sheet_properties.tabColor = EVIDENCE_TAB
    s = batch["summary"]
    ev["A1"] = "The evidence behind the first four tabs"
    ev["A1"].font = TITLE
    lines = [
        ("What we did", f"Read all {s['documents_received']} documents ({s['bills_counted']} bills counted, {s['cancelled_bills']} cancelled "
                        f"and replaced, {s['credit_notes']} credit notes, {s['duplicates_ignored']} duplicates) and checked each "
                        "against its own arithmetic and against your other bills."),
        ("How we check", "Up to 17 checks per bill: each line's maths, the totals on every page, meter readings, volumes, days "
                         "and balances, plus duplicates, credit notes and gaps across bills. We never change a number. If something "
                         "doesn't add up we show both figures and say which one you were charged."),
        ("Paid or not", "Bills don't say 'paid'. A payment shows up on the account page of the next bill, so we match them up "
                        "and say where we saw each one. The newest bill can't show its payment yet."),
        ("Totals", "Only bills that count are added up. Cancelled bills and their credit notes are listed in grey and left out."),
        ("", ""),
        ("Bill details", "Every field we read, one row per document."),
        ("Monthly", "One row per month with cost per m3."),
        ("Charge lines", "Every charge on every bill, with our quantity x rate check."),
        ("Meter readings", "Every reading, marked actual or estimated."),
        ("All checks", "Every check on every bill and whether it passed."),
    ]
    for i, (k, v) in enumerate(lines, start=3):
        ev.cell(row=i, column=1, value=k).font = BOLD
        c = ev.cell(row=i, column=2, value=v)
        c.font, c.alignment = BODY, Alignment(wrap_text=True, vertical="top")
        _fit_height(ev, i, [(v, 110)])
    ev.column_dimensions["A"].width = 16
    ev.column_dimensions["B"].width = 110

    _bills_tab(wb, rows, full_cfg, bill_links, evidence=True)

    # ---------------- Monthly
    mon = wb.create_sheet("Monthly")
    mon.sheet_properties.tabColor = EVIDENCE_TAB
    heads = ["Month", "Bill number", "Water used (m3)", "Water (£)", "Wastewater (£)", "VAT (£)", "Total (£)",
             "Cost per m3 (£)", "Month-end reading", "Checks"]
    _header(mon, heads)
    counted = [r for r in rows if r["_counted"]]
    for i, r in enumerate(counted, start=2):
        vals = [r["bill_month"], r["document_number"], r["water_m3"], r["water_gbp"], r["wastewater_gbp"], r["vat_gbp"],
                r["total_gbp"], f"=IF(C{i}=0,0,G{i}/C{i})", r["closing_read_type"], r["checks_plain"]]
        for j, v in enumerate(vals, start=1):
            mon.cell(row=i, column=j, value=v)
    n = len(counted) + 1
    mon.cell(row=n + 2, column=1, value="Total")
    for j, L in ((3, "C"), (4, "D"), (5, "E"), (6, "F"), (7, "G")):
        mon.cell(row=n + 2, column=j, value=f"=SUM({L}2:{L}{n})")
    mon.cell(row=n + 2, column=8, value=f"=IF(C{n+2}=0,0,G{n+2}/C{n+2})")
    _body(mon, {3: M3, 4: GBP, 5: GBP, 6: GBP, 7: GBP, 8: "£#,##0.00"})
    for j in range(1, 11):
        mon.cell(row=n + 2, column=j).font = BOLD
        mon.cell(row=n + 2, column=j).border = THIN

    # ---------------- Charge lines
    cl = wb.create_sheet("Charge lines")
    cl.sheet_properties.tabColor = EVIDENCE_TAB
    heads = ["Bill month", "Document number", "Include in totals", "Service", "Charge type", "Description", "Quantity",
             "Unit", "Unit rate (£)", "Charge shown (£)", "Quantity x rate (£)", "Difference (£)", "VAT (£)", "Page"]
    _header(cl, heads, widths={"Description": 34})
    r_i = 2
    for doc, row in zip(docs, rows):
        for c in doc.get("charges", []):
            sign = -1 if doc["document"]["document_type"] == "credit_note" else 1
            vals = [row["bill_month"], row["document_number"], row["include_in_totals"], c["service"].capitalize(),
                    c["charge_type"].capitalize(), c["description"], sign * float(c["quantity"]), c["unit"],
                    float(c["unit_rate_gbp"]), c["net_pence"] / 100, f"=ROUND(G{r_i}*I{r_i},2)", f"=J{r_i}-K{r_i}",
                    c["vat_pence"] / 100, c["source"]["page"]]
            for j, v in enumerate(vals, start=1):
                cell = cl.cell(row=r_i, column=j, value=v)
                if not row["_counted"]:
                    cell.fill = EXCLUDED_FILL
            r_i += 1
    _body(cl, {7: "#,##0.00", 9: "£0.000000", 10: GBP, 11: GBP, 12: GBP, 13: GBP})
    cl.auto_filter.ref = f"A1:N{r_i - 1}"
    cl["L1"].comment = Comment("Anything other than '-' means the line's amount doesn't match its own quantity x rate.", "VoltView")

    # ---------------- Meter readings
    mr = wb.create_sheet("Meter readings")
    mr.sheet_properties.tabColor = EVIDENCE_TAB
    heads = ["Bill month", "Document number", "Include in totals", "Meter", "From date", "From reading", "From type",
             "To date", "To reading", "To type", "Used (m3)", "Days", "Litres per day"]
    _header(mr, heads)
    r_i = 2
    for doc, row in zip(docs, rows):
        for r in doc.get("meter_reads", []):
            vals = [row["bill_month"], row["document_number"], row["include_in_totals"], r["meter_serial"],
                    _date(r["from"]["date"]), r["from"]["value"], r["from"]["type"].capitalize(),
                    _date(r["to"]["date"]), r["to"]["value"], r["to"]["type"].capitalize(), float(r["consumption_m3"]),
                    f"=H{r_i}-E{r_i}", f"=IF(L{r_i}=0,0,K{r_i}*1000/L{r_i})"]
            for j, v in enumerate(vals, start=1):
                cell = mr.cell(row=r_i, column=j, value=v)
                if not row["_counted"]:
                    cell.fill = EXCLUDED_FILL
            r_i += 1
    _body(mr, {5: DATE, 8: DATE, 11: "#,##0", 12: "0", 13: "#,##0"})
    mr.auto_filter.ref = f"A1:M{r_i - 1}"

    # ---------------- Check details
    cd = wb.create_sheet("All checks")
    cd.sheet_properties.tabColor = EVIDENCE_TAB
    heads = ["Bill month", "Document number", "Check", "Result"]
    _header(cd, heads, widths={"Check": 60})
    r_i = 2
    for doc, row in zip(docs, rows):
        for c in doc["validation"].get("checks") or []:
            for j, v in enumerate([row["bill_month"], row["document_number"], c["check"], c["result"].capitalize()], 1):
                cell = cd.cell(row=r_i, column=j, value=v)
                if c["result"] == "failed":
                    cell.fill = FLAG_FILL
            r_i += 1
    _body(cd)
    cd.auto_filter.ref = f"A1:D{max(r_i - 1, 1)}"

    for sheet in wb.worksheets:
        sheet.page_setup.orientation = "landscape"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    _neutralise_formulas(wb, batch)
    wb.save(path)
    return path
