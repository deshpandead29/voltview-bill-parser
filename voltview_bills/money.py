"""Money, quantity and date helpers.

Money is stored as integer pence. Rates and quantities are stored as decimal
strings exactly as printed, so nothing is lost to floating point.
"""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal


def to_pence(text: str | None) -> int | None:
    """'£1,152.89 CR' -> -115289. 'CR' (credit) makes the value negative."""
    if text is None:
        return None
    t = text.strip()
    negative = t.endswith("CR") or t.startswith("-")
    t = t.replace("CR", "").replace("£", "").replace(",", "").replace("-", "").strip()
    if not t:
        return None
    pence = int((Decimal(t) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return -pence if negative else pence


def dec(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def rate_times_qty_pence(rate: str, qty: str) -> int:
    """Supplier-style rounding: rate x quantity, rounded half up to the penny."""
    value = dec(rate) * dec(qty) * 100
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def pence_to_str(p: int | None) -> str:
    if p is None:
        return ""
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}£{p // 100:,}.{p % 100:02d}"


def parse_uk_date(text: str) -> date:
    """'01/03/2025' or '01 March 2025' -> date."""
    text = " ".join(text.split())
    text = re.sub(r"\bSept\b", "Sep", text, flags=re.I)   # "15 Sept 2026" is common on UK bills
    for fmt in ("%d/%m/%Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date: {text!r}")


def iso(d: date | None) -> str | None:
    return d.isoformat() if d else None
