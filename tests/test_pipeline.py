"""Run with:  python -m pytest -q tests
Uses the 28 sample bills in samples/ and the awkward files in tests/hostile/
(build them first with: python tests/make_hostile_docs.py samples tests/hostile)."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from voltview_bills.ai_fallback import extract_with_ai, redact
from voltview_bills.extract import open_document
from voltview_bills.pipeline import parse_batch
from voltview_bills.validate import check_document

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = sorted((ROOT / "samples").glob("*.pdf"))
HOSTILE = sorted((ROOT / "tests" / "hostile").glob("*"))


@pytest.fixture(scope="module")
def batch():
    return parse_batch([(p.name, p.read_bytes()) for p in SAMPLES], use_ai=False)


def by_number(batch, n):
    return next(d for d in batch["documents"] if d["document"]["document_number"] == n)


def test_every_sample_is_read(batch):
    assert batch["summary"]["documents_received"] == 28
    assert batch["summary"]["needs_review"] == 0
    assert all(d["extraction"]["method"] == "template" for d in batch["documents"])


def test_cancelled_bills_are_not_double_counted(batch):
    s = batch["summary"]
    assert (s["bills_counted"], s["cancelled_bills"], s["credit_notes"]) == (24, 2, 2)
    assert by_number(batch, "20010472003")["document"]["status"] == "cancelled"
    assert by_number(batch, "20010472004")["document"]["status"] == "replacement"
    assert by_number(batch, "30000158001")["totals"]["gross_pence"] == -115289
    assert s["total_billed_pence"] == 3025210


def test_payments_reconcile_to_bills(batch):
    """Every payment on the account matches a bill we counted (the last bill isn't paid yet)."""
    paid = sum(-t["amount_pence"] for d in batch["documents"]
               for t in d["account"].get("transactions", []) if t["type"] == "payment")
    counted = [d for d in batch["documents"] if d["document"]["status"] in ("current", "replacement")]
    counted.sort(key=lambda d: d["document"]["period"]["start"])
    assert paid == sum(d["totals"]["gross_pence"] for d in counted[:-1])


def test_supplier_mistakes_are_flagged_not_fixed(batch):
    aug = by_number(batch, "20010472022")
    codes = [f["code"] for f in aug["validation"]["flags"]]
    assert codes == ["LINE_AMOUNT_MISMATCH"]
    line = next(c for c in aug["charges"] if c["net_pence"] == 48549)  # kept as printed
    assert line["quantity"] == "228"
    oct_ = by_number(batch, "20010472011")
    assert [f["code"] for f in oct_["validation"]["flags"]] == ["DETAIL_TOTAL_MISMATCH"]
    assert oct_["totals"]["gross_pence"] == 120053
    others = [d for d in batch["documents"] if d["document"]["document_number"] not in ("20010472022", "20010472011")]
    assert all(not d["validation"]["flags"] for d in others)


def test_leak_finding(batch):
    leak = next(i for i in batch["insights"] if i["code"] == "LIKELY_CONTINUOUS_USE")
    assert 700 <= leak["impact_gbp_per_year"] <= 900


@pytest.mark.skipif(not HOSTILE, reason="run tests/make_hostile_docs.py first")
def test_awkward_documents_fail_loudly():
    files = [(p.name, p.read_bytes()) for p in SAMPLES + HOSTILE]
    b = parse_batch(files, use_ai=False)
    assert b["summary"]["total_billed_pence"] == 3025210  # nothing slipped into the totals
    status = {d["source"]["filename"]: d for d in b["documents"]}
    expect = {
        "June water bill (copy).pdf": "DUPLICATE_FILE",
        "2026-08 bill missing page 4.pdf": "MISSING_SECTION",
        "2026-09 bill password protected.pdf": "PASSWORD_PROTECTED",
        "2026-01 bill scanned.pdf": "NO_TEXT_LAYER",
        "Heron Water bill (other site).pdf": "UNRECOGNISED_LAYOUT",
        "Unicorn statement of account.pdf": "NOT_A_BILL",
        "Electricity bill November.pdf": "UNSUPPORTED_UTILITY",
        "photo of bill.pdf": "NOT_A_PDF",
    }
    for name, code in expect.items():
        assert code in [f["code"] for f in status[name]["validation"]["flags"]], name


class FakeClient:
    """Stands in for the Claude API in tests. It returns a fixed answer, so this
    tests our handling of AI output, not the AI itself."""

    def __init__(self, answer):
        self.answer = answer
        self.sent = None
        self.messages = self

    def create(self, **kw):
        self.sent = kw
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(self.answer))])


