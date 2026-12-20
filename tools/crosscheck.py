"""Second-opinion check: re-reads the key fields of every PDF with a different
library (pypdf, not pdfplumber) and simple patterns, then compares them with
the parser's output. Any difference is printed.

    python tools/crosscheck.py samples outputs/batch.json
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from pypdf import PdfReader


def money(s):
    v = round(float(s.replace("£", "").replace(",", "").replace("CR", "").strip()) * 100)
    return -v if "CR" in s else v


def read(path):
    r = PdfReader(str(path))
    p1 = r.pages[0].extract_text() or ""
    p4 = r.pages[3].extract_text() if len(r.pages) > 3 else ""
    flat = re.sub(r"\s+", " ", p1)
    num = re.search(r"(?:Bill number|Credit note) ?(\d{11})", flat)
    issue = re.search(r"Tax Point ?(\d{1,2} \w+ \d{4})", flat)
    total = re.search(r"Total charge ?(£[\d,]+\.\d{2}(?: CR)?)", flat)
    period = re.search(r"For the period (\d{1,2} \w+ \d{4})", flat)
    reads = re.findall(r"(\d+) [EV] \d\d/\d\d/\d{4} (\d+) [EV] \d\d/\d\d/\d{4} (-?\d+)", re.sub(r"\s+", " ", p4))
    iso = lambda s: datetime.strptime(s, "%d %B %Y").date().isoformat() if s else None
    return {
        "document_number": num and num.group(1),
        "issue_date": iso(issue and issue.group(1)),
        "gross_pence": money(total.group(1)) if total else None,
        "period_start": iso(period and period.group(1)),
        "usage_m3": sum(int(x[2]) for x in reads),
    }


def main(samples, batch_path):
    docs = {d["source"]["filename"]: d for d in json.load(open(batch_path))["documents"]}
    problems, compared = [], 0
    for pdf in sorted(Path(samples).glob("*.pdf")):
        mine = docs[pdf.name]
        other = read(pdf)
        ours = {
            "document_number": mine["document"]["document_number"],
            "issue_date": mine["document"]["issue_date"],
            "gross_pence": mine["totals"]["gross_pence"],
            "period_start": mine["document"]["period"]["start"],
            "usage_m3": sum(int(r["consumption_m3"]) for r in mine["meter_reads"]),
        }
        for k, v in other.items():
            compared += 1
            if v != ours[k]:
                problems.append(f"{pdf.name} {k}: parser {ours[k]!r}, second read {v!r}")
    print(f"{len(docs)} documents, {compared} fields compared, {len(problems)} differences")
    for p in problems:
        print("  ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
