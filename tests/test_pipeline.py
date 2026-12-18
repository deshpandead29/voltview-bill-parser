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
    "period_start": "2026-10-01", "period_end": "2026-10-31", "cancels_document_number": None,
    "replaces_document_number": None,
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
    "water_total_gbp": "630.68", "wastewater_total_gbp": "392.34", "other_total_gbp": None,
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
