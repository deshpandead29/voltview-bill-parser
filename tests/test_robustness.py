"""Faults found by two independent code reviews, each rebuilt from the real sample bills
so it stays fixed. Run with:  python -m pytest -q tests"""
import io
import random
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfWriter

from tests.pdf_edit import edit
from voltview_bills.ai_fallback import redact
from voltview_bills.pipeline import parse_batch, parse_file, parse_file_safely

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = sorted((ROOT / "samples").glob("*.pdf"))
AUG = next(p for p in SAMPLES if "20010472022" in p.name)
SEP = next(p for p in SAMPLES if "20010472023" in p.name)
AS_OF = date(2026, 12, 21)


def files(paths):
    return [(p.name, p.read_bytes()) for p in paths]


def batch_of(paths):
    return parse_batch(files(paths), use_ai=False, as_of=AS_OF)


def doc(batch, number):
    return next(d for d in batch["documents"] if d["document"]["document_number"] == number)


def codes(d):
    return {f["code"] for f in d["validation"]["flags"]}


# ---------------------------------------------------------------- one bad file never stops the rest

def test_damaged_pdfs_are_rejected_never_crash():
    src = AUG.read_bytes()
    rnd = random.Random(7)
    variants = [src[:cut] for cut in range(200, len(src), len(src) // 40)]
    for _ in range(60):
        b = bytearray(src)
        for _ in range(rnd.randint(1, 30)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        variants.append(bytes(b))
    for v in variants:
        d = parse_file("damaged.pdf", v, use_ai=False)      # must not raise
        assert d["document"]["status"] in ("rejected", "needs_review", "current")


@pytest.mark.parametrize("old,new", [
    ("01 August 2026", "01 Sept 2026"),                        # a common UK abbreviation: read it
    ("For the period 01 July 2026 - 31 July 2026", "For the period 01 July 2026 - 31 June 2026"),   # no such day
    ("15 August 2026", "32 August 2026"),
])
def test_odd_dates_are_read_or_held_never_crash(tmp_path, old, new):
    bad = edit(AUG, tmp_path / "odd date.pdf", [(0, old, new, 0)])
    b = batch_of(SAMPLES[:3] + [bad])                       # the whole batch still goes through
    d = next(x for x in b["documents"] if x["source"]["filename"] == "odd date.pdf")
    if "Sept" in new:
        assert d["document"]["issue_date"] == "2026-09-01"
    else:
        assert d["document"]["status"] == "needs_review" and "MISSING_SECTION" in codes(d)


def test_decimal_meter_reading_doesnt_break_the_batch(tmp_path):
    bad = edit(AUG, tmp_path / "decimal.pdf", [(3, "83", "83.5", 0)])
    b = batch_of(SAMPLES[:2] + [bad])
    assert "." in b["summary"]["total_water_m3"]


def test_bill_without_an_amount_to_pay_is_held_not_crashed(tmp_path):
    bad = edit(AUG, tmp_path / "no amount.pdf", [(0, "Please pay £1,643.33", "Amount owed £1,643.33")])
    b = batch_of(SAMPLES[:3] + [bad])
    d = next(x for x in b["documents"] if x["source"]["filename"] == "no amount.pdf")
    assert "REQUIRED_FIELD_MISSING" in codes(d)
    assert d["payment"]["recommendation"] == "query"


def test_an_unforeseen_parser_error_holds_one_file(monkeypatch):
    import voltview_bills.pipeline as pl

    def boom(*a, **k):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(pl, "parse_file", boom)
    d = parse_file_safely("x.pdf", AUG.read_bytes(), use_ai=False)
    assert d["document"]["status"] == "needs_review" and "PARSER_ERROR" in codes(d)


# ---------------------------------------------------------------- money

def test_overpayment_carried_as_credit_means_the_bill_was_settled(tmp_path):
    # Sept bill shows £1,693.33 received against August's £1,643.33, with £50 carried forward in credit.
    over = edit(SEP, tmp_path / SEP.name, [
        (0, "£1,643.33 CR", "£1,693.33 CR"), (0, "£0.00", "£50.00 CR", 0),
        (0, "Please pay £1,526.95", "Please pay £1,476.95"), (2, "1,643.33 CR", "1,693.33 CR")])
    b = batch_of([p for p in SAMPLES if p.name < "2026-09"] + [over])
    aug = doc(b, "20010472022")
    assert aug["payment"]["status"] == "settled"
    assert aug["payment"]["recommendation"] != "pay" and "in credit" in aug["payment"]["evidence"]


def test_replacement_bill_cancels_the_original_even_without_its_credit_note():
    b = batch_of([p for p in SAMPLES if "30000158001" not in p.name])
    assert b["summary"]["total_billed_pence"] == 3025210      # unchanged: the original isn't counted
    old = doc(b, "20010472003")
    assert old["document"]["status"] == "cancelled" and "CREDIT_NOTE_NOT_RECEIVED" in codes(old)


def test_small_credit_note_doesnt_wipe_out_a_whole_bill(tmp_path):
    # Credit note 30000158002 cancels bill 20010472016 in full (£1,282.27). Make it a £100 credit and
    # leave out the replacement bill: the original must stay counted, and go to query.
    cn = next(p for p in SAMPLES if "30000158002" in p.name)
    small = edit(cn, tmp_path / cn.name, [(0, "£1,282.27 CR", "£100.00 CR")])
    keep = [p for p in SAMPLES if "30000158002" not in p.name and "20010472017" not in p.name]
    full = batch_of(keep)          # without the credit note at all
    b = batch_of(keep + [small])
    bill = doc(b, "20010472016")
    assert bill["document"]["status"] == "current" and "PARTLY_CREDITED" in codes(bill)
    assert bill["payment"]["recommendation"] == "query"
    assert b["summary"]["total_billed_pence"] == full["summary"]["total_billed_pence"]


def test_altered_copy_cant_push_out_the_real_bill(tmp_path):
    alt = edit(AUG, tmp_path / "copy of August.pdf", [(3, "485.49", "475.49")])
    b = batch_of([alt] + SAMPLES)
    real = next(d for d in b["documents"] if d["source"]["filename"] == AUG.name)
    assert real["document"]["status"] != "duplicate"
    assert "CONFLICTING_DOCUMENT_NUMBER" in codes(real)


def test_two_bills_saved_in_one_file_are_held_not_half_read(tmp_path):
    jul = next(p for p in SAMPLES if "20010472021" in p.name)
    both = edit(jul, tmp_path / "July and August.pdf", append=[AUG])
    d = parse_file(both.name, both.read_bytes(), use_ai=False)
    assert d["document"]["status"] == "needs_review" and "SEVERAL_DOCUMENTS_IN_FILE" in codes(d)


def test_swapped_pages_are_held_not_silently_misread(tmp_path):
    swapped = edit(AUG, tmp_path / "swapped.pdf", pages=[0, 2, 1, 3])
    d = parse_file(swapped.name, swapped.read_bytes(), use_ai=False)
    assert d["document"]["status"] == "needs_review"
    assert "order" in d["validation"]["flags"][0]["message"]


def test_held_bill_isnt_reported_as_missing(tmp_path):
    alt = edit(AUG, tmp_path / "copy of August.pdf", [(3, "485.49", "475.49")])
    b = batch_of(SAMPLES + [alt])
    assert not any(f["code"] == "MISSING_BILL_NUMBERS" for f in b["account_flags"])


# ---------------------------------------------------------------- files and data

def test_pdf_locked_against_editing_but_not_opening_is_read(tmp_path):
    w = PdfWriter(clone_from=str(AUG))
    w.encrypt(user_password="", owner_password="owner")
    buf = io.BytesIO()
    w.write(buf)
    d = parse_file("locked.pdf", buf.getvalue(), use_ai=False)
    assert d["document"]["status"] == "current"
    w = PdfWriter(clone_from=str(AUG))
    w.encrypt(user_password="secret")
    buf = io.BytesIO()
    w.write(buf)
    assert "PASSWORD_PROTECTED" in codes(parse_file("locked.pdf", buf.getvalue(), use_ai=False))


@pytest.mark.parametrize("text", [
    "Call 020 7946 0958", "+44 (0)20 7946 0958", "mobile 07700 900123",
    "IBAN GB29 NWBK 6016 1331 9268 19", "GB29NWBK60161331926819",
    "Pay to account 41234567, sort 40 11 62",
])
def test_more_phone_and_bank_formats_are_removed(text):
    out = redact(text)
    assert not any(n in out.replace(" ", "") for n in ("79460958", "900123", "31926819", "41234567", "401162"))


def test_bill_numbers_and_amounts_survive_redaction():
    t = "Account Number 7042861  Bill number 20010472001\nPlease pay £1,643.33\n980764231 4512 V 01/07/2026 4595 E 31/07/2026 83"
    assert redact(t) == t


def test_filename_cant_become_a_formula_in_the_spreadsheet(tmp_path):
    from voltview_bills.export_xlsx import write_workbook
    b = parse_batch([('=HYPERLINK("http://evil.example","Click").pdf', AUG.read_bytes())] + files(SAMPLES[:2]),
                    use_ai=False, as_of=AS_OF)
    out = tmp_path / "w.xlsx"
    write_workbook(b, out)
    wb = load_workbook(out)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                assert not (c.data_type == "f" and "evil.example" in str(c.value)), (ws.title, c.coordinate)


def test_api_deletes_the_workbook_and_refuses_oversized_batches(monkeypatch, tmp_path):
    import tempfile
    from fastapi.testclient import TestClient
    import api
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    c = TestClient(api.app)
    r = c.post("/v1/batches/xlsx", files=[("files", (p.name, p.read_bytes(), "application/pdf")) for p in SAMPLES[:3]])
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert not list(tmp_path.glob("voltview-*"))
    monkeypatch.setattr(api, "MAX_FILES", 2)
    r = c.post("/v1/batches", files=[("files", (p.name, p.read_bytes(), "application/pdf")) for p in SAMPLES[:3]])
    assert r.status_code == 413


def test_api_never_returns_500_on_a_damaged_file():
    from fastapi.testclient import TestClient
    import api
    c = TestClient(api.app)
    bad = AUG.read_bytes()[:5000]
    r = c.post("/v1/documents", files={"file": ("bad.pdf", bad, "application/pdf")})
    assert r.status_code == 200 and r.json()["document"]["status"] in ("rejected", "needs_review")
    r = c.post("/v1/batches", files=[("files", ("bad.pdf", bad, "application/pdf"))]
               + [("files", (p.name, p.read_bytes(), "application/pdf")) for p in SAMPLES[:2]])
    assert r.status_code == 200