HERON_ANSWER = {
    "supplier": "Heron Water Business Services", "document_type": "invoice", "document_number": "HW-558201",
    "issue_date": "2026-11-05", "due_date": "2026-11-20", "account_number": "CB-0091",
    "customer_name": "Cloudberry Hospitality Ltd", "site_address": "Unit 4 Fennel Yard, Merrowvale ZZ4 9PL",
    "period_start": "2026-10-01", "period_end": "2026-10-31", "cancels_document_number": "",
    "replaces_document_number": "",
    "meters": [{"serial": "HW1102", "return_to_sewer_pct": "90"}, {"serial": "HW1103", "return_to_sewer_pct": "90"}],
    "meter_reads": [
        {"meter_serial": "HW1102", "from": {"date": "2026-10-01", "value": 5120, "type": "actual"},
         "to": {"date": "2026-11-01", "value": 5301, "type": "actual"}, "consumption_m3": "181"},
        {"meter_serial": "HW1103", "from": {"date": "2026-10-01", "value": 880, "type": "estimated"},
         "to": {"date": "2026-11-01", "value": 912, "type": "estimated"}, "consumption_m3": "32"}],
    "charges": [
        {"service": "water", "charge_type": "volumetric", "description": "Water supply", "quantity": "213",
         "unit": "m3", "unit_rate_gbp": "2.9100", "net_gbp": "619.83", "vat_code": "Z", "vat_gbp": "0", "page": 1},
        {"service": "wastewater", "charge_type": "volumetric", "description": "Sewerage", "quantity": "191.7",
         "unit": "m3", "unit_rate_gbp": "1.9800", "net_gbp": "379.57", "vat_code": "Z", "vat_gbp": "0", "page": 1},
        {"service": "wastewater", "charge_type": "area_based", "description": "Surface water drainage",
         "quantity": "31", "unit": "day", "unit_rate_gbp": "0.4120", "net_gbp": "12.77", "vat_code": "Z",
         "vat_gbp": "0", "page": 1},
        {"service": "water", "charge_type": "standing", "description": "Standing charge", "quantity": "31",
         "unit": "day", "unit_rate_gbp": "0.3500", "net_gbp": "10.85", "vat_code": "Z", "vat_gbp": "0", "page": 1}],
    "water_total_gbp": "", "wastewater_total_gbp": "", "other_total_gbp": "",
    "vat_total_gbp": "0", "total_gbp": "1023.02", "amount_due_gbp": "1023.02", "balance_brought_forward_gbp": "0",
}


def _heron_pdf():
    p = ROOT / "tests" / "hostile" / "Heron Water bill (other site).pdf"
    return open_document(p.name, p.read_bytes())


@pytest.mark.skipif(not HOSTILE, reason="run tests/make_hostile_docs.py first")
def test_ai_output_goes_through_the_same_checks():
    pdf = _heron_pdf()
    client = FakeClient(HERON_ANSWER)
    parsed = extract_with_ai(pdf, client=client)
    doc = {"source": {}, **parsed}
    assert check_document(doc) == []          # a correct read passes cleanly
    bad = json.loads(json.dumps(HERON_ANSWER))
    bad["charges"][0]["net_gbp"] = "691.83"   # AI swaps two digits
    doc = {"source": {}, **extract_with_ai(pdf, client=FakeClient(bad))}
    assert "LINE_AMOUNT_MISMATCH" in [f["code"] for f in check_document(doc)]


def test_bank_details_are_removed_before_sending():
    text = "Sort Code: 12-34-56 Account Number: 12345678 billing@unicornwater.example Call 0300 123 4567"
    out = redact(text)
    assert "12-34-56" not in out and "12345678" not in out and "@" not in out and "4567" not in out


def test_outputs_match_the_published_schema(batch):
    import jsonschema
    schema = json.loads((ROOT / "schema" / "document.schema.json").read_text())
    for d in batch["documents"]:
        jsonschema.validate(d, schema)


