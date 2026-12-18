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
MONEY_FIELDS = {"water_gbp", "wastewater_gbp", "sundry_gbp", "net_gbp", "vat_gbp", "total_gbp", "amount_due_gbp"}
QTY_FIELDS = {"water_m3"}
DATE_FIELDS = {"issue_date", "due_date", "period_start", "period_end"}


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
        "closing_read_type": (reads[-1]["to"]["type"].capitalize() if reads else ""),
        "checks_plain": "OK" if not flags else f"{len(flags)} to check, see Things to check",
        "supplier": d.get("supplier"),
        "account_number": d.get("account_number"),
        "site_address": doc.get("supply", {}).get("site_address"),
        "meter_serial": reads[0]["meter_serial"] if reads else None,
        "water_spid": spids.get("water"),
        "wastewater_spid": spids.get("wastewater"),
        "source_file": doc["source"]["filename"],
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


def write_workbook(batch: dict, path, columns_config: str | None = None):
    cfg_path = columns_config or Path(__file__).resolve().parent.parent / "config" / "columns_default.json"
    cfg = json.loads(Path(cfg_path).read_text())
    docs = batch["documents"]
    rows = [bill_row(d) for d in docs]
    wb = Workbook()

    # ---------------- Start here
    ws = wb.active
    ws.title = "Start here"
    s = batch["summary"]
    ws["A1"] = "Cloudberry Hospitality: water bills"
    ws["A1"].font = TITLE
    lines = [
        ("What this is", "Every water bill and credit note you sent, read automatically and checked against its own arithmetic."),
        ("Documents read", f"{s['documents_received']} ({s['bills_counted']} bills counted, {s['cancelled_bills']} cancelled and replaced, "
                           f"{s['credit_notes']} credit notes, {s['duplicates_ignored']} duplicates ignored)"),
        ("Needing a person", f"{s['needs_review']} documents"),
        ("Totals rule", "Only rows marked 'Include in totals = Yes' are added up. Cancelled bills and their credit notes are listed "
                        "but left out, so nothing is counted twice."),
        ("Money shown", "What the supplier charged on page 1 of each bill, which is what you pay. Where a bill contradicts itself, "
                        "the 'Things to check' tab says so."),
        ("", ""),
        ("Tabs", ""),
        (cfg.get("sheet_name", "Bills"), "One row per document."),
        ("Monthly", "One row per month, from valid bills only, with cost per m3."),
        ("Things to check", "Findings and anything that didn't add up, each with what to do."),
        ("Usage trend", "Daily water use this year against last year, between real meter readings."),
        ("Charge lines", "Every charge on every bill, with our arithmetic check."),
        ("Meter readings", "Every reading, marked actual or estimated."),
    ]
    for i, (k, v) in enumerate(lines, start=3):
        ws.cell(row=i, column=1, value=k).font = BOLD
        ws.cell(row=i, column=2, value=v).font = BODY
        ws.cell(row=i, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 100
    ws.cell(row=len(lines) + 4, column=1, value="Parser version").font = GREY
    ws.cell(row=len(lines) + 4, column=2, value=f"voltview_bills {batch['parser_version']}, schema {batch['schema_version']}").font = GREY

    # ---------------- Bills (configurable)
    bills = wb.create_sheet(cfg.get("sheet_name", "Bills"))
    cols = cfg["columns"]
    _header(bills, [c["header"] for c in cols])
    for r_i, row in enumerate(rows, start=2):
        for c_i, col in enumerate(cols, start=1):
            val = col["value"] if "value" in col else row.get(col["field"])
            cell = bills.cell(row=r_i, column=c_i, value=val)
            f = col.get("field")
            cell.number_format = GBP if f in MONEY_FIELDS else M3 if f in QTY_FIELDS else DATE if f in DATE_FIELDS else "General"
            cell.font = BODY
            if not row["_counted"]:
                cell.fill = EXCLUDED_FILL
            elif row["_flagged"] and f == "checks_plain":
                cell.fill = FLAG_FILL
    last = len(rows) + 1
    include_col = next((i for i, c in enumerate(cols, 1) if c.get("field") == "include_in_totals"), None)
    tot_row = last + 2
    bills.cell(row=tot_row, column=1, value="Total of rows included").font = BOLD
    for c_i, col in enumerate(cols, start=1):
        f = col.get("field")
        if f in MONEY_FIELDS | QTY_FIELDS:
            L = get_column_letter(c_i)
            if include_col:
                IL = get_column_letter(include_col)
                formula = f'=SUMIFS({L}2:{L}{last},{IL}2:{IL}{last},"Yes")'
            else:
                formula = f"=SUM({L}2:{L}{last})"
            cell = bills.cell(row=tot_row, column=c_i, value=formula)
            cell.font, cell.border = BOLD, THIN
            cell.number_format = GBP if f in MONEY_FIELDS else M3
    if not include_col:
        bills.cell(row=tot_row + 1, column=1,
                   value="Note: no 'include in totals' column in this layout, so the total adds every row.").font = GREY
    bills.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"

    # ---------------- Monthly
    mon = wb.create_sheet("Monthly")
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

    # ---------------- Things to check
    chk = wb.create_sheet("Things to check")
    heads = ["Priority", "What we found", "What to do", "Money at stake (£/year)", "Bill", "Type"]
    _header(chk, heads, widths={"What we found": 70, "What to do": 55, "Priority": 9, "Bill": 15, "Type": 26})
    r_i = 2
    for k, ins in enumerate(batch.get("insights", []), start=1):
        impact = ins.get("impact_gbp_per_year")
        vals = [k, f"{ins['title']}. {ins['message']}", ins["action"],
                impact if impact else ("None: no money lost" if impact == 0 else "Depends on quotes"),
                "All bills", ins["code"]]
        for j, v in enumerate(vals, start=1):
            c = chk.cell(row=r_i, column=j, value=v)
            c.alignment = Alignment(wrap_text=True, vertical="top")
        r_i += 1
    prio = len(batch.get("insights", [])) + 1
    for doc in docs:
        for f in doc["validation"]["flags"]:
            if f["severity"] == "info":
                continue
            vals = [prio, f["message"], f["action"], "None: charged correctly" if "No money to recover" in f["action"] else "Check",
                    doc["document"].get("document_number") or doc["source"]["filename"], f["code"]]
            for j, v in enumerate(vals, start=1):
                c = chk.cell(row=r_i, column=j, value=v)
                c.alignment = Alignment(wrap_text=True, vertical="top")
            r_i += 1
            prio += 1
    for f in batch.get("account_flags", []):
        vals = [prio, f["message"], f["action"], "Check", "Account", f["code"]]
        for j, v in enumerate(vals, start=1):
            chk.cell(row=r_i, column=j, value=v).alignment = Alignment(wrap_text=True, vertical="top")
        r_i += 1
        prio += 1
    _body(chk, {4: '£#,##0;-£#,##0;"-"'})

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

    # ---------------- Charge lines
    cl = wb.create_sheet("Charge lines")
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

    for sheet in wb.worksheets:
        sheet.page_setup.orientation = "landscape"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    wb.save(path)
    return path
