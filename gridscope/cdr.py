"""Consumer Data Right (CDR) energy plans -> GridScope plans.

Australian retailers publish every generally available plan through the CDR
product reference data APIs (``GET /energy/plans/{planId}``, the data behind
Energy Made Easy). A plan detail carries an ``electricityContract`` with:

  tariffPeriod[]      seasonal periods (startDate/endDate as mm-dd) holding a
                      dailySupplyCharge and one rate block: singleRate,
                      timeOfUseRates (PEAK / SHOULDER / SHOULDER1 / SHOULDER2 /
                      OFF_PEAK windows by day and ISO time) or demandCharges
  solarFeedInTariff[] singleTariff or timeVaryingTariffs
  controlledLoad[]    singleRate (with its own dailySupplyCharge) or TOU

All prices are strings, exclusive of GST, which matches GridScope's tariff model.

GridScope bills one peak window, one shoulder window and a weekend rule, so a
plan's hour-by-hour tier map for the week is built first and the closest
windows are fitted to it; how many of the 168 weekly hours differ is reported.
Anything else approximated (several seasons, stepped blocks, banded supply,
discounts, monthly demand) is listed in the plan's ``notes`` rather than
dropped silently.

Mirrored in assets/analysis.js (cdrToPlan / parsePlansPayload).
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
WEEKDAYS = DAYS[:5]
TIER_OF_TYPE = {
    "PEAK": "peak",
    "SHOULDER": "shoulder",
    "SHOULDER1": "shoulder",
    "SHOULDER2": "shoulder",
    "OFF_PEAK": "offpeak",
}
DAYS_PER_MONTH = 365.0 / 12.0
PERIOD_DAYS = {"P1D": 1.0, "P7D": 7.0, "P1W": 7.0, "P1M": DAYS_PER_MONTH, "P3M": 3 * DAYS_PER_MONTH, "P1Y": 365.0}


def _blocks(single: Mapping[str, Any], notes: list[str]) -> list[list[float | None]] | None:
    """Stepped single-rate prices as daily blocks, or None when not stepped."""
    priced = [
        rate for rate in single.get("rates") or []
        if isinstance(rate, dict) and _amount(rate.get("unitPrice")) is not None
    ]
    if len(priced) < 2:
        return None
    period = str(single.get("period") or "P1D").upper()
    days = PERIOD_DAYS.get(period)
    if days is None:
        notes.append(f"Stepped rate period {period} not recognised; treated as daily.")
        days = 1.0
    elif period != "P1D":
        notes.append(f"Stepped blocks are per {period}; converted to daily volumes.")
    blocks: list[list[float | None]] = []
    for rate in priced:
        volume = _amount(rate.get("volume"))
        blocks.append([None if volume is None else volume / days, _amount(rate.get("unitPrice"))])
    blocks[-1][0] = None
    shown = ", ".join(
        f"${price:.4f}" + ("" if volume is None else f" for the first {volume:g} kWh a day")
        for volume, price in blocks
    )
    notes.append(f"Usage is stepped ({shown}); billed in daily blocks per household.")
    return blocks


def looks_like_cdr(payload: Any) -> bool:
    """True for a CDR plan detail, a {"data": detail} response, or a list of them."""
    if isinstance(payload, list):
        return bool(payload) and all(looks_like_cdr(item) for item in payload)
    if not isinstance(payload, dict):
        return False
    if "data" in payload and isinstance(payload["data"], (dict, list)):
        data = payload["data"]
        if isinstance(data, dict) and isinstance(data.get("plans"), list):
            return looks_like_cdr(data["plans"])
        return looks_like_cdr(data)
    return "planId" in payload and ("electricityContract" in payload or "gasContract" in payload)


def cdr_details(payload: Any) -> list[dict[str, Any]]:
    """Every plan detail in a payload, unwrapping {"data": ...} envelopes."""
    if isinstance(payload, list):
        found: list[dict[str, Any]] = []
        for item in payload:
            found.extend(cdr_details(item))
        return found
    if isinstance(payload, dict) and "data" in payload:
        data = payload["data"]
        if isinstance(data, dict) and isinstance(data.get("plans"), list):
            return cdr_details(data["plans"])
        return cdr_details(data)
    return [payload] if isinstance(payload, dict) else []


def _amount(value: Any) -> float | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    if not re.match(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$", text):
        return None  # rejects "inf", "nan" and anything the browser engine rejects
    number = float(text)
    return number if math.isfinite(number) else None


def parse_time(value: Any) -> int | None:
    """Minutes after midnight from ISO times like 15:00, 1500, 15:00:00 or T15:00+10:00."""
    text = str(value or "").strip().upper()
    match = re.match(r"^T?(\d{2}):?(\d{2})(?::?(\d{2}))?", text)
    if not match:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours > 24 or minutes > 59:
        return None
    total = hours * 60 + minutes
    # "23:59" (or 23:59:59) is how a window that runs to midnight is written.
    if total >= 23 * 60 + 59:
        return 24 * 60
    return min(total, 24 * 60)


def _window_contains(start: int | None, end: int | None, minute: int) -> bool:
    start = 0 if start is None else start
    end = 24 * 60 if end is None else end
    if start == end:
        return True
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end  # wraps past midnight


def _first_rate(rates: Any, notes: list[str], label: str) -> float | None:
    if not isinstance(rates, list) or not rates:
        return None
    priced = [rate for rate in rates if isinstance(rate, dict) and _amount(rate.get("unitPrice")) is not None]
    if not priced:
        return None
    if len(priced) > 1:
        blocks = ", ".join(
            f"${_amount(rate.get('unitPrice')):.4f}" + (f" for {rate['volume']} kWh" if rate.get("volume") else "")
            for rate in priced
        )
        notes.append(f"{label} is stepped ({blocks}); billed at the first block's rate.")
    return _amount(priced[0].get("unitPrice"))


def _week_map(time_of_use_rates: list[dict[str, Any]], notes: list[str]) -> list[list[str]]:
    """Tier for each [day][hour], judged at the start of the hour."""
    week = [["offpeak"] * 24 for _ in DAYS]
    covered = [[False] * 24 for _ in DAYS]
    for entry in time_of_use_rates:
        tier = TIER_OF_TYPE.get(str(entry.get("type") or "").upper())
        if tier is None:
            continue
        for window in entry.get("timeOfUse") or []:
            days = [str(day).upper() for day in (window.get("days") or [])]
            start = parse_time(window.get("startTime"))
            end = parse_time(window.get("endTime"))
            for d, day in enumerate(DAYS):
                if day not in days:
                    continue
                for hour in range(24):
                    if _window_contains(start, end, hour * 60):
                        week[d][hour] = tier
                        covered[d][hour] = True
    uncovered = sum(1 for d in range(7) for h in range(24) if not covered[d][h])
    if uncovered:
        notes.append(f"{uncovered} weekly hours have no time-of-use window; treated as off-peak.")
    return week


def _model_tier(day: int, hour: int, windows: Mapping[str, Any]) -> str:
    if day >= 5 and windows["weekend_tier"] == "no_peak":
        in_window = (
            windows["peak_start"] <= hour < windows["peak_end"]
            or windows["shoulder_start"] <= hour < windows["shoulder_end"]
        )
        return "shoulder" if in_window else "offpeak"
    if day >= 5 and windows["weekend_tier"] != "weekday":
        return str(windows["weekend_tier"])
    if windows["peak_start"] <= hour < windows["peak_end"]:
        return "peak"
    if windows["shoulder_start"] <= hour < windows["shoulder_end"]:
        return "shoulder"
    return "offpeak"


def fit_windows(week: list[list[str]]) -> tuple[dict[str, Any], int]:
    """GridScope windows closest to a weekly tier map, and how many hours differ."""
    def span(tier: str) -> tuple[int, int]:
        hours = sorted({h for d in range(5) for h in range(24) if week[d][h] == tier})
        return (hours[0], hours[-1] + 1) if hours else (0, 0)

    peak_start, peak_end = span("peak")
    shoulder_start, shoulder_end = span("shoulder")
    best: tuple[int, dict[str, Any]] | None = None
    for weekend in ("offpeak", "weekday", "no_peak", "shoulder", "peak"):
        windows = {
            "peak_start": peak_start,
            "peak_end": peak_end,
            "shoulder_start": shoulder_start,
            "shoulder_end": shoulder_end,
            "weekend_tier": weekend,
        }
        misses = sum(1 for d in range(7) for h in range(24) if _model_tier(d, h, windows) != week[d][h])
        if best is None or misses < best[0]:
            best = (misses, windows)
    assert best is not None
    return best[1], best[0]


def _weighted_rate(entries: list[dict[str, Any]], tier: str, week: list[list[str]], notes: list[str]) -> float | None:
    """One rate for a tier; shoulder rates that differ are averaged by weekly hours."""
    priced: list[tuple[float, int]] = []
    for entry in entries:
        if TIER_OF_TYPE.get(str(entry.get("type") or "").upper()) != tier:
            continue
        rate = _first_rate(entry.get("rates"), notes, f"{entry.get('displayName') or entry.get('type')} rate")
        if rate is None:
            continue
        hours = 0
        for window in entry.get("timeOfUse") or []:
            days = [str(day).upper() for day in (window.get("days") or [])]
            start = parse_time(window.get("startTime"))
            end = parse_time(window.get("endTime"))
            hours += sum(
                1 for day in DAYS if day in days for h in range(24) if _window_contains(start, end, h * 60)
            )
        priced.append((rate, max(hours, 1)))
    if not priced:
        return None
    if len({rate for rate, _ in priced}) > 1:
        total = sum(hours for _, hours in priced)
        averaged = sum(rate * hours for rate, hours in priced) / total
        notes.append(f"{tier.title()} rates differ by window; averaged by weekly hours (${averaged:.4f}).")
        return averaged
    return priced[0][0]


def _feed_in(tariffs: Any, notes: list[str]) -> float | None:
    if not isinstance(tariffs, list) or not tariffs:
        return None
    ranked = sorted(
        (t for t in tariffs if isinstance(t, dict)),
        key=lambda t: (
            str(t.get("scheme") or "").upper() == "PREMIUM",  # legacy schemes last
            str(t.get("payerType") or "").upper() != "RETAILER",
        ),
    )
    if not ranked:
        return None
    chosen = ranked[0]
    if str(chosen.get("tariffUType") or "") == "timeVaryingTariffs" or (
        not chosen.get("singleTariff") and chosen.get("timeVaryingTariffs")
    ):
        varying = [v for v in chosen.get("timeVaryingTariffs") or [] if isinstance(v, dict)]
        for entry in varying:
            for window in entry.get("timeVariations") or []:
                days = [str(day).upper() for day in (window.get("days") or DAYS)]
                if "MON" in days and _window_contains(
                    parse_time(window.get("startTime")), parse_time(window.get("endTime")), 12 * 60
                ):
                    rate = _first_rate(entry.get("rates"), notes, "Feed-in")
                    notes.append("Feed-in varies by time; using the rate at midday on weekdays, when solar exports.")
                    return rate
        if varying:
            notes.append("Feed-in varies by time; no window covers midday, using the first rate.")
            return _first_rate(varying[0].get("rates"), notes, "Feed-in")
        return None
    return _first_rate((chosen.get("singleTariff") or {}).get("rates"), notes, "Feed-in")


def _controlled_load(entries: Any, notes: list[str]) -> tuple[float | None, float | None]:
    if not isinstance(entries, list) or not entries:
        return None, None
    entry = entries[0]
    if len(entries) > 1:
        notes.append(f"{len(entries)} controlled-load tariffs; using '{entry.get('displayName') or 'the first'}'.")
    single = entry.get("singleRate")
    if isinstance(single, dict) and single:
        return _first_rate(single.get("rates"), notes, "Controlled load"), _amount(single.get("dailySupplyCharge"))
    tou = [t for t in entry.get("timeOfUseRates") or [] if isinstance(t, dict)]
    if tou:
        offpeak = next((t for t in tou if str(t.get("type") or "").upper() == "OFF_PEAK"), tou[0])
        notes.append("Controlled load has time-of-use rates; using its off-peak rate.")
        return _first_rate(offpeak.get("rates"), notes, "Controlled load"), _amount(offpeak.get("dailySupplyCharge"))
    return None, None


def _demand(periods: list[dict[str, Any]], notes: list[str]) -> dict[str, float] | None:
    for period in periods:
        for charge in period.get("demandCharges") or []:
            if not isinstance(charge, dict):
                continue
            amount = _amount(charge.get("amount"))
            if amount is None:
                continue
            unit = str(charge.get("measureUnit") or "KW").upper()
            if unit not in ("KW", "KVA"):
                notes.append(f"Demand charge measured in {unit} is not supported; ignored.")
                continue
            if unit == "KVA":
                notes.append("Demand charge is per kVA; treated as per kW (power factor 1).")
            per = str(charge.get("chargePeriod") or "DAY").upper()
            rate = amount
            if per == "MONTH":
                rate = amount / DAYS_PER_MONTH
                notes.append("Demand charge is per month; converted to a daily rate.")
            elif per != "DAY":
                notes.append(f"Demand charge period {per} treated as per day.")
            if str(charge.get("measurementPeriod") or "MONTH").upper() != "MONTH":
                notes.append("Demand is measured over a different period; billed on each month's peak.")
            days = {str(day).upper() for day in (charge.get("days") or WEEKDAYS)}
            if days & {"SAT", "SUN"}:
                notes.append("Demand window includes weekends; GridScope bills weekday demand only.")
            start = parse_time(charge.get("startTime"))
            end = parse_time(charge.get("endTime"))
            start_hour = 0 if start is None else start // 60
            end_hour = 24 if end is None else -(-end // 60)
            if end_hour <= start_hour:
                notes.append("Demand window wraps midnight; using the default 15-21 window.")
                start_hour, end_hour = 15, 21
            return {"demand_rate": rate, "demand_start": float(start_hour), "demand_end": float(end_hour)}
    return None


def cdr_to_plan(detail: Mapping[str, Any]) -> dict[str, Any]:
    """Convert one CDR plan detail to a GridScope plan dict (rates ex GST) with notes."""
    notes: list[str] = []
    brand = str(detail.get("brandName") or detail.get("brand") or "").strip()
    display = str(detail.get("displayName") or detail.get("planId") or "Plan").strip()
    name = f"{brand} · {display}" if brand else display
    contract = detail.get("electricityContract")
    if not isinstance(contract, dict):
        raise ValueError(f"{name}: no electricity contract (gas-only plan or a summary without details).")
    periods = [p for p in contract.get("tariffPeriod") or [] if isinstance(p, dict)]
    if not periods:
        raise ValueError(f"{name}: the electricity contract has no tariff periods.")

    season_key = (periods[0].get("startDate"), periods[0].get("endDate"))
    season = [p for p in periods if (p.get("startDate"), p.get("endDate")) == season_key]
    others = len({(p.get("startDate"), p.get("endDate")) for p in periods}) - 1
    if others:
        notes.append(
            f"Has {others + 1} seasonal tariff periods; using {periods[0].get('displayName') or 'the first'}"
            f" ({season_key[0] or '01-01'} to {season_key[1] or '12-31'}) all year."
        )

    plan: dict[str, Any] = {"name": name, "source": "cdr", "plan_id": detail.get("planId")}
    supply = None
    for period in season:
        if str(period.get("dailySupplyChargeType") or "").upper() == "BAND":
            bands = period.get("bandedDailySupplyCharges") or []
            if bands:
                supply = _amount(bands[0].get("unitPrice"))
                notes.append("Daily supply is banded; using the first band.")
        elif supply is None:
            supply = _amount(period.get("dailySupplyCharge"))
    plan["daily_supply"] = supply if supply is not None else 0.0
    if supply is None:
        notes.append("No daily supply charge listed; using 0.")

    energy = next(
        (p for p in season if str(p.get("rateBlockUType") or "") in ("singleRate", "timeOfUseRates")
         or p.get("singleRate") or p.get("timeOfUseRates")),
        None,
    )
    if energy is None:
        raise ValueError(f"{name}: no energy rates (singleRate or timeOfUseRates) in the tariff period.")
    tou_entries = [t for t in energy.get("timeOfUseRates") or [] if isinstance(t, dict)]
    if str(energy.get("rateBlockUType") or "") == "timeOfUseRates" or (tou_entries and not energy.get("singleRate")):
        week = _week_map(tou_entries, notes)
        windows, misses = fit_windows(week)
        if misses:
            notes.append(f"{misses} of 168 weekly hours differ from this plan's exact time-of-use windows.")
        peak = _weighted_rate(tou_entries, "peak", week, notes)
        offpeak = _weighted_rate(tou_entries, "offpeak", week, notes)
        shoulder = _weighted_rate(tou_entries, "shoulder", week, notes)
        if peak is None and offpeak is None and shoulder is None:
            raise ValueError(f"{name}: time-of-use rates carry no prices.")
        fallback = next(rate for rate in (offpeak, shoulder, peak) if rate is not None)
        plan.update(
            peak=peak if peak is not None else fallback,
            shoulder=shoulder if shoulder is not None else (offpeak if offpeak is not None else fallback),
            offpeak=offpeak if offpeak is not None else fallback,
            **windows,
        )
    else:
        single = energy.get("singleRate") or {}
        blocks = _blocks(single, notes)
        if blocks:
            plan["blocks"] = blocks
        rate = blocks[0][1] if blocks else _first_rate(single.get("rates"), notes, "Usage rate")
        if rate is None:
            rate = _amount(single.get("generalUnitPrice"))
        if rate is None:
            raise ValueError(f"{name}: the single rate carries no price.")
        plan.update(peak=rate, shoulder=rate, offpeak=rate)

    feed_in = _feed_in(contract.get("solarFeedInTariff"), notes)
    plan["export_credit"] = feed_in if feed_in is not None else 0.0
    demand = _demand(season, notes)
    if demand:
        plan.update(demand)
    controlled_rate, controlled_supply = _controlled_load(contract.get("controlledLoad"), notes)
    if controlled_rate is not None:
        plan["controlled_load"] = controlled_rate
    if controlled_supply is not None:
        plan["controlled_supply"] = controlled_supply
    if contract.get("discounts"):
        notes.append(f"{len(contract['discounts'])} discount(s) not applied (often conditional, e.g. pay on time).")
    if contract.get("fees") or detail.get("meteringCharges"):
        notes.append("Fees and metering charges are not included.")
    plan["notes"] = notes
    return plan
