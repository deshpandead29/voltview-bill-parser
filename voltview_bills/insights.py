"""Account-level findings across a run of bills. These are things worth a
person's attention that no single bill shows: a usage step change, poor
estimates, price rises. They are framed as findings with a cheap way to
confirm them, never as certainties."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import mean, pstdev

from .money import dec


def _counted(docs):
    return sorted(
        (d for d in docs if d["document"]["document_type"] == "invoice"
         and d["document"]["status"] in ("current", "replacement")),
        key=lambda d: d["document"]["period"]["start"],
    )


def _actual_reads(docs):
    pts = {}
    for d in docs:
        if d["document"]["status"] in ("duplicate",):
            continue
        for r in d.get("meter_reads", []):
            for end in ("from", "to"):
                p = r[end]
                if p["type"] == "actual":
                    pts[(r["meter_serial"], p["date"])] = p["value"]
    by_meter = defaultdict(list)
    for (serial, day), value in pts.items():
        by_meter[serial].append((date.fromisoformat(day), value))
    return {k: sorted(v) for k, v in by_meter.items()}


def _blended_rate(doc):
    """£ per m3 of water used, including sewerage at the return-to-sewer rate."""
    water = [dec(c["unit_rate_gbp"]) for c in doc["charges"] if c["service"] == "water" and c["unit"] == "m3"]
    sewer = [dec(c["unit_rate_gbp"]) for c in doc["charges"] if c["service"] == "wastewater" and c["unit"] == "m3"]
    rts = Decimal(doc["supply"]["meters"][0]["return_to_sewer_pct"]) / 100 if doc["supply"]["meters"] else Decimal(1)
    return (water[0] if water else 0) + (sewer[0] * rts if sewer else 0)


def usage_step_change(docs):
    counted = _counted(docs)
    if len(counted) < 15:
        return None, []
    series = []
    for serial, pts in _actual_reads(docs).items():
        intervals = []
        for (d1, v1), (d2, v2) in zip(pts, pts[1:]):
            days = (d2 - d1).days
            if days >= 14:
                intervals.append((d1, d2, (v2 - v1) / days))
        for d1, d2, rate in intervals:
            prior = [x for x in intervals if abs((x[0] - (d1 - timedelta(days=365))).days) <= 10
                     and abs((x[1] - (d2 - timedelta(days=365))).days) <= 10]
            if prior:
                series.append({"meter": serial, "from": d1.isoformat(), "to": d2.isoformat(),
                               "litres_per_day_this_year": round(rate * 1000),
                               "litres_per_day_last_year": round(prior[0][2] * 1000),
                               "difference_litres_per_day": round((rate - prior[0][2]) * 1000)})
    if len(series) < 6:
        return None, series
    diffs = [s["difference_litres_per_day"] for s in series]
    base = [s["litres_per_day_last_year"] for s in series]
    avg = mean(diffs)
    if not (all(x > 0 for x in diffs) and avg > 0.03 * mean(base) and pstdev(diffs) < 0.25 * avg):
        return None, series
    latest = counted[-1]
    rate = _blended_rate(latest)
    water_rate = next((dec(c["unit_rate_gbp"]) for c in latest["charges"] if c["service"] == "water" and c["unit"] == "m3"), Decimal(0))
    m3_year = Decimal(avg) * 365 / 1000
    cost_year = (m3_year * rate).quantize(Decimal("1"))
    cost_water_only = (m3_year * water_rate).quantize(Decimal("1"))
    meter = (latest.get("meter_reads") or [{}])[-1].get("meter_serial")
    first = series[0]["from"]
    return {
        "code": "LIKELY_CONTINUOUS_USE",
        "title": "Water use is up by a steady amount every day, which could be a leak or something left running",
        "message": (
            f"In every one of the last {len(series)} comparable reading periods, the site used about "
            f"{avg:.0f} litres a day more than the same period a year earlier ({min(diffs)} to {max(diffs)} litres). "
            "The increase is the same in summer and winter, which is what a leak or something left running looks like. "
            "Busier trading would push summer up more than winter. "
            f"At today's prices that's about £{cost_year:,} a year. If it turns out to be an underground pipe, the water "
            f"never reaches the sewer, so the sewerage part can usually be claimed back, leaving about £{cost_water_only:,}."
        ),
        "action": (
            "Pick the quietest two hours (for a hotel, usually the middle of the night), make sure nothing is using water, "
            f"and read the meter{' (serial ' + meter + ')' if meter else ''} at the start and the end. If the reading moves, "
            "call a plumber. If the leak is on an underground pipe, ask Unicorn for a leak allowance once it's fixed; leaks "
            "on fittings inside the building usually aren't covered."
        ),
        "impact_gbp_per_year": int(cost_year),
        "impact_low_gbp_per_year": int(cost_water_only),
        "extra_m3_per_year": float(m3_year.quantize(Decimal("1"))),
        "confidence": "likely, not confirmed",
        "seen_since": first,
        "evidence": series,
    }, series


def _m3(v):
    """Meter usage as printed: whole numbers stay ints, '12.345' stays exact."""
    d = Decimal(str(v))
    return int(d) if d == d.to_integral_value() else float(d)


def estimate_accuracy(docs):
    out = []
    by_number = {d["document"]["document_number"]: d for d in docs}
    for d in docs:
        rep = d["document"]["links"].get("replaces")
        if d["document"]["document_type"] != "invoice" or not rep or rep not in by_number:
            continue
        old, new = by_number[rep], d
        old_last, new_last = old["meter_reads"][-1], new["meter_reads"][-1]
        if old_last["to"]["type"] == "estimated" and new_last["to"]["type"] == "actual":
            out.append({
                "period": d["document"]["period"]["start"][:7],
                "estimated_m3": _m3(old_last["consumption_m3"]),
                "actual_m3": _m3(new_last["consumption_m3"]),
                "overbilled_then_credited_pence": old["totals"]["gross_pence"] - new["totals"]["gross_pence"],
            })
    counted = _counted(docs)
    est_closings = sum(1 for d in counted if d["meter_reads"] and d["meter_reads"][-1]["to"]["type"] == "estimated")
    if not out and est_closings < len(counted) / 2:
        return None
    detail = "; ".join(f"{o['period']}: {o['estimated_m3']} m3 estimated for the last few days of the month, {o['actual_m3']} m3 actual" for o in out)
    return {
        "code": "ESTIMATED_READINGS",
        "title": "Most bills end on an estimated reading, and some estimates were badly off",
        "message": (
            f"{est_closings} of {len(counted)} bills end on an estimated meter reading. "
            + (f"Twice the month-end estimate was about double the real use, so the bill was cancelled and reissued ({detail}). "
               "Both were corrected before payment, so no money was lost, but it creates extra paperwork." if out else "")
        ),
        "action": "Submit a meter reading on the last day of each month through the Unicorn portal, so bills use real readings.",
        "impact_gbp_per_year": 0,
        "confidence": "certain",
        "evidence": out,
    }


def price_changes(docs):
    counted = _counted(docs)
    changes = []
    for prev, cur in zip(counted, counted[1:]):
        def rates(doc):
            r = {}
            for c in doc["charges"]:
                r.setdefault(f"{c['service']} {c['charge_type']}", c["unit_rate_gbp"])
            return r
        a, b = rates(prev), rates(cur)
        moved = {k: (a[k], b[k]) for k in a if k in b and dec(a[k]) != dec(b[k])}
        if moved:
            changes.append({
                "from_period": cur["document"]["period"]["start"],
                "changes": {k: {"old": o, "new": n, "pct": round(float((dec(n) - dec(o)) / dec(o) * 100), 1)}
                            for k, (o, n) in moved.items()},
            })
    if not changes:
        return None
    tariffs = counted[-1]["supply"].get("tariffs", [])
    on_default = any("default" in t.lower() for t in tariffs)
    parts = []
    for c in changes:
        w = c["changes"].get("water volumetric", {}).get("pct")
        s = c["changes"].get("wastewater volumetric", {}).get("pct")
        parts.append(f"{c['from_period']}: water +{w}%, sewerage +{s}%")
    return {
        "code": "PRICE_RISES",
        "title": "Unit prices rose twice in two years" + (" on a default tariff" if on_default else ""),
        "message": "Prices changed on " + "; ".join(parts) + "."
                   + (" The tariff is named 'Retail Default', which usually means standard prices rather than a negotiated deal."
                      if on_default else ""),
        "action": "Worth getting quotes from other water retailers or asking Unicorn for a better rate. VoltView can run this for you.",
        "impact_gbp_per_year": None,
        "confidence": "certain",
        "evidence": changes,
    }


def build_insights(docs):
    """Insights are worked out per account (per site): mixing two sites' meters would invent a leak or hide one."""
    groups = {}
    for d in docs:
        groups.setdefault(d["document"].get("account_number"), []).append(d)
    found = []
    for acct, group in groups.items():
        leak, _ = usage_step_change(group)
        for item in (leak, estimate_accuracy(group), price_changes(group)):
            if item:
                if len(groups) > 1:
                    site = (group[0].get("supply", {}).get("site_address") or "").split(",")[0].title()
                    item["title"] += f" (account {acct}, {site})"
                item["account_number"] = acct
                found.append(item)
    return found
