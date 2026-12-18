"""Command line: parse a folder of bills.

    python -m voltview_bills.cli INPUT_FOLDER OUTPUT_FOLDER [--columns config/columns_cloudberry.json] [--no-ai]
"""
import argparse
import json
import os
from pathlib import Path

from .pipeline import parse_batch, sort_key


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--columns", default=None, help="Column mapping for the Bills tab")
    ap.add_argument("--no-ai", action="store_true", help="Never send anything to the AI fallback")
    args = ap.parse_args()

    files = sorted(p for p in Path(args.input).iterdir() if p.is_file() and not p.name.startswith("."))
    batch = parse_batch([(p.name, p.read_bytes()) for p in files], use_ai=False if args.no_ai else None)
    batch["documents"].sort(key=sort_key)

    out = Path(args.output)
    (out / "json").mkdir(parents=True, exist_ok=True)
    for doc in batch["documents"]:
        stem = Path(doc["source"]["filename"]).stem
        (out / "json" / f"{stem}.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False))
    (out / "batch.json").write_text(json.dumps(batch, indent=2, ensure_ascii=False))

    from .export_xlsx import write_workbook
    xlsx = out / "Cloudberry water bills.xlsx"
    write_workbook(batch, xlsx, args.columns)

    s = batch["summary"]
    print(f"{s['documents_received']} documents: {s['bills_counted']} bills counted, "
          f"{s['cancelled_bills']} cancelled, {s['credit_notes']} credit notes, "
          f"{s['duplicates_ignored']} duplicates ignored, {s['needs_review']} need review")
    for i in batch["insights"]:
        print(" *", i["title"])
    print("Wrote", xlsx)


if __name__ == "__main__":
    main()
