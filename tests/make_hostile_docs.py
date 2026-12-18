"""Builds awkward test documents from the sample bills, to prove the parser
fails loudly instead of returning wrong numbers. All suppliers and customers
in the synthetic files are fictional and marked TEST DOCUMENT.

    python tests/make_hostile_docs.py samples tests/hostile
"""
import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def synthetic(path, lines):
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for line in lines:
        if line == "<page>":
            c.showPage()
            y = 800
            continue
        c.setFont("Helvetica-Bold" if line.isupper() else "Helvetica", 10)
        c.drawString(40, y, line)
        y -= 16
    c.save()


def main(samples, out):
    samples, out = Path(samples), Path(out)
    out.mkdir(parents=True, exist_ok=True)

    # 1. Same bill twice under a different name
    shutil.copy(samples / "2025-06-01_20010472007.pdf", out / "June water bill (copy).pdf")

    # 2. A bill with its detail page missing
    r = PdfReader(samples / "2026-08-01_20010472022.pdf")
    w = PdfWriter()
    for p in r.pages[:3]:
        w.add_page(p)
    w.write(out / "2026-08 bill missing page 4.pdf")

    # 3. Password-protected copy
    r = PdfReader(samples / "2026-09-01_20010472023.pdf")
    w = PdfWriter()
    for p in r.pages:
        w.add_page(p)
    w.encrypt("cloudberry")
    w.write(out / "2026-09 bill password protected.pdf")

    # 4. Scanned copy: every page turned into an image, no text layer
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "80", "-png", str(samples / "2026-01-01_20010472014.pdf"),
                        f"{tmp}/p"], check=True)
        imgs = [Image.open(p).convert("RGB") for p in sorted(Path(tmp).glob("p*.png"))]
        imgs[0].save(out / "2026-01 bill scanned.pdf", save_all=True, append_images=imgs[1:])

    # 5. Another water retailer's layout, with two meters and a surface water charge
    synthetic(out / "Heron Water bill (other site).pdf", [
        "TEST DOCUMENT - FICTIONAL SUPPLIER",
        "HERON WATER BUSINESS SERVICES",
        "Invoice HW-558201    Invoice date 05/11/2026    Customer ref CB-0091",
        "Cloudberry Hospitality Ltd, Unit 4 Fennel Yard, Merrowvale ZZ4 9PL",
        "Charges for 01/10/2026 to 31/10/2026",
        "Meter     Previous read      Current read      Usage m3",
        "HW1102    5120 (A) 01/10/2026    5301 (A) 01/11/2026    181",
        "HW1103    880 (E) 01/10/2026     912 (E) 01/11/2026     32",
        "Description                       Qty      Rate        Amount",
        "Water supply                      213 m3   £2.9100     £619.83",
        "Sewerage (90% return)             191.7 m3 £1.9800     £379.57",
        "Surface water drainage (area)     31 days  £0.4120     £12.77",
        "Standing charge                   31 days  £0.3500     £10.85",
        "Total excluding VAT   £1,023.02     VAT £0.00     Total £1,023.02",
        "Amount to pay by 20/11/2026: £1,023.02",
    ])

    # 6. A statement of account, not a bill
    synthetic(out / "Unicorn statement of account.pdf", [
        "TEST DOCUMENT",
        "STATEMENT OF ACCOUNT",
        "Account 7042861   Cloudberry Hospitality Limited",
        "01/11/2026  Invoice 20010472026   1,278.72",
        "15/11/2026  Payment received     -1,329.62",
        "Balance carried forward            1,278.72",
    ])

    # 7. An electricity bill
    synthetic(out / "Electricity bill November.pdf", [
        "TEST DOCUMENT - FICTIONAL SUPPLIER",
        "BRIGHTLINE ENERGY BUSINESS",
        "Electricity invoice E-99120   Period 01/11/2026 - 30/11/2026",
        "Day units 4,120 kWh @ 24.10p    £992.92",
        "Night units 1,880 kWh @ 15.20p  £285.76",
        "Standing charge 30 days @ 95.00p £28.50",
        "Climate Change Levy  6,000 kWh @ 0.775p  £46.50",
        "Total inc VAT £1,624.42",
    ])

    # 8. Not a PDF at all
    (out / "photo of bill.pdf").write_bytes(b"\xff\xd8\xff\xe0 this is really a JPEG")
    print("Wrote", len(list(out.iterdir())), "test documents to", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