def test_api_round_trip():
    from fastapi.testclient import TestClient
    from api import app
    c = TestClient(app)
    p = SAMPLES[0]
    r = c.post("/v1/documents", files={"file": (p.name, p.read_bytes(), "application/pdf")})
    assert r.status_code == 200 and r.json()["totals"]["gross_pence"] == 95365
    r = c.post("/v1/batches", files=[("files", (q.name, q.read_bytes(), "application/pdf")) for q in SAMPLES[:6]])
    assert r.status_code == 200 and r.json()["summary"]["cancelled_bills"] == 1
    r = c.post("/v1/batches/xlsx?layout=cloudberry_example",
               files=[("files", (q.name, q.read_bytes(), "application/pdf")) for q in SAMPLES[:3]])
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_a_charge_line_we_failed_to_read_is_caught(batch):
    doc = json.loads(json.dumps(by_number(batch, "20010472026")))
    doc["charges"].pop()  # pretend the template missed the standing charge
    assert "LINES_DONT_EXPLAIN_TOTAL" in [f["code"] for f in check_document(doc)]


def test_every_bill_has_a_due_date(batch):
    """Found by the manual-entry exercise: revised bills print the due date a line lower."""
    bills = [d for d in batch["documents"] if d["document"]["document_type"] == "invoice"]
    assert all(d["document"]["due_date"] for d in bills)
    assert by_number(batch, "20010472004")["document"]["due_date"] == "2025-03-15"


# ---- payment status, missing bills, audit trail (added after the manual-entry exercise)
from datetime import date  # noqa: E402

AS_OF = date(2026, 12, 19)


@pytest.fixture(scope="module")
def dated_batch():
    return parse_batch([(p.name, p.read_bytes()) for p in SAMPLES], use_ai=False, as_of=AS_OF)


def test_payment_status_matches_payments_seen_on_later_bills(dated_batch):
    b = dated_batch
    first = by_number(b, "20010472001")["payment"]
    assert (first["status"], first["paid_on"], first["recommendation"]) == ("paid", "2025-01-15", "do_not_pay")
    assert "20010472002 page 3" in first["evidence"]
    assert by_number(b, "20010472003")["payment"]["status"] == "cancelled"
    assert by_number(b, "30000158001")["payment"]["status"] == "credit"
    assert by_number(b, "20010472004")["payment"]["paid_on"] == "2025-03-15"
    assert b["summary"]["already_paid"] == 23


def test_newest_bill_is_held_with_a_question_not_marked_pay(dated_batch):
    latest = by_number(dated_batch, "20010472026")["payment"]
    assert latest["recommendation"] == "hold" and "Direct Debit" in latest["question"]
    assert dated_batch["summary"]["to_pay"] == 0


def test_payment_method_setting_changes_the_suggestion(tmp_path):
    cfg = tmp_path / "accounts.json"
    files = [(p.name, p.read_bytes()) for p in SAMPLES]
    cfg.write_text(json.dumps({"accounts": {"7042861": {"payment_method": "bank_transfer"}}}))
    b = parse_batch(files, use_ai=False, as_of=AS_OF, accounts_config=str(cfg))
    assert by_number(b, "20010472026")["payment"]["recommendation"] == "pay"
    assert b["summary"]["to_pay_pence"] == 127872
    cfg.write_text(json.dumps({"accounts": {"7042861": {"payment_method": "direct_debit"}}}))
    b = parse_batch(files, use_ai=False, as_of=AS_OF, accounts_config=str(cfg))
    assert by_number(b, "20010472026")["payment"]["recommendation"] == "none"


def test_partial_batch_finds_missing_bills_and_settled_ones():
    """Priya's 9-document catch-up batch from the manual exercise."""
    keep = {f"20010472{n}" for n in ("001", "002", "003", "004", "005", "006", "011", "022")} | {"30000158001"}
    files = [(p.name, p.read_bytes()) for p in SAMPLES if p.stem.split("_")[1] in keep]
    assert len(files) == 9
    b = parse_batch(files, use_ai=False, as_of=AS_OF)
    codes = [f["code"] for f in b["account_flags"]]
    assert "MISSING_BILL_NUMBERS" in codes and "NEXT_BILL_LATE" in codes
    assert by_number(b, "20010472006")["payment"]["status"] == "settled"
    assert by_number(b, "20010472022")["payment"]["recommendation"] == "hold"


