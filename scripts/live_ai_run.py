"""Live AI fallback run. Needs ANTHROPIC_API_KEY in the environment:
    ANTHROPIC_API_KEY=... python scripts/live_ai_run.py
Writes docs/ai_fallback_live_run.json.
Runs the AI reader on (a) the unfamiliar Heron Water test bill and (b) three real
Unicorn bills where we already know the right answer from the fixed-rules reader,
then compares field by field and runs the normal checks on the AI output."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voltview_bills.ai_fallback import extract_with_ai, MODEL
from voltview_bills.extract import open_document
from voltview_bills.templates import unicorn_water
from voltview_bills.validate import check_document
from voltview_bills.money import pence_to_str

R = Path(__file__).resolve().parent.parent
cases = [
    ("Heron Water test bill (unfamiliar layout)", R / "tests/hostile/Heron Water bill (other site).pdf"),
    ("Unicorn Aug 2026 (line error: £485.49 vs £477.09)", R / "samples/2026-08-01_20010472022.pdf"),
    ("Unicorn Mar 2025 credit note", R / "samples/2025-03-10_30000158001.pdf"),
    ("Unicorn Mar 2025 replacement bill", R / "samples/2025-03-10_20010472004.pdf"),
]
out = {"model": MODEL, "results": []}
for label, path in cases:
    pdf = open_document(path.name, path.read_bytes())
    t0 = time.time()
    try:
        ai = extract_with_ai(pdf)
    except Exception as e:
        out["results"].append({"case": label, "error": repr(e)}); print(label, "ERROR", e); continue
    secs = round(time.time() - t0, 1)
    doc = {"source": {}, **ai}
    flags = [f["code"] for f in check_document(doc)]
    cmp = None
    if unicorn_water.matches(pdf):
        tpl = unicorn_water.parse(pdf)
        def key(d):
            return {
                "document_number": d["document"]["document_number"], "type": d["document"]["document_type"],
                "period": (d["document"]["period"] or {}).get("start"), "gross_pence": d["totals"]["gross_pence"],
                "lines": sorted((c["quantity"].rstrip("0").rstrip("."), abs(c["net_pence"])) for c in d["charges"]),
                "reads": [(r["from"]["value"], r["to"]["value"], r["to"]["type"]) for r in d["meter_reads"]],
                "cancels": d["document"]["links"].get("cancels"), "replaces": d["document"]["links"].get("replaces"),
            }
        a, b = key(ai), key(tpl)
        cmp = {k: ("match" if a[k] == b[k] else {"ai": a[k], "template": b[k]}) for k in a}
    out["results"].append({"case": label, "seconds": secs, "flags_from_checks": flags,
                           "total": pence_to_str(ai["totals"]["gross_pence"]),
                           "comparison_with_fixed_rules": cmp, "ai_output": ai})
    print(label, secs, "s", flags, json.dumps(cmp)[:300] if cmp else "")
pdf.close()
R / "docs" / "ai_fallback_live_run.json".write_text(json.dumps(out, indent=2, default=str))