def test_every_document_carries_its_checks(dated_batch):
    for d in dated_batch["documents"]:
        assert d["validation"]["checks"]
    aug = by_number(dated_batch, "20010472022")["validation"]["checks"]
    failed = [c["check"] for c in aug if c["result"] == "failed"]
    assert failed == ["Each charge line: quantity x rate = amount"]
    assert len(aug) == 17


def test_every_document_has_its_dates(batch):
    """Found in review: September bills print 'Tax Point01 September' with no space."""
    for d in batch["documents"]:
        assert d["document"]["issue_date"], d["source"]["filename"]
    assert by_number(batch, "20010472010")["document"]["issue_date"] == "2025-09-01"


def test_a_blank_required_field_is_never_silent(batch):
    doc = json.loads(json.dumps(by_number(batch, "20010472010")))
    doc["document"]["issue_date"] = None
    assert "REQUIRED_FIELD_MISSING" in [f["code"] for f in check_document(doc)]


# --- Real-world layouts: scanned pages, gas bills -------------------------------------------

def _pdf_bytes(lines_per_page, scanned_pages=()):
    """Builds a small test PDF. Pages listed in scanned_pages are images only (no text layer)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from PIL import Image, ImageDraw
    from pypdf import PdfReader, PdfWriter
    import io
    w = PdfWriter()
    for n, lines in enumerate(lines_per_page, start=1):
        buf = io.BytesIO()
        if n in scanned_pages:
            im = Image.new("RGB", (595, 842), "white")
            d = ImageDraw.Draw(im)
            for i, line in enumerate(lines):
                d.text((40, 40 + 16 * i), line, fill="black")
            im.save(buf, "PDF")
        else:
            c = canvas.Canvas(buf, pagesize=A4)
            for i, line in enumerate(lines):
                c.drawString(40, 800 - 16 * i, line)
            c.save()
        w.add_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_gas_bill_is_named_as_energy_even_though_it_prints_m3():
    from voltview_bills.pipeline import parse_file
    data = _pdf_bytes([["TEST DOCUMENT  Gas Invoice", "Meter Point Reference 1234567", "Units 412 m3",
                        "Calorific value 39.4", "Energy 4,512 kWh at 6.10 p per kWh", "Climate Change Levy"]])
    doc = parse_file("gas.pdf", data, use_ai=False)
    assert [f["code"] for f in doc["validation"]["flags"]] == ["UNSUPPORTED_UTILITY"]


def test_partly_scanned_water_bill_is_held_not_half_read():
    from voltview_bills.pipeline import parse_file
    pages = [["TEST DOCUMENT  Your water bill  Total 1,023.02"],
             ["Wastewater charges", "Sewerage 191.7 m3 at 1.98 per m3", "Surface water drainage 31 days",
              "Meter HW1102 previous 5120 current 5301"]]
    doc = parse_file("wave.pdf", _pdf_bytes(pages, scanned_pages=(1,)), use_ai=False)
    f = doc["validation"]["flags"][0]
    assert f["code"] == "PARTLY_SCANNED" and "1 of 2" in f["message"]
    assert doc["document"]["status"] == "needs_review"


def test_scanned_bill_goes_to_ai_as_a_pdf_and_is_marked():
    from voltview_bills.pipeline import parse_file
    pages = [["TEST DOCUMENT  Heron Water  Your water bill"], ["Wastewater charges"]]
    fake = FakeClient(HERON_ANSWER)
    import voltview_bills.ai_fallback as ai
    real = ai.call_model
    ai.call_model = lambda text, client=None, pdf_bytes=None: real(text, client=fake, pdf_bytes=pdf_bytes)
    try:
        doc = parse_file("scan.pdf", _pdf_bytes(pages, scanned_pages=(1, 2)), use_ai=True)
    finally:
        ai.call_model = real
    sent = fake.sent["messages"][0]["content"]
    assert isinstance(sent, list) and sent[0]["type"] == "document"     # the PDF went, not partial text
    codes = [f["code"] for f in doc["validation"]["flags"]]
    assert "READ_FROM_SCAN" in codes and "AI_EXTRACTED" in codes
    assert doc["extraction"]["redacted_before_sending"] is False
    assert doc["totals"]["gross_pence"] == 102302


def test_ai_saying_electricity_is_not_counted_as_water():
    from voltview_bills.pipeline import parse_file
    import voltview_bills.ai_fallback as ai
    answer = {**HERON_ANSWER, "utility": "electricity"}
    real = ai.call_model
    ai.call_model = lambda text, client=None, pdf_bytes=None: real(text, client=FakeClient(answer), pdf_bytes=pdf_bytes)
    try:
        doc = parse_file("elec.pdf", _pdf_bytes([["TEST"], ["TEST"]], scanned_pages=(1, 2)), use_ai=True)
    finally:
        ai.call_model = real
    assert [f["code"] for f in doc["validation"]["flags"]] == ["UNSUPPORTED_UTILITY"]


def _ai_doc(answer, monkeypatch_target=None):
    from voltview_bills.pipeline import parse_file
    import voltview_bills.ai_fallback as ai
    real = ai.call_model
    ai.call_model = lambda text, client=None, pdf_bytes=None: real(text, client=FakeClient(answer), pdf_bytes=pdf_bytes)
    try:
        return parse_file("t.pdf", _pdf_bytes([["TEST DOCUMENT  Your water bill"], ["Wastewater charges"]],
                                               scanned_pages=(1, 2)), use_ai=True)
    finally:
        ai.call_model = real


def test_fixed_charge_without_quantity_doesnt_crash():
    a = json.loads(json.dumps(HERON_ANSWER))
    a["charges"][3]["quantity"] = ""          # e.g. "Standing charge ... £10.85" with no days printed
    doc = _ai_doc(a)
    assert "LINE_NOT_CHECKABLE" in [f["code"] for f in doc["validation"]["flags"]]
    assert doc["totals"]["gross_pence"] == 102302


def test_amount_that_isnt_a_number_is_flagged_not_crashed():
    a = json.loads(json.dumps(HERON_ANSWER))
    a["charges"][2]["net_gbp"] = "N/A"
    doc = _ai_doc(a)
    assert "AI_VALUE_UNREADABLE" in [f["code"] for f in doc["validation"]["flags"]]


def test_cut_off_ai_answer_holds_the_bill():
    class CutOff(FakeClient):
        def create(self, **kw):
            return SimpleNamespace(stop_reason="max_tokens", content=[SimpleNamespace(type="text", text='{"supplier": "Wa')])
    from voltview_bills.pipeline import parse_file
    import voltview_bills.ai_fallback as ai
    real = ai.call_model
    ai.call_model = lambda text, client=None, pdf_bytes=None: real(text, client=CutOff(None), pdf_bytes=pdf_bytes)
    try:
        doc = parse_file("long.pdf", _pdf_bytes([["TEST"], ["TEST"]], scanned_pages=(1, 2)), use_ai=True)
    finally:
        ai.call_model = real
    assert [f["code"] for f in doc["validation"]["flags"]] == ["AI_READ_FAILED"]
    assert doc["document"]["status"] == "needs_review"


def test_unprinted_return_to_sewer_and_separate_trade_effluent_are_not_false_alarms():
    # Shaped like a real Wave bill: sewerage on 95% of water, % not printed; trade effluent its own page-1 line.
    a = json.loads(json.dumps(HERON_ANSWER))
    a["meters"] = [{"serial": "M1", "return_to_sewer_pct": ""}]
    a["meter_reads"] = [{"meter_serial": "M1", "from": {"date": "2026-10-01", "value": 5147, "type": "estimated"},
                         "to": {"date": "2026-11-01", "value": 5778, "type": "estimated"}, "consumption_m3": "631"}]
    a["charges"] = [
        {"service": "water", "charge_type": "volumetric", "description": "Water", "quantity": "631", "unit": "m3",
         "unit_rate_gbp": "1.79123", "net_gbp": "1130.27", "vat_code": "Z", "vat_gbp": "0", "page": 2},
        {"service": "wastewater", "charge_type": "volumetric", "description": "Sewerage", "quantity": "599.45",
         "unit": "m3", "unit_rate_gbp": "2.11996", "net_gbp": "1270.81", "vat_code": "Z", "vat_gbp": "0", "page": 2},
        {"service": "wastewater", "charge_type": "trade_effluent", "description": "Trade effluent", "quantity": "",
         "unit": "", "unit_rate_gbp": "", "net_gbp": "6.79", "vat_code": "Z", "vat_gbp": "0", "page": 3}]
    a.update({"water_total_gbp": "1130.27", "wastewater_total_gbp": "1270.81", "other_total_gbp": "6.79",
              "total_gbp": "2407.87", "amount_due_gbp": "2407.87"})
    codes = [f["code"] for f in _ai_doc(a)["validation"]["flags"]]
    for false_alarm in ("SEWER_VOLUME_MISMATCH", "SERVICE_TOTAL_MISMATCH", "SUMMARY_TOTAL_MISMATCH"):
        assert false_alarm not in codes, codes


def test_rates_printed_in_pence_are_checked_in_pounds():
    # Water Plus prints 155.86 (pence per m3): 119 m3 x 155.86p = £185.47, not £18,547.34.
    a = json.loads(json.dumps(HERON_ANSWER))
    a["charges"][0].update({"quantity": "119", "unit_rate_gbp": "155.86", "rate_printed_in": "pence", "net_gbp": "185.47"})
    a["total_gbp"] = a["amount_due_gbp"] = "588.66"   # 1023.02 - 619.83 + 185.47
    doc = _ai_doc(a)
    assert "LINE_AMOUNT_MISMATCH" not in [f["code"] for f in doc["validation"]["flags"]]
    assert doc["charges"][0]["unit_rate_gbp"] == "1.5586" and doc["charges"][0]["rate_printed_as"] == "155.86"


# --- Follow-up documents from the VoltView-style review (tests/followup/) -------------------------

FOLLOWUP = ROOT / "tests" / "followup"


def _run(add=(), remove=()):
    files = [(p.name, p.read_bytes()) for p in SAMPLES if p.name not in remove]
    files += [(n, (FOLLOWUP / n).read_bytes()) for n in add]
    return parse_batch(files, use_ai=False, as_of=AS_OF)


def _doc(b, name):
    return next(d for d in b["documents"] if d["source"]["filename"] == name)


def test_real_overcharge_is_shown_as_money_and_kept_in_front():
    # Page 1 of the October bill raised by £100; the charge lines left alone.
    name = "T1_2026-10_page1_total_wrong.pdf"
    b = _run(add=[name], remove=["2026-10-01_20010472024.pdf"])
    d = _doc(b, name)
    assert d["payment"]["recommendation"] == "query"
    assert all(f.get("charged_correctly") is not True for f in d["validation"]["flags"] if f["severity"] == "error")
    assert any(f.get("money_pence") == 10000 for f in d["validation"]["flags"])
    # and the spreadsheet says so, not "charged correctly"
    import tempfile
    from openpyxl import load_workbook
    from voltview_bills.export_xlsx import write_workbook
    with tempfile.TemporaryDirectory() as t:
        write_workbook(b, Path(t) / "x.xlsx")
        wb = load_workbook(Path(t) / "x.xlsx")
        found = [[c.value for c in r] for r in wb["Summary"].iter_rows()]
        mine = [r for r in found if r[0] == d["document"]["document_number"]]
        assert mine and all("charged correctly" not in str(r[1]) for r in mine)
        assert sum(1 for r in mine if str(r[1]).startswith("£100.00 over")) == 1     # shown once, not three times
        bills = [[c.value for c in r] for r in wb["Bills"].iter_rows(min_row=4)]
        row = next(r for r in bills if r[1] == d["document"]["document_number"])
        assert row[5] == "Query with supplier"
        assert any(r[0] == d["document"]["document_number"] and r[3] == "Query it with the supplier" for r in found)


def test_resaved_copy_of_a_bill_is_not_counted_twice():
    b = _run(add=["T3_June bill from portal.pdf"])
    assert b["summary"]["bills_counted"] == 24 and b["summary"]["total_billed_pence"] == 3025210
    assert _doc(b, "T3_June bill from portal.pdf")["document"]["status"] == "duplicate"


def test_two_files_with_one_number_but_different_amounts_are_both_held():
    import copy
    b0 = _run()
    from voltview_bills.validate import check_batch
    docs = copy.deepcopy([d for d in b0["documents"]])
    twin = copy.deepcopy(next(d for d in docs if d["document"]["document_number"] == "20010472007"))
    twin["source"]["sha256"] = "different"
    twin["source"]["filename"] = "edited.pdf"
    twin["totals"]["gross_pence"] += 5000
    for d in docs + [twin]:
        d["document"]["status"] = "current" if d["document"]["document_type"] == "invoice" else d["document"]["status"]
    check_batch(docs + [twin])
    held = [d for d in docs + [twin] if d["document"]["document_number"] == "20010472007"]
    assert all(d["document"]["status"] == "needs_review" for d in held)


def test_later_bill_with_a_balance_gap_is_no_proof_of_payment():
    # A January bill that shows only £1,200 of the £1,278.72 paid, yet £0 brought forward.
    b = _run(add=["T17_2027-01_next_bill_shows_underpayment.pdf"])
    dec = next(d for d in b["documents"] if d["document"]["document_number"] == "20010472026")
    assert dec["payment"]["status"] != "settled"


def test_second_site_is_named_and_kept_apart():
    b = _run(add=["T2_second_site_harbour_row.pdf"])
    assert "SEVERAL_ACCOUNTS" in [f["code"] for f in b["account_flags"]]
    leak = [i for i in b["insights"] if i["code"] == "LIKELY_CONTINUOUS_USE"]
    assert leak and all(i["account_number"] == "7042861" for i in leak)


def test_supplier_letter_is_not_called_a_bill():
    b = _run(add=["T10_Unicorn tariff letter.pdf"])
    assert [f["code"] for f in _doc(b, "T10_Unicorn tariff letter.pdf")["validation"]["flags"]] == ["NOT_A_BILL"]


def test_scanned_payments_page_is_flagged():
    name = "T7_2026-09_page3_scanned.pdf"
    b = _run(add=[name], remove=["2026-09-01_20010472023.pdf"])
    assert "PAGE_NOT_READ" in [f["code"] for f in _doc(b, name)["validation"]["flags"]]


def test_spreadsheet_summary_survives_sorting_and_new_rows():
    import subprocess, tempfile, json as _json
    from openpyxl import load_workbook
    from voltview_bills.export_xlsx import write_workbook
    recalc = "/mnt/skills/public/xlsx/scripts/recalc.py"
    if not Path(recalc).exists():
        pytest.skip("LibreOffice recalc script not available")
    with tempfile.TemporaryDirectory() as t:
        x = Path(t) / "x.xlsx"
        write_workbook(_run(), x)
        wb = load_workbook(x)
        assert wb.sheetnames == ["Summary", "Bills", "Checks"]
        ws = wb["Bills"]
        rows = [[ws.cell(r, c).value for c in range(1, 13)] for r in range(4, ws.max_row + 1)]
        rows.sort(key=lambda r: -(r[3] or 0))                      # Hannah sorts by amount
        for i, r in enumerate(rows, start=4):
            for c, v in enumerate(r, start=1):
                ws.cell(i, c).value = v
        n = ws.max_row + 1                                         # and types in next month's bill
        for c, v in {2: "20010472027", 4: 1160.00, 6: "To decide", 12: "Yes"}.items():
            ws.cell(n, c).value = v
        ws.cell(5, 10).value = "Yes"                               # finance ticks one payment
        wb.save(x)
        assert _json.loads(subprocess.run(["python3", recalc, str(x), "60"], capture_output=True, text=True).stdout)["status"] == "success"
        v = load_workbook(x, data_only=True)["Summary"]
        nums = {r[0]: (r[1], r[2]) for r in v.iter_rows(values_only=True) if r[0]}
        assert nums["All bills"] == (25, pytest.approx(31412.10))
        assert nums["Paid: we found the payment"] == (23, pytest.approx(28973.38))
        assert nums["Not paid yet, or not shown yet"] == (2, pytest.approx(2438.72))
        assert nums["Ticked off on your bank statement"][0] == 1
        assert nums["Cancelled bills and credit notes (not counted)"][0] == 4
