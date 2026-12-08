"""GridScope analysis engine (source of truth).

Formulas mirrored in assets/analysis.js for the browser upload UI.
Keep both copies aligned when changing parse rules or math.

  * Untiered split: peak 0.44 / shoulder 0.34 / off-peak 0.22 of supplied total
  * NEM12 interval files (gridscope/nem12.py): hourly rows, import tiered by the
    TOU windows below (tier_source "interval"), export as solar
  * consumed = peak + shoulder + off-peak
  * grid = supplied grid else max(0, consumed - solar)
  * anomalies are scored on household-day totals (intervals summed per day):
      baseline window = that household's days within +/- 15 days (whole history
        when the window holds < 7 days)
      household with >= 4 days, window >= 7 days and MAD > 0:
        modified z = 0.6745 * (x - window median) / window MAD, flag |z| >= 3.5 ("mad")
      household with >= 4 days otherwise: ratio to the window median ("ratio")
      otherwise: ratio to the median of every household-day (baseline "global")
      ratio rule: high_spike if x >= 1.5 * baseline; low_dip if x <= 0.5 * baseline
  * recommendations: peak share >= 35%; solar export share >= 10%; plan switch
    when a named plan beats the current tariff; spend review
    Each rec has saving_aud; sort descending
  * battery what-if: per household, rows in time order; charge from export up to
    capacity, deliver soc * efficiency into import (peak, then shoulder, then
    off-peak); saving = bill(before) - bill(after); annual = saving * 365 / days
  * energy = peak*peak_rate + shoulder*shoulder_rate + offpeak*offpeak_rate
  * export = solar * export_credit
  * ex_gst = energy + daily_supply * household_days + demand - export
  * tariff bill (inc GST) = ex_gst * (1 + gst)
  * compare: delta_kwh = right.grid - left.grid; shared_days = |days ∩ days|
    join household+day when both sides have >1 household, else day
  * optional TOU: weekend off-peak; weekday 14-19 peak; 7-13 and 20-21 shoulder
    never retier rows whose tiers came from CSV peak/shoulder/offpeak columns
  * coverage: unique days vs first–last span; list missing days only when dense
  * totals peak_share / solar_share = 100 * peak|solar / consumed (else 0)
  * totals cost_per_kwh = tariff_bill / consumed (else None)
  * weekend_split: Sat/Sun vs rest; unique days, consumed kWh, GST-inclusive bills
  * data_quality: duplicate (household, day, hour) keys; negative peak/shoulder/offpeak/grid/solar;
    zero grid; estimated/substituted and missing NEM12 intervals
  * shift_peak: copy rows, move fraction * peak into off-peak; consumed unchanged
  * what_if_peak_shift: baseline vs shifted GST-inclusive bills and saving_aud
  * what_if_solar_self: fraction * solar * max(0, shoulder - export) * (1+gst); does not mutate rows
  * dedupe_rows: sum energy (+ bill when both present) for duplicate (household, day, hour) keys
  * groups kwh_per_household = grid / households (else None)
  * compare monthly_delta: shared month keys, delta_kwh = right.grid - left.grid
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

VERSION = "1.2.0"

DEFAULT_TARIFF: dict[str, Any] = {
    "peak": 0.40,
    "shoulder": 0.28,
    "offpeak": 0.18,
    "export_credit": 0.08,
    "daily_supply": 1.10,
    "gst": 0.10,
    # Demand tariffs bill the highest kW seen in a weekday window each month,
    # per day of the month. 0 = no demand component (most flat/TOU plans).
    "demand_rate": 0.0,
    "demand_start": 15.0,
    "demand_end": 21.0,
    # Time-of-use windows (weekday hours, [start, end)). Peak wins over
    # shoulder; anything else is off-peak. Weekends are off-peak by default
    # ("shoulder", "peak" or "weekday" to treat them like weekdays).
    "peak_start": 14.0,
    "peak_end": 20.0,
    "shoulder_start": 7.0,
    "shoulder_end": 22.0,
    "weekend_tier": "offpeak",
    # Controlled load (a separately metered circuit, usually off-peak hot
    # water): its own $/kWh and $/day. With no controlled-load rate the kWh is
    # billed at the off-peak rate.
    "controlled_supply": 0.0,
}

# Rate keys are clamped at >= 0; window keys are hours of the day.
DEMAND_WINDOW_KEYS = ("demand_start", "demand_end")
TOU_WINDOW_KEYS = ("peak_start", "peak_end", "shoulder_start", "shoulder_end")
# "no_peak": weekends follow the shoulder (and peak) hours as shoulder, else off-peak.
WEEKEND_TIERS = ("offpeak", "shoulder", "peak", "weekday", "no_peak")
# Rows whose tiers came from the time of each kWh, so a tariff's own windows
# can re-tier them.
TIME_TIERED = ("interval", "tou")

# Scope 2 (location-based) grid factors, kg CO2-e per kWh, from the Australian
# National Greenhouse Accounts Factors 2026 (DCCEEW), Table 1. The 2026 table
# does not list the NT Darwin-Katherine grid, so NT uses the 2025 edition's 0.56.
EMISSION_FACTORS: dict[str, float] = {
    "NSW": 0.60,
    "ACT": 0.60,
    "VIC": 0.74,
    "QLD": 0.65,
    "SA": 0.21,
    "WA": 0.45,
    "TAS": 0.21,
    "NT": 0.56,
    "AUS": 0.59,
}
EMISSION_SOURCE = "NGA Factors 2026 (DCCEEW), scope 2; NT from the 2025 edition"
DEFAULT_STATE = "NSW"

DEFAULT_EV: dict[str, float] = {
    "km_per_year": 12000.0,
    "kwh_per_100km": 17.0,
    "charger_kw": 7.2,
}
# Charging hours each EV mode is modelled at (tiered with the TOU windows).
EV_MODE_HOURS = {"overnight": 1, "solar": 12, "evening": 18}

DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        "name": "Flex Saver",
        "peak": 0.40,
        "shoulder": 0.28,
        "offpeak": 0.18,
        "export_credit": 0.08,
        "daily_supply": 1.10,
    },
    {
        "name": "Solar Plus",
        "peak": 0.38,
        "shoulder": 0.27,
        "offpeak": 0.17,
        "export_credit": 0.12,
        "daily_supply": 1.35,
    },
    {
        "name": "Flat Comfort",
        "peak": 0.32,
        "shoulder": 0.32,
        "offpeak": 0.32,
        "export_credit": 0.05,
        "daily_supply": 1.60,
    },
]

TIER_SPLIT = {"peak": 0.44, "shoulder": 0.34, "offpeak": 0.22}

HIGH_SPIKE_RATIO = 1.5
LOW_DIP_RATIO = 0.5
PEAK_SHARE_FLAG = 35.0
PEAK_SHARE_HIGH = 45.0
SOLAR_OFFSET_FLAG = 10.0
SOLAR_OFFSET_HIGH = 20.0
SPEND_HIGH = 8.0
SPEND_MEDIUM = 5.0
HOUSEHOLD_BASELINE_MIN_ROWS = 4
MAD_MIN_DAYS = 7
ANOMALY_WINDOW_DAYS = 15
MAD_Z_THRESHOLD = 3.5
MAD_SCALE = 0.6745
PLAN_SWITCH_HIGH = 0.10
PLAN_SWITCH_MEDIUM = 0.03

DEFAULT_BATTERY: dict[str, float] = {"capacity_kwh": 10.0, "efficiency": 0.90}

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TOU_WEEKEND = {"Sat", "Sun"}

DATE_CANDIDATES = ("day", "date", "reading_date", "timestamp", "meter_date")
HOUSEHOLD_CANDIDATES = (
    "household_id",
    "account_id",
    "site_id",
    "meter_id",
    "customer_id",
)
NEIGHBOURHOOD_CANDIDATES = (
    "neighbourhood",
    "neighborhood",
    "suburb",
    "area",
    "region",
)
PEAK_CANDIDATES = ("peak_kwh", "peak", "peak_usage_kwh")
SHOULDER_CANDIDATES = ("shoulder_kwh", "shoulder", "shoulder_usage_kwh")
OFFPEAK_CANDIDATES = ("offpeak_kwh", "off_peak_kwh", "offpeak", "off_peak")
SOLAR_CANDIDATES = ("solar_export_kwh", "solar_kwh", "export_kwh", "solar_export")
GRID_CANDIDATES = (
    "grid_import_kwh",
    "import_kwh",
    "grid_kwh",
    "usage_kwh",
    "consumption_kwh",
)
TOTAL_CANDIDATES = ("total_kwh", "consumed_kwh", "energy_kwh", "kwh")
CONTROLLED_CANDIDATES = ("controlled_load_kwh", "controlled_kwh", "cl_kwh", "controlled_load")
BILL_CANDIDATES = ("estimated_bill", "bill", "cost", "amount", "charge")
HOUR_CANDIDATES = ("hour", "interval_hour", "tod_hour", "hour_of_day")
TIME_CANDIDATES = ("time", "interval_time", "start_time", "read_time", "interval_start")


class GridScopeError(ValueError):
    """User-facing parse or analysis error."""


def normalise_key(value: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower())
    return text.strip("_")


def pick_column(headers: list[str], candidates: Iterable[str]) -> int:
    for candidate in candidates:
        try:
            return headers.index(candidate)
        except ValueError:
            continue
    return -1


def to_number(value: Any) -> float:
    cleaned = re.sub(r"[$,\s]", "", str(value or ""))
    if cleaned == "":
        return 0.0
    try:
        parsed = float(cleaned)
    except ValueError:
        return 0.0
    return parsed if parsed == parsed else 0.0  # NaN check


def optional_number(value: Any) -> float | None:
    # `value or ""` would turn a real 0 into "missing"; only None/"" are missing.
    cleaned = re.sub(r"[$,\s]", "", "" if value is None else str(value))
    if cleaned == "":
        return None
    try:
        parsed = float(cleaned)
    except ValueError:
        return None
    return parsed if parsed == parsed else None


def parse_hour_value(value: Any) -> int | None:
    """Hour of day from ``13``, ``13.0``, ``13:30``, ``13:30:00`` or ``1:30 pm``."""
    raw = str(value or "").strip().lower()
    if raw == "":
        return None
    match = re.match(r"^(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm)?$", raw)
    if match:
        hour = int(match.group(1))
        meridiem = match.group(3)
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        return hour if 0 <= hour <= 23 else None
    number = optional_number(raw)
    if number is None:
        return None
    return int(max(0, min(23, number)))


def _normalise_date_order(date_order: str | None) -> str:
    order = str(date_order or "dmy").strip().lower()
    if order not in ("dmy", "mdy", "auto"):
        return "dmy"
    return order


def parse_date_and_hour(
    value: Any, date_order: str = "dmy"
) -> tuple[date | None, int | None]:
    raw = str(value or "").strip()
    if not raw:
        return None, None

    hour: int | None = None
    iso = re.match(
        r"^(\d{4}-\d{2}-\d{2})(?:[T\s](\d{1,2})(?::(\d{2}))?(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?",
        raw,
    )
    if iso:
        try:
            parsed = date.fromisoformat(iso.group(1))
        except ValueError:
            parsed = None
        if iso.group(2) is not None:
            hour = max(0, min(23, int(iso.group(2))))
        return parsed, hour

    parts = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})(?:[T\s](\d{1,2}))?", raw)
    if parts:
        first = int(parts.group(1))
        second = int(parts.group(2))
        year_raw = parts.group(3)
        year = int(year_raw) + 2000 if len(year_raw) == 2 else int(year_raw)
        order = _normalise_date_order(date_order)
        if first > 12:
            day_n, month_n = first, second
        elif second > 12:
            day_n, month_n = second, first
        elif order == "mdy":
            month_n, day_n = first, second
        elif order == "auto":
            day_n, month_n = second, first
        else:
            day_n, month_n = first, second
        try:
            parsed = date(year, month_n, day_n)
        except ValueError:
            parsed = None
        if parts.group(4) is not None:
            hour = max(0, min(23, int(parts.group(4))))
        return parsed, hour

    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return stamp.date(), stamp.hour
    except ValueError:
        return None, None


def month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def weekday_name(value: date) -> str:
    return WEEKDAYS[value.weekday()]


def iso_day(value: date) -> str:
    return value.isoformat()


def coerce_tariff(tariff: Mapping[str, Any] | None = None) -> dict[str, float]:
    source = DEFAULT_TARIFF if tariff is None else tariff
    result: dict[str, float] = {}
    aliases = {
        "peak": ("peak", "peak_rate"),
        "shoulder": ("shoulder", "shoulder_rate"),
        "offpeak": ("offpeak", "off_peak", "offpeak_rate"),
        "export_credit": ("export_credit", "exportCredit", "export", "feed_in"),
        "daily_supply": ("daily_supply", "supply", "daily", "dailySupply"),
        "gst": ("gst", "gst_rate", "gstRate"),
        "demand_rate": ("demand_rate", "demandRate", "demand"),
        "demand_start": ("demand_start", "demandStart"),
        "demand_end": ("demand_end", "demandEnd"),
        "peak_start": ("peak_start", "peakStart"),
        "peak_end": ("peak_end", "peakEnd"),
        "shoulder_start": ("shoulder_start", "shoulderStart"),
        "shoulder_end": ("shoulder_end", "shoulderEnd"),
        "controlled_supply": ("controlled_supply", "controlledSupply"),
    }
    for key, names in aliases.items():
        raw = None
        for name in names:
            if name in source and source[name] is not None and source[name] != "":
                raw = source[name]
                break
        parsed = to_number(raw if raw is not None else DEFAULT_TARIFF[key])
        if raw is None:
            parsed = DEFAULT_TARIFF[key]
        if key in DEMAND_WINDOW_KEYS or key in TOU_WINDOW_KEYS:
            result[key] = float(int(max(0.0, min(24.0, parsed))))
        else:
            result[key] = parsed if parsed >= 0 else 0.0
    if result["demand_end"] <= result["demand_start"]:
        result["demand_start"] = DEFAULT_TARIFF["demand_start"]
        result["demand_end"] = DEFAULT_TARIFF["demand_end"]
    # An inverted window falls back to the default; start == end means "none".
    for start_key, end_key in (("peak_start", "peak_end"), ("shoulder_start", "shoulder_end")):
        if result[end_key] < result[start_key]:
            result[start_key] = DEFAULT_TARIFF[start_key]
            result[end_key] = DEFAULT_TARIFF[end_key]
    weekend = None
    for name in ("weekend_tier", "weekendTier", "weekend"):
        if name in source and source[name] not in (None, ""):
            weekend = str(source[name]).strip().lower()
            break
    result["weekend_tier"] = weekend if weekend in WEEKEND_TIERS else DEFAULT_TARIFF["weekend_tier"]
    controlled = None
    for name in ("controlled_load", "controlledLoad"):
        if name in source and source[name] not in (None, ""):
            parsed = optional_number(source[name])
            if parsed is not None:
                controlled = max(0.0, parsed)
            break
    result["controlled_load"] = controlled
    result["blocks"] = _coerce_blocks(source.get("blocks"))
    return result


def _coerce_blocks(raw: Any) -> list[list[float | None]] | None:
    """Stepped single-rate blocks: [[kWh per household-day, $/kWh], ..., [None, $/kWh]]."""
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    blocks: list[list[float | None]] = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None
        volume = None if item[0] is None else optional_number(item[0])
        rate = optional_number(item[1])
        if rate is None or (item[0] is not None and (volume is None or volume <= 0)):
            return None
        blocks.append([volume, max(0.0, rate)])
    blocks[-1][0] = None  # the last block is open-ended
    return blocks


def _block_energy(rows: list[Mapping[str, Any]], blocks: list[list[float | None]]) -> float:
    """Energy cost with stepped blocks applied to each household-day's consumption."""
    per_day: dict[tuple[str, Any], float] = {}
    for row in rows:
        key = (str(row.get("household") or "Unknown"), row.get("day"))
        per_day[key] = per_day.get(key, 0.0) + (
            float(row.get("peak") or 0) + float(row.get("shoulder") or 0) + float(row.get("offpeak") or 0)
        )
    total = 0.0
    for key in sorted(per_day, key=lambda k: (k[0], str(k[1]))):
        remaining = per_day[key]
        for volume, rate in blocks:
            if remaining <= 0:
                break
            take = remaining if volume is None else min(remaining, float(volume))
            total += take * float(rate)
            remaining -= take
    return total


def tou_windows(rates: Mapping[str, Any] | None) -> tuple[Any, ...]:
    """The (peak, shoulder, weekend) window settings of a coerced tariff."""
    source = DEFAULT_TARIFF if rates is None else rates
    return (
        int(source["peak_start"]),
        int(source["peak_end"]),
        int(source["shoulder_start"]),
        int(source["shoulder_end"]),
        str(source["weekend_tier"]),
    )


def parse_csv_rows(text: str) -> list[list[str]]:
    cleaned = text.replace("\ufeff", "")
    reader = csv.reader(io.StringIO(cleaned))
    rows: list[list[str]] = []
    for row in reader:
        if any(str(cell).strip() != "" for cell in row):
            rows.append([str(cell) for cell in row])
    return rows


def parse_energy_csv(text: str, date_order: str = "dmy") -> list[dict[str, Any]]:
    """Parse CSV text into normalised reading dicts."""
    parsed = parse_csv_rows(text)
    if len(parsed) < 2:
        raise GridScopeError("The CSV needs a header row and at least one data row.")

    headers = [normalise_key(value) for value in parsed[0]]
    col = {
        "day": pick_column(headers, DATE_CANDIDATES),
        "household": pick_column(headers, HOUSEHOLD_CANDIDATES),
        "neighbourhood": pick_column(headers, NEIGHBOURHOOD_CANDIDATES),
        "peak": pick_column(headers, PEAK_CANDIDATES),
        "shoulder": pick_column(headers, SHOULDER_CANDIDATES),
        "offpeak": pick_column(headers, OFFPEAK_CANDIDATES),
        "solar": pick_column(headers, SOLAR_CANDIDATES),
        "grid": pick_column(headers, GRID_CANDIDATES),
        "total": pick_column(headers, TOTAL_CANDIDATES),
        "bill": pick_column(headers, BILL_CANDIDATES),
        "controlled": pick_column(headers, CONTROLLED_CANDIDATES),
        "hour": pick_column(headers, HOUR_CANDIDATES),
        "time": pick_column(headers, TIME_CANDIDATES),
    }

    if col["day"] == -1:
        raise GridScopeError(
            "Add a date column named day, date, reading_date, or timestamp."
        )

    has_tiered = col["peak"] != -1 or col["shoulder"] != -1 or col["offpeak"] != -1
    has_total = col["grid"] != -1 or col["total"] != -1
    if not has_tiered and not has_total:
        raise GridScopeError(
            "Add energy columns such as grid_import_kwh, total_kwh, "
            "peak_kwh, shoulder_kwh, or offpeak_kwh."
        )

    order = _normalise_date_order(date_order)
    rows: list[dict[str, Any]] = []
    for raw in parsed[1:]:
        # Pad short rows so column lookups stay safe.
        if len(raw) < len(headers):
            raw = raw + [""] * (len(headers) - len(raw))

        parsed_date, parsed_hour = parse_date_and_hour(raw[col["day"]], order)
        if parsed_date is None:
            continue

        hour = parsed_hour
        for hour_col in (col["time"], col["hour"]):
            if hour_col != -1:
                hour_value = parse_hour_value(raw[hour_col])
                if hour_value is not None:
                    hour = hour_value

        if col["total"] != -1:
            supplied_total = to_number(raw[col["total"]])
        elif col["grid"] != -1:
            supplied_total = to_number(raw[col["grid"]])
        else:
            supplied_total = 0.0

        peak = to_number(raw[col["peak"]]) if col["peak"] != -1 else 0.0
        shoulder = to_number(raw[col["shoulder"]]) if col["shoulder"] != -1 else 0.0
        offpeak = to_number(raw[col["offpeak"]]) if col["offpeak"] != -1 else 0.0

        if not has_tiered and supplied_total > 0:
            peak = supplied_total * TIER_SPLIT["peak"]
            shoulder = supplied_total * TIER_SPLIT["shoulder"]
            offpeak = supplied_total * TIER_SPLIT["offpeak"]

        consumed = peak + shoulder + offpeak
        solar = to_number(raw[col["solar"]]) if col["solar"] != -1 else 0.0
        if col["grid"] != -1:
            grid = to_number(raw[col["grid"]])
        else:
            grid = max(0.0, consumed - solar)

        bill = optional_number(raw[col["bill"]]) if col["bill"] != -1 else None
        controlled_kwh = to_number(raw[col["controlled"]]) if col["controlled"] != -1 else None
        household = (
            str(raw[col["household"]]).strip()
            if col["household"] != -1 and str(raw[col["household"]]).strip()
            else "Unknown"
        )
        neighbourhood = (
            str(raw[col["neighbourhood"]]).strip()
            if col["neighbourhood"] != -1 and str(raw[col["neighbourhood"]]).strip()
            else "Ungrouped"
        )

        rows.append(
            {
                "day": iso_day(parsed_date),
                "month": month_key(parsed_date),
                "weekday": weekday_name(parsed_date),
                "hour": hour,
                "household": household,
                "neighbourhood": neighbourhood,
                "peak": peak,
                "shoulder": shoulder,
                "offpeak": offpeak,
                "solar": solar,
                "grid": grid,
                "bill": bill,
                "consumed": consumed,
                "tier_source": "csv" if has_tiered else "split",
                **({"controlled": controlled_kwh} if controlled_kwh is not None else {}),
            }
        )

    if not rows:
        raise GridScopeError("No valid dated rows were found.")
    return rows


def detect_format(text: str) -> str:
    """``nem12`` for AEMO interval files, otherwise ``csv``."""
    from gridscope.nem12 import looks_like_nem12

    return "nem12" if looks_like_nem12(text) else "csv"


def parse_energy_text_details(
    text: str, date_order: str = "dmy", controlled: str = "auto"
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse either a NEM12 interval file or a column CSV, plus a source summary."""
    if detect_format(text) == "nem12":
        from gridscope.nem12 import parse_nem12_details

        return parse_nem12_details(text, controlled)
    rows = parse_energy_csv(text, date_order=date_order)
    return rows, {
        "format": "csv",
        "nmis": [],
        "channels": [],
        "interval_minutes": None,
        "skipped_channels": [],
        "interval_days": 0,
        "controlled_channels": [],
    }


def parse_energy_text(
    text: str, date_order: str = "dmy", controlled: str = "auto"
) -> list[dict[str, Any]]:
    rows, _ = parse_energy_text_details(text, date_order=date_order, controlled=controlled)
    return rows


def read_text_file(path: str | Path) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        raise GridScopeError(f"File not found: {file_path}")
    try:
        return file_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return file_path.read_text(encoding="latin-1")


def load_csv(
    path: str | Path, date_order: str = "dmy", controlled: str = "auto"
) -> list[dict[str, Any]]:
    """Load a column CSV or a NEM12 interval file (detected from its first line)."""
    return parse_energy_text(read_text_file(path), date_order=date_order, controlled=controlled)


def households_of(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    seen: list[str] = []
    for row in rows:
        name = str(row.get("household") or "Unknown")
        if name not in seen:
            seen.append(name)
    return seen


def filter_household(
    rows: Iterable[Mapping[str, Any]], household: str | None
) -> list[dict[str, Any]]:
    materialised = [dict(row) for row in rows]
    if not household or household == "all":
        return materialised
    return [row for row in materialised if row.get("household") == household]


def _sum(rows: Iterable[Mapping[str, Any]], key: str) -> float:
    return float(sum(float(row.get(key) or 0) for row in rows))


def tou_bucket(weekday: str, hour: int, rates: Mapping[str, Any] | None = None) -> str:
    """Peak, shoulder or off-peak for a weekday name and hour.

    ``rates`` is a coerced tariff carrying TOU windows; without it the default
    windows apply (weekday 14-20 peak, 7-22 shoulder, weekends off-peak).
    """
    peak_start, peak_end, shoulder_start, shoulder_end, weekend = tou_windows(rates)
    if weekday in TOU_WEEKEND and weekend == "no_peak":
        in_window = peak_start <= hour < peak_end or shoulder_start <= hour < shoulder_end
        return "shoulder" if in_window else "offpeak"
    if weekday in TOU_WEEKEND and weekend != "weekday":
        return weekend
    if peak_start <= hour < peak_end:
        return "peak"
    if shoulder_start <= hour < shoulder_end:
        return "shoulder"
    return "offpeak"


def retier(
    rows: Iterable[Mapping[str, Any]], tariff: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Copy rows, re-tiering time-tiered rows (NEM12, TOU-applied) by a tariff's windows.

    Each such row's grid kWh goes wholly into the tier its hour falls in.
    Rows whose tiers came from CSV columns or the 44/34/22 split are copied
    unchanged, because their kWh has no time of day.
    """
    rates = coerce_tariff(tariff)
    result: list[dict[str, Any]] = []
    for row in rows:
        copied = dict(row)
        if copied.get("tier_source") in TIME_TIERED and copied.get("hour") is not None:
            grid_value = copied.get("grid")
            energy = float(copied.get("consumed") or 0) if grid_value is None else float(grid_value or 0)
            bucket = tou_bucket(str(copied.get("weekday") or ""), int(copied["hour"]), rates)
            copied["peak"] = energy if bucket == "peak" else 0.0
            copied["shoulder"] = energy if bucket == "shoulder" else 0.0
            copied["offpeak"] = energy if bucket == "offpeak" else 0.0
            copied["consumed"] = energy
        result.append(copied)
    return result


def apply_tou(
    rows: Iterable[Mapping[str, Any]], tariff: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Retier grid (or consumed) into peak/shoulder/off-peak from weekday hour.

    Uses the tariff's TOU windows (defaults without one) and marks the rows
    ``tier_source = "tou"``. Rows that already have CSV peak/shoulder/off-peak
    columns are left alone. If no row has an hour, the list is returned unchanged.
    """
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    if not materialised:
        return materialised
    if all(row.get("hour") is None for row in materialised):
        return materialised

    result: list[dict[str, Any]] = []
    for row in materialised:
        if row.get("tier_source") in ("csv", "interval", "tou") or row.get("hour") is None:
            result.append(row)
            continue
        hour = int(row["hour"])
        grid_value = row.get("grid")
        if grid_value is None:
            energy = float(row.get("consumed") or 0)
        else:
            energy = float(grid_value or 0)
        bucket = tou_bucket(str(row.get("weekday") or ""), hour, rates)
        peak = shoulder = offpeak = 0.0
        if bucket == "peak":
            peak = energy
        elif bucket == "shoulder":
            shoulder = energy
        else:
            offpeak = energy
        row["peak"] = peak
        row["shoulder"] = shoulder
        row["offpeak"] = offpeak
        row["consumed"] = peak + shoulder + offpeak
        row["tier_source"] = "tou"
        result.append(row)
    return result


def calendar_coverage(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarise unique days versus the first–last calendar span."""
    unique_days = sorted(
        {str(row["day"]) for row in rows if row.get("day")}
    )
    recorded = len(unique_days)
    if recorded == 0:
        return {
            "recorded": 0,
            "first": None,
            "last": None,
            "span_days": 0,
            "density": 0.0,
            "kind": "short",
            "missing_days": [],
            "missing_count": 0,
        }

    first = unique_days[0]
    last = unique_days[-1]
    first_d = date.fromisoformat(first)
    last_d = date.fromisoformat(last)
    span_days = (last_d - first_d).days + 1
    density = recorded / span_days if span_days else 0.0
    missing_count = span_days - recorded
    if recorded < 2:
        kind = "short"
    elif density >= 0.7:
        kind = "daily"
    else:
        kind = "sparse"

    missing_days: list[str] = []
    if kind == "daily" and missing_count:
        recorded_set = set(unique_days)
        cursor = first_d
        while cursor <= last_d:
            iso = cursor.isoformat()
            if iso not in recorded_set:
                missing_days.append(iso)
                if len(missing_days) >= 60:
                    break
            cursor += timedelta(days=1)

    return {
        "recorded": recorded,
        "first": first,
        "last": last,
        "span_days": span_days,
        "density": density,
        "kind": kind,
        "missing_days": missing_days,
        "missing_count": missing_count,
    }


def row_tariff_bill(row: Mapping[str, Any], tariff: Mapping[str, float]) -> float:
    return (
        float(row.get("peak") or 0) * tariff["peak"]
        + float(row.get("shoulder") or 0) * tariff["shoulder"]
        + float(row.get("offpeak") or 0) * tariff["offpeak"]
        - float(row.get("solar") or 0) * tariff["export_credit"]
    )


def demand_summary(
    rows: Iterable[Mapping[str, Any]], tariff: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Monthly peak demand in the weekday demand window, and its charge.

    Each (household, day, hour) gets one kW figure: the highest interval demand
    a NEM12 file recorded in that hour (``demand_kw``), or otherwise the hour's
    total grid kWh (kWh over one hour = average kW). For every household and
    calendar month, the highest weekday figure with demand_start <= hour <
    demand_end is billed at ``demand_rate`` per kW per day of data that month.
    Daily rows have no hour, so they cannot carry a demand charge.
    """
    rates = coerce_tariff(tariff)
    start = int(rates["demand_start"])
    end = int(rates["demand_end"])
    hourly: dict[tuple[str, str, int], list[Any]] = {}
    month_days: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        household = str(row.get("household") or "Unknown")
        day = str(row.get("day") or "")
        month_days.setdefault((household, str(row.get("month") or day[:7])), set()).add(day)
        hour = row.get("hour")
        if hour is None:
            continue
        key = (household, day, int(hour))
        entry = hourly.get(key)
        if entry is None:
            entry = [None, 0.0, str(row.get("weekday") or ""), str(row.get("month") or day[:7])]
            hourly[key] = entry
        demand = row.get("demand_kw")
        if demand is not None:
            entry[0] = float(demand) if entry[0] is None else max(entry[0], float(demand))
        entry[1] += float(row.get("grid") or 0)

    peaks: dict[tuple[str, str], dict[str, Any]] = {}
    for key in sorted(hourly):
        household, day, hour = key
        measured, grid_sum, weekday, month = hourly[key]
        if weekday in TOU_WEEKEND or not (start <= hour < end):
            continue
        kw = measured if measured is not None else max(0.0, grid_sum)
        slot = peaks.get((household, month))
        if slot is None or kw > slot["max_kw"]:
            peaks[(household, month)] = {
                "household": household,
                "month": month,
                "max_kw": kw,
                "day": day,
                "hour": hour,
            }
    months: list[dict[str, Any]] = []
    charge = 0.0
    for key in sorted(peaks):
        item = dict(peaks[key])
        item["days"] = len(month_days.get(key, ()))
        item["charge"] = rates["demand_rate"] * item["max_kw"] * item["days"]
        charge += item["charge"]
        months.append(item)
    return {
        "rate": rates["demand_rate"],
        "start": start,
        "end": end,
        "hourly": bool(hourly),
        "peak_kw": max((item["max_kw"] for item in months), default=0.0),
        "months": months,
        "charge": charge,
    }


def _bill_components(
    rows: Iterable[Mapping[str, Any]], rates: Mapping[str, float]
) -> dict[str, float]:
    materialised = list(rows)
    if rates.get("blocks"):
        energy = _block_energy(materialised, rates["blocks"])
    else:
        energy = (
            _sum(materialised, "peak") * rates["peak"]
            + _sum(materialised, "shoulder") * rates["shoulder"]
            + _sum(materialised, "offpeak") * rates["offpeak"]
        )
    export = _sum(materialised, "solar") * rates["export_credit"]
    days = len({row.get("day") for row in materialised})
    # Every household pays its own daily supply charge, so a file with four
    # households over a year carries 4 x 365 supply days, not 365.
    supply_days = len({(str(row.get("household") or "Unknown"), row.get("day")) for row in materialised})
    supply = rates["daily_supply"] * supply_days
    demand = 0.0
    if float(rates.get("demand_rate") or 0) > 0:
        demand = demand_summary(materialised, rates)["charge"]
    controlled_kwh = 0.0
    controlled_days: set[tuple[str, Any]] = set()
    for row in materialised:
        if row.get("controlled") is not None:
            controlled_kwh += float(row.get("controlled") or 0)
            controlled_days.add((str(row.get("household") or "Unknown"), row.get("day")))
    controlled_rate = rates.get("controlled_load")
    if controlled_rate is None:
        controlled_rate = rates["offpeak"]
    controlled_charge = controlled_kwh * float(controlled_rate) + float(
        rates.get("controlled_supply") or 0
    ) * len(controlled_days)
    ex_gst = energy + supply + demand + controlled_charge - export
    gst_amount = ex_gst * rates["gst"]
    return {
        "energy": energy,
        "export": export,
        "days": float(days),
        "supply_days": float(supply_days),
        "supply_charge": supply,
        "demand_charge": demand,
        "controlled_kwh": controlled_kwh,
        "controlled_charge": controlled_charge,
        "tariff_bill_ex_gst": ex_gst,
        "gst_amount": gst_amount,
        "tariff_bill": ex_gst * (1.0 + rates["gst"]),
    }


def estimate_bill(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
) -> float:
    rates = coerce_tariff(tariff)
    return _bill_components(rows, rates)["tariff_bill"]


def _aggregate(rows: Iterable[Mapping[str, Any]], key_fn) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = key_fn(row)
        if key not in groups:
            groups[key] = {
                "key": key,
                "records": 0,
                "households": set(),
                "peak": 0.0,
                "shoulder": 0.0,
                "offpeak": 0.0,
                "solar": 0.0,
                "grid": 0.0,
                "bill": 0.0,
                "bill_rows": 0,
                "consumed": 0.0,
                "tariff_bill": 0.0,
            }
        group = groups[key]
        group["records"] += 1
        group["households"].add(row.get("household") or "Unknown")
        for field in ("peak", "shoulder", "offpeak", "solar", "grid", "consumed"):
            group[field] += float(row.get(field) or 0)
        if row.get("bill") is not None:
            group["bill"] += float(row["bill"])
            group["bill_rows"] += 1
    result = []
    for group in groups.values():
        item = dict(group)
        item["households"] = len(group["households"])
        item["bill"] = group["bill"] if group["bill_rows"] > 0 else None
        result.append(item)
    return result


def median(values: Iterable[float]) -> float | None:
    ordered = sorted(float(value) for value in values)
    count = len(ordered)
    if count == 0:
        return None
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def daily_totals(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One entry per (household, day): grid/solar/consumed summed over its rows.

    Interval files carry many rows per day; daily CSVs carry one, so for them
    this is the identity. Sorted by household, then day.
    """
    totals: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        household = str(row.get("household") or "Unknown")
        day = str(row.get("day") or "")
        key = (household, day)
        if key not in totals:
            totals[key] = {
                "day": day,
                "household": household,
                "neighbourhood": row.get("neighbourhood") or "Ungrouped",
                "grid": 0.0,
                "solar": 0.0,
                "consumed": 0.0,
                "bill": None,
            }
        item = totals[key]
        item["grid"] += float(row.get("grid") or 0)
        item["solar"] += float(row.get("solar") or 0)
        item["consumed"] += float(row.get("consumed") or 0)
        if row.get("bill") is not None:
            item["bill"] = (item["bill"] or 0.0) + float(row["bill"])
    return [totals[key] for key in sorted(totals)]


def daily_series(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Grid, solar and consumed kWh per calendar day across every household."""
    by_day: dict[str, dict[str, Any]] = {}
    for item in daily_totals(rows):
        day = item["day"]
        if day not in by_day:
            by_day[day] = {"day": day, "grid": 0.0, "solar": 0.0, "consumed": 0.0}
        for field in ("grid", "solar", "consumed"):
            by_day[day][field] += item[field]
    return [by_day[day] for day in sorted(by_day)]


def _ratio_type(value: float, baseline: float) -> str | None:
    if baseline <= 0:
        return None
    if value >= baseline * HIGH_SPIKE_RATIO:
        return "high_spike"
    if value <= baseline * LOW_DIP_RATIO:
        return "low_dip"
    return None


def get_anomalies(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Unusual household-days, scored robustly against each household's own history.

    The median and MAD (median absolute deviation) are not dragged around by the
    spikes being hunted, unlike a mean; and scoring each household against itself
    stops a large house reading as permanently "high" next to a small one.
    """
    days = daily_totals(rows)
    if not days:
        return []
    global_median = median(item["grid"] for item in days) or 0.0
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in days:
        grouped.setdefault(item["household"], []).append(item)

    flagged: list[dict[str, Any]] = []
    for household, household_days in grouped.items():
        values = [item["grid"] for item in household_days]
        ordinals = [date.fromisoformat(item["day"]).toordinal() for item in household_days]
        count = len(values)
        for position, item in enumerate(household_days):
            grid = item["grid"]
            z_score = None
            # Seasonal baseline: the same household within +/- 15 days, so a cold
            # July is compared with July rather than with the whole year. Sparse
            # files fall back to the household's whole history.
            window = [
                values[other]
                for other in range(count)
                if abs(ordinals[other] - ordinals[position]) <= ANOMALY_WINDOW_DAYS
            ]
            if len(window) < MAD_MIN_DAYS:
                window = values
            window_median = median(window) or 0.0
            mad = None
            if len(window) >= MAD_MIN_DAYS:
                mad = median(abs(value - window_median) for value in window)
            if count >= HOUSEHOLD_BASELINE_MIN_ROWS and mad is not None and mad > 0:
                method = "mad"
                baseline = "household"
                baseline_kwh = window_median
                z_score = MAD_SCALE * (grid - window_median) / mad
                if z_score >= MAD_Z_THRESHOLD:
                    anomaly_type = "high_spike"
                elif z_score <= -MAD_Z_THRESHOLD:
                    anomaly_type = "low_dip"
                else:
                    continue
            else:
                method = "ratio"
                if count >= HOUSEHOLD_BASELINE_MIN_ROWS:
                    baseline = "household"
                    baseline_kwh = window_median
                else:
                    baseline = "global"
                    baseline_kwh = global_median
                anomaly_type = _ratio_type(grid, baseline_kwh)
                if anomaly_type is None:
                    continue
            flagged.append(
                {
                    "day": item["day"],
                    "neighbourhood": item["neighbourhood"],
                    "household": household,
                    "grid": grid,
                    "consumed": item["consumed"],
                    "bill": item["bill"],
                    "pct_of_average": (grid / baseline_kwh) * 100 if baseline_kwh > 0 else 0.0,
                    "anomaly_type": anomaly_type,
                    "baseline": baseline,
                    "baseline_kwh": baseline_kwh,
                    "method": method,
                    "z_score": z_score,
                }
            )
    flagged.sort(
        key=lambda item: (
            -abs(item["grid"] - float(item["baseline_kwh"])),
            str(item["day"]),
            str(item["household"]),
        )
    )
    return flagged


def _format_number(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}"


def _format_money(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def get_recommendations(
    totals: Mapping[str, Any],
    tariff: Mapping[str, Any] | None = None,
    plans: Mapping[str, Any] | None = None,
    interval: bool = False,
) -> list[dict[str, Any]]:
    """Quantified savings ideas, largest first.

    ``interval`` marks NEM12 data, whose "consumed" is grid import only (the
    meter does not see solar used on-site), so the wording says so.
    """
    recommendations: list[dict[str, Any]] = []
    base = "grid import" if interval else "consumption"
    rates = coerce_tariff(tariff)
    consumed = float(totals.get("consumed") or 0)
    peak_kwh = float(totals.get("peak") or 0)
    solar_kwh = float(totals.get("solar") or 0)
    peak_share = (peak_kwh / consumed) * 100 if consumed else 0.0
    solar_offset = (solar_kwh / consumed) * 100 if consumed else 0.0
    days = int(totals.get("days") or 0)
    csv_bill = totals.get("bill")
    tariff_bill = totals.get("tariff_bill")
    spend = csv_bill if csv_bill is not None else tariff_bill
    spend_label = "bill" if csv_bill is not None else "tariff bill"
    gst_factor = 1.0 + rates["gst"]

    if peak_share >= PEAK_SHARE_FLAG:
        saving = 0.10 * peak_kwh * (rates["peak"] - rates["offpeak"]) * gst_factor
        recommendations.append(
            {
                "opportunity": "Shift peak usage",
                "detail": (
                    f"Peak is {_format_number(peak_share)}% of {base}. "
                    "Moving 10% of peak into off-peak could save "
                    f"{_format_money(saving)}."
                ),
                "impact": "high" if peak_share >= PEAK_SHARE_HIGH else "medium",
                "saving_aud": saving,
            }
        )

    if solar_offset >= SOLAR_OFFSET_FLAG:
        spread = max(0.0, rates["shoulder"] - rates["export_credit"])
        saving = 0.50 * solar_kwh * spread * gst_factor
        recommendations.append(
            {
                "opportunity": "Increase solar self-consumption",
                "detail": (
                    f"Solar exports are {_format_number(solar_offset)}% of {base}. "
                    "Using 50% of export on-site could save "
                    f"{_format_money(saving)}."
                ),
                "impact": "high" if solar_offset >= SOLAR_OFFSET_HIGH else "medium",
                "saving_aud": saving,
            }
        )

    demand_charge = float(totals.get("demand_charge") or 0)
    if demand_charge > 0.005:
        saving = 0.20 * demand_charge * gst_factor
        recommendations.append(
            {
                "opportunity": "Trim the demand peak",
                "detail": (
                    f"Demand charges are {_format_money(demand_charge * gst_factor)} on this usage. "
                    "Keeping each month's peak 20% lower (staggering the oven, dryer, "
                    f"air-con and EV in the demand window) would save {_format_money(saving)}."
                ),
                "impact": "high" if demand_charge * gst_factor >= 0.15 * float(totals.get("tariff_bill") or 1) else "medium",
                "saving_aud": saving,
            }
        )

    switch_saving = float((plans or {}).get("switch_saving") or 0)
    current_bill = float((plans or {}).get("current_bill") or 0)
    if switch_saving > 0.005 and current_bill > 0:
        share = switch_saving / current_bill
        if share >= PLAN_SWITCH_HIGH:
            impact = "high"
        elif share >= PLAN_SWITCH_MEDIUM:
            impact = "medium"
        else:
            impact = "low"
        cheapest = str((plans or {}).get("cheapest") or "the cheapest plan")
        recommendations.append(
            {
                "opportunity": f"Switch to {cheapest}",
                "detail": (
                    f"On this usage {cheapest} bills {_format_money(switch_saving)} "
                    f"less than your current tariff ({_format_number(share * 100)}%)."
                ),
                "impact": impact,
                "saving_aud": switch_saving,
            }
        )

    if spend is not None and days > 0:
        avg_daily = float(spend) / days
        projected = avg_daily * 30.0
        if avg_daily >= SPEND_HIGH:
            impact = "high"
        elif avg_daily >= SPEND_MEDIUM:
            impact = "medium"
        else:
            impact = "low"
        recommendations.append(
            {
                "opportunity": "Review estimated spend",
                "detail": (
                    f"Average daily {spend_label} is {_format_money(avg_daily)} "
                    f"across {_format_number(days, 0)} days. "
                    f"Projected 30-day cost is {_format_money(projected)}."
                ),
                "impact": impact,
                "saving_aud": 0.0,
            }
        )

    recommendations.sort(key=lambda item: (-float(item["saving_aud"]), item["opportunity"]))
    return recommendations


def weekday_heatmap(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    materialised = list(rows)
    has_hour = any(row.get("hour") is not None for row in materialised)
    if has_hour:
        axis = "hour"
        buckets = [f"{hour:02d}" for hour in range(24)]

        def bucket_of(row: Mapping[str, Any]) -> str | None:
            hour = row.get("hour")
            if hour is None:
                return None
            return f"{int(hour):02d}"

    else:
        axis = "month"
        buckets = sorted({str(row.get("month")) for row in materialised})

        def bucket_of(row: Mapping[str, Any]) -> str | None:
            return str(row.get("month")) if row.get("month") else None

    # One pass over the rows; interval files make the old weekday x bucket x row
    # triple loop noticeably slow.
    sums: dict[tuple[str, str], list[float]] = {}
    for row in materialised:
        bucket = bucket_of(row)
        weekday = row.get("weekday")
        if bucket is None or weekday not in WEEKDAYS:
            continue
        cell = sums.setdefault((str(weekday), bucket), [0.0, 0])
        cell[0] += float(row.get("grid") or 0)
        cell[1] += 1

    cells: list[dict[str, Any]] = []
    max_grid = 0.0
    for weekday in WEEKDAYS:
        for bucket in buckets:
            grid, records = sums.get((weekday, bucket), [0.0, 0])
            max_grid = max(max_grid, grid)
            cells.append(
                {
                    "weekday": weekday,
                    "bucket": bucket,
                    "grid": grid,
                    "records": int(records),
                }
            )

    return {
        "axis": axis,
        "buckets": buckets,
        "weekdays": list(WEEKDAYS),
        "cells": cells,
        "max_grid": max_grid,
    }


def get_totals(
    rows: list[Mapping[str, Any]], tariff: Mapping[str, float]
) -> dict[str, Any]:
    bill_values = [float(row["bill"]) for row in rows if row.get("bill") is not None]
    components = _bill_components(rows, tariff)
    consumed = _sum(rows, "consumed")
    peak = _sum(rows, "peak")
    solar = _sum(rows, "solar")
    return {
        "records": len(rows),
        "days": len({row.get("day") for row in rows}),
        "households": len({row.get("household") for row in rows}),
        "grid": _sum(rows, "grid"),
        "solar": solar,
        "consumed": consumed,
        "peak": peak,
        "shoulder": _sum(rows, "shoulder"),
        "offpeak": _sum(rows, "offpeak"),
        "peak_share": (100.0 * peak / consumed) if consumed else 0.0,
        "solar_share": (100.0 * solar / consumed) if consumed else 0.0,
        "bill": sum(bill_values) if bill_values else None,
        "tariff_bill": components["tariff_bill"],
        "cost_per_kwh": (components["tariff_bill"] / consumed) if consumed else None,
        "tariff_bill_ex_gst": components["tariff_bill_ex_gst"],
        "supply_charge": components["supply_charge"],
        "demand_charge": components["demand_charge"],
        "controlled": components["controlled_kwh"],
        "controlled_charge": components["controlled_charge"],
        "gst_amount": components["gst_amount"],
        "first_day": min((row["day"] for row in rows), default=None),
        "last_day": max((row["day"] for row in rows), default=None),
    }


def weekend_split(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Weekday vs Saturday/Sunday consumed kWh and GST-inclusive bills."""
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    weekday_rows = [
        row for row in materialised if row.get("weekday") not in TOU_WEEKEND
    ]
    weekend_rows = [
        row for row in materialised if row.get("weekday") in TOU_WEEKEND
    ]
    return {
        "weekday_days": len({row.get("day") for row in weekday_rows}),
        "weekend_days": len({row.get("day") for row in weekend_rows}),
        "weekday_kwh": _sum(weekday_rows, "consumed"),
        "weekend_kwh": _sum(weekend_rows, "consumed"),
        "weekday_bill": estimate_bill(weekday_rows, rates) if weekday_rows else 0.0,
        "weekend_bill": estimate_bill(weekend_rows, rates) if weekend_rows else 0.0,
    }


def data_quality(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Count duplicate keys and energy issues. Never drop rows.

    A reading's key is (household, day, hour) so interval files, which carry
    one row per hour, are not reported as duplicates of themselves.
    """
    materialised = list(rows)
    counts: dict[tuple[str, str, str], int] = {}
    for row in materialised:
        key = _reading_key(row)
        counts[key] = counts.get(key, 0) + 1
    duplicate_keys = sum(1 for count in counts.values() if count > 1)
    negative_energy = 0
    zero_grid = 0
    estimated_intervals = 0
    missing_intervals = 0
    for row in materialised:
        estimated_intervals += int(row.get("estimated_intervals") or 0)
        missing_intervals += int(row.get("missing_intervals") or 0)
        energy_values = (
            float(row.get("peak") or 0),
            float(row.get("shoulder") or 0),
            float(row.get("offpeak") or 0),
            float(row.get("grid") or 0),
            float(row.get("solar") or 0),
        )
        if any(value < 0 for value in energy_values):
            negative_energy += 1
        if float(row.get("grid") or 0) == 0:
            zero_grid += 1
    return {
        "duplicate_keys": duplicate_keys,
        "negative_energy": negative_energy,
        "zero_grid": zero_grid,
        "estimated_intervals": estimated_intervals,
        "missing_intervals": missing_intervals,
    }


def _reading_key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    hour = row.get("hour")
    return (
        str(row.get("household") or "Unknown"),
        str(row.get("day") or ""),
        "" if hour is None else str(int(hour)),
    )


def _clamp_fraction(fraction: Any) -> float:
    try:
        value = float(fraction)
    except (TypeError, ValueError):
        return 0.0
    if value != value:
        return 0.0
    return max(0.0, min(1.0, value))


def shift_peak(
    rows: Iterable[Mapping[str, Any]], fraction: float
) -> list[dict[str, Any]]:
    """Copy rows and move ``fraction`` of each row's peak kWh into off-peak."""
    frac = _clamp_fraction(fraction)
    shifted: list[dict[str, Any]] = []
    for row in rows:
        copied = dict(row)
        peak = float(copied.get("peak") or 0)
        moved = peak * frac
        copied["peak"] = peak - moved
        copied["offpeak"] = float(copied.get("offpeak") or 0) + moved
        copied["consumed"] = (
            copied["peak"]
            + float(copied.get("shoulder") or 0)
            + copied["offpeak"]
        )
        shifted.append(copied)
    return shifted


def what_if_peak_shift(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
    fraction: float = 0.10,
) -> dict[str, Any]:
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    frac = _clamp_fraction(fraction)
    baseline_bill = estimate_bill(materialised, rates)
    shifted_bill = estimate_bill(shift_peak(materialised, frac), rates)
    return {
        "fraction": frac,
        "baseline_bill": baseline_bill,
        "shifted_bill": shifted_bill,
        "saving_aud": baseline_bill - shifted_bill,
    }


def what_if_solar_self(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
    fraction: float = 0.5,
) -> dict[str, Any]:
    """Estimate GST-inclusive saving from using a fraction of solar on-site.

    Does not mutate ``rows``. Saving is
    ``fraction * total_solar * max(0, shoulder - export_credit) * (1+gst)``.
    """
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    frac = _clamp_fraction(fraction)
    total_solar = _sum(materialised, "solar")
    spread = max(0.0, rates["shoulder"] - rates["export_credit"])
    saving_aud = frac * total_solar * spread * (1.0 + rates["gst"])
    baseline_bill = estimate_bill(materialised, rates)
    return {
        "fraction": frac,
        "saving_aud": saving_aud,
        "baseline_bill": baseline_bill,
        "shifted_bill": baseline_bill - saving_aud,
    }


def _positive(value: Any) -> float:
    number = float(value or 0)
    return number if number > 0 else 0.0


def simulate_battery(
    rows: Iterable[Mapping[str, Any]],
    capacity_kwh: float = DEFAULT_BATTERY["capacity_kwh"],
    efficiency: float = DEFAULT_BATTERY["efficiency"],
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Run a home battery over the rows and return adjusted copies plus energy totals.

    Each household gets its own battery, starting empty. Rows are visited in
    time order (day, then hour); in each row the battery first charges from
    solar that would have been exported, up to its capacity, then discharges
    into grid import: peak first, then shoulder, then off-peak. Round-trip
    losses are taken on the way out (delivering x kWh drains x / efficiency).

    Daily rows therefore model "charge in the day, discharge in the evening";
    hourly and NEM12 rows carry the charge from midday into the evening peak.
    There is no power (kW) limit, which flatters very small intervals slightly.
    """
    capacity = max(0.0, float(capacity_kwh or 0))
    eff = _clamp_fraction(efficiency)
    adjusted = [dict(row) for row in rows]
    order = sorted(
        range(len(adjusted)),
        key=lambda index: (
            str(adjusted[index].get("household") or "Unknown"),
            str(adjusted[index].get("day") or ""),
            -1 if adjusted[index].get("hour") is None else int(adjusted[index]["hour"]),
            index,
        ),
    )
    state_of_charge: dict[str, float] = {}
    charged_total = 0.0
    delivered_total = 0.0
    for index in order:
        row = adjusted[index]
        household = str(row.get("household") or "Unknown")
        soc = state_of_charge.get(household, 0.0)

        export = _positive(row.get("solar"))
        charge = min(export, max(0.0, capacity - soc))
        if charge > 0:
            soc += charge
            row["solar"] = float(row.get("solar") or 0) - charge
            charged_total += charge

        if eff > 0 and soc > 0:
            tiers = {name: _positive(row.get(name)) for name in ("peak", "shoulder", "offpeak")}
            demand = min(_positive(row.get("grid")), sum(tiers.values()))
            deliver = min(soc * eff, demand)
            if deliver > 0:
                remaining = deliver
                for name in ("peak", "shoulder", "offpeak"):
                    take = min(remaining, tiers[name])
                    if take > 0:
                        row[name] = float(row.get(name) or 0) - take
                        remaining -= take
                row["grid"] = float(row.get("grid") or 0) - deliver
                if row.get("demand_kw") is not None:
                    # Spread over the hour, x kWh delivered trims x kW off the peak.
                    row["demand_kw"] = max(0.0, float(row["demand_kw"]) - deliver)
                soc = max(0.0, soc - deliver / eff)
                delivered_total += deliver
        state_of_charge[household] = soc

    return adjusted, {"charged_kwh": charged_total, "delivered_kwh": delivered_total}


def what_if_battery(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
    capacity_kwh: float = DEFAULT_BATTERY["capacity_kwh"],
    efficiency: float = DEFAULT_BATTERY["efficiency"],
    cost_aud: float | None = None,
) -> dict[str, Any]:
    """GST-inclusive bill saving from a home battery, annualised, with payback.

    Every household gets its own battery, so ``cost_aud`` is per battery and the
    payback uses ``cost_aud * batteries``; ``cycles`` is per battery.
    """
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    adjusted, energy = simulate_battery(materialised, capacity_kwh, efficiency)
    baseline_bill = estimate_bill(materialised, rates)
    battery_bill = estimate_bill(adjusted, rates)
    saving = baseline_bill - battery_bill
    days = len({row.get("day") for row in materialised})
    batteries = len({str(row.get("household") or "Unknown") for row in materialised})
    capacity = max(0.0, float(capacity_kwh or 0))
    annual_saving = saving * 365.0 / days if days else 0.0
    cost = None if cost_aud is None else max(0.0, float(cost_aud))
    total_cost = None if cost is None else cost * batteries
    payback_years = (
        total_cost / annual_saving
        if total_cost is not None and total_cost > 0 and annual_saving > 0
        else None
    )
    return {
        "capacity_kwh": capacity,
        "efficiency": _clamp_fraction(efficiency),
        "days": days,
        "batteries": batteries,
        "charged_kwh": energy["charged_kwh"],
        "delivered_kwh": energy["delivered_kwh"],
        "cycles": (
            energy["charged_kwh"] / (capacity * batteries)
            if capacity > 0 and batteries
            else 0.0
        ),
        "baseline_bill": baseline_bill,
        "battery_bill": battery_bill,
        "saving_aud": saving,
        "annual_saving_aud": annual_saving,
        "cost_aud": cost,
        "total_cost_aud": total_cost,
        "payback_years": payback_years,
    }


def dedupe_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Merge rows that share a (household, day, hour) key.

    Energy fields are summed. Bill is summed when both sides have a value.
    Neighbourhood is taken from the first row. Daily rows have no hour, so for
    them the key is (household, day) as before. Original row dicts are not mutated.
    """
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    order: list[tuple[str, str, str]] = []
    for row in rows:
        key = _reading_key(row)
        if key not in grouped:
            grouped[key] = dict(row)
            order.append(key)
            continue
        target = grouped[key]
        for field in ("peak", "shoulder", "offpeak", "solar", "grid", "consumed"):
            target[field] = float(target.get(field) or 0) + float(row.get(field) or 0)
        if row.get("controlled") is not None or target.get("controlled") is not None:
            target["controlled"] = float(target.get("controlled") or 0) + float(row.get("controlled") or 0)
        if row.get("bill") is not None:
            extra = float(row["bill"])
            if target.get("bill") is not None:
                target["bill"] = float(target["bill"]) + extra
            else:
                target["bill"] = extra
        for field in ("estimated_intervals", "missing_intervals"):
            if row.get(field) is not None or target.get(field) is not None:
                target[field] = int(target.get(field) or 0) + int(row.get(field) or 0)
        if row.get("demand_kw") is not None:
            current = target.get("demand_kw")
            target["demand_kw"] = (
                float(row["demand_kw"]) if current is None else max(float(current), float(row["demand_kw"]))
            )
    return [grouped[key] for key in order]


def _ev_target_rows(rows: list[dict[str, Any]]) -> dict[tuple[str, str], list[int]]:
    """Row indexes of each household-day, in time order (daily rows first)."""
    days: dict[tuple[str, str], list[int]] = {}
    for index, row in enumerate(rows):
        key = (str(row.get("household") or "Unknown"), str(row.get("day") or ""))
        days.setdefault(key, []).append(index)
    for indexes in days.values():
        indexes.sort(key=lambda i: (-1 if rows[i].get("hour") is None else int(rows[i]["hour"]), i))
    return days


def add_ev_load(
    rows: Iterable[Mapping[str, Any]],
    mode: str = "overnight",
    km_per_year: float = DEFAULT_EV["km_per_year"],
    kwh_per_100km: float = DEFAULT_EV["kwh_per_100km"],
    charger_kw: float = DEFAULT_EV["charger_kw"],
    tariff: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Copy rows and add one EV's daily charging to every household-day.

    ``overnight`` charges at 01:00 and ``evening`` at 18:00, each tiered by the
    TOU windows (so weekend evenings are off-peak). ``solar`` first soaks up
    that day's exported solar (giving up its feed-in credit), then tops up
    overnight. Charging lands in the row for that hour when the data is hourly,
    otherwise in the day's row; with hourly data it also raises that hour's
    demand by up to the charger's kW.
    """
    if mode not in EV_MODE_HOURS:
        raise GridScopeError(f"Unknown EV charging mode: {mode}.")
    adjusted = [dict(row) for row in rows]
    window_rates = coerce_tariff(tariff)
    daily_kwh = max(0.0, float(km_per_year or 0)) / 365.0 * max(0.0, float(kwh_per_100km or 0)) / 100.0
    charger = max(0.0, float(charger_kw or 0))
    from_solar = 0.0
    from_grid = 0.0

    def pick(indexes: list[int], hour: int) -> int:
        for index in indexes:
            if adjusted[index].get("hour") is not None and int(adjusted[index]["hour"]) == hour:
                return index
        return indexes[0]

    def charge_grid(indexes: list[int], hour: int, kwh: float) -> None:
        if kwh <= 0:
            return
        row = adjusted[pick(indexes, hour)]
        tier = tou_bucket(str(row.get("weekday") or ""), hour, window_rates)
        row[tier] = float(row.get(tier) or 0) + kwh
        row["grid"] = float(row.get("grid") or 0) + kwh
        row["consumed"] = float(row.get("consumed") or 0) + kwh
        if row.get("hour") is not None:
            base = row.get("demand_kw")
            base_kw = float(row.get("grid") or 0) - kwh if base is None else float(base)
            row["demand_kw"] = max(0.0, base_kw) + min(charger, kwh)

    for indexes in _ev_target_rows(adjusted).values():
        need = daily_kwh
        if mode == "solar":
            for index in indexes:
                if need <= 0:
                    break
                exported = _positive(adjusted[index].get("solar"))
                take = min(exported, need)
                if take > 0:
                    adjusted[index]["solar"] = float(adjusted[index].get("solar") or 0) - take
                    need -= take
                    from_solar += take
            charge_grid(indexes, EV_MODE_HOURS["overnight"], need)
            from_grid += need
        else:
            charge_grid(indexes, EV_MODE_HOURS[mode], need)
            from_grid += need
    return adjusted, {"daily_kwh": daily_kwh, "from_solar_kwh": from_solar, "from_grid_kwh": from_grid}


def what_if_ev(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
    km_per_year: float = DEFAULT_EV["km_per_year"],
    kwh_per_100km: float = DEFAULT_EV["kwh_per_100km"],
    charger_kw: float = DEFAULT_EV["charger_kw"],
) -> dict[str, Any]:
    """What one EV per household adds to the GST-inclusive bill, per charging habit."""
    rates = coerce_tariff(tariff)
    materialised = [dict(row) for row in rows]
    baseline = estimate_bill(materialised, rates)
    days = len({row.get("day") for row in materialised})
    households = len({str(row.get("household") or "Unknown") for row in materialised})
    km = max(0.0, float(km_per_year or 0))
    km_in_data = km * days / 365.0 * households
    modes: dict[str, dict[str, Any]] = {}
    for mode in ("overnight", "solar", "evening"):
        adjusted, energy = add_ev_load(materialised, mode, km_per_year, kwh_per_100km, charger_kw, rates)
        added = estimate_bill(adjusted, rates) - baseline
        modes[mode] = {
            "added_bill": added,
            "annual_aud": added * 365.0 / days if days else 0.0,
            "per_100km_aud": added / (km_in_data / 100.0) if km_in_data > 0 else 0.0,
            "from_solar_kwh": energy["from_solar_kwh"],
            "from_grid_kwh": energy["from_grid_kwh"],
        }
    best = min(modes, key=lambda name: (modes[name]["added_bill"], list(modes).index(name)))
    return {
        "km_per_year": km,
        "kwh_per_100km": max(0.0, float(kwh_per_100km or 0)),
        "charger_kw": max(0.0, float(charger_kw or 0)),
        "daily_kwh": km / 365.0 * max(0.0, float(kwh_per_100km or 0)) / 100.0,
        "days": days,
        "households": households,
        "modes": modes,
        "best_mode": best if km > 0 else None,
    }


def emissions(
    rows: Iterable[Mapping[str, Any]], state: str | None = DEFAULT_STATE
) -> dict[str, Any]:
    """Grid-import emissions and what exported solar offsets, for one state's grid.

    Uses location-based scope 2 factors; counting exports at the same factor is
    the usual simplification for "what my solar displaces".
    """
    code = str(state or DEFAULT_STATE).strip().upper()
    if code not in EMISSION_FACTORS:
        raise GridScopeError(
            f"Unknown state {state!r}; use one of {', '.join(EMISSION_FACTORS)}."
        )
    factor = EMISSION_FACTORS[code]
    materialised = list(rows)
    grid = _sum(materialised, "grid") + _sum(materialised, "controlled")
    solar = _sum(materialised, "solar")
    days = len({row.get("day") for row in materialised})
    scale = 365.0 / days if days else 0.0
    grid_kg = grid * factor
    offset_kg = solar * factor
    return {
        "state": code,
        "factor": factor,
        "source": EMISSION_SOURCE,
        "days": days,
        "grid_kg": grid_kg,
        "offset_kg": offset_kg,
        "net_kg": grid_kg - offset_kg,
        "annual_grid_t": grid_kg * scale / 1000.0,
        "annual_offset_t": offset_kg * scale / 1000.0,
        "annual_net_t": (grid_kg - offset_kg) * scale / 1000.0,
    }


def _month_grid_and_bill(
    rows: list[Mapping[str, Any]], rates: Mapping[str, float]
) -> dict[str, dict[str, float]]:
    by_month: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        month = str(row.get("month") or "")
        if not month:
            continue
        by_month.setdefault(month, []).append(row)
    return {
        month: {
            "kwh": _sum(month_rows, "grid"),
            "bill": estimate_bill(month_rows, rates),
        }
        for month, month_rows in by_month.items()
    }


def compare_plans(
    rows: Iterable[Mapping[str, Any]],
    plans: Iterable[Mapping[str, Any]] | None = None,
    gst: float | None = None,
    current: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Score named plans on this usage.

    With ``current`` (the tariff the household is on now), the result also says
    what that tariff bills and how much the cheapest plan would save.
    """
    materialised = [dict(row) for row in rows]
    gst_rate = DEFAULT_TARIFF["gst"] if gst is None else float(gst)
    if gst_rate < 0:
        gst_rate = 0.0
    source_plans = list(DEFAULT_PLANS if plans is None else plans)
    base_windows = tou_windows(coerce_tariff(current) if current is not None else None)
    scored: list[dict[str, Any]] = []
    for plan in source_plans:
        name = str(plan.get("name") or "Plan")
        rates = coerce_tariff({**dict(plan), "gst": gst_rate})
        # Rows arrive tiered by the current tariff's windows (or the defaults);
        # a plan with different TOU windows bills the same kWh by its own.
        plan_rows = materialised if tou_windows(rates) == base_windows else retier(materialised, rates)
        bill = estimate_bill(plan_rows, rates)
        scored.append(
            {
                "name": name,
                "notes": list(plan.get("notes") or []),
                "plan_id": plan.get("plan_id"),
                "source": plan.get("source") or "gridscope",
                "tariff": rates,
                "bill": bill,
                "delta_vs_cheapest": 0.0,
                "winner": False,
            }
        )
    current_bill = None
    if current is not None:
        current_bill = estimate_bill(materialised, {**dict(current), "gst": gst_rate})
    if not scored:
        return {
            "plans": [],
            "cheapest": None,
            "current_bill": current_bill,
            "switch_saving": 0.0,
        }
    cheapest_bill = min(item["bill"] for item in scored)
    cheapest_index = next(
        index for index, item in enumerate(scored) if item["bill"] == cheapest_bill
    )
    for index, item in enumerate(scored):
        item["delta_vs_cheapest"] = item["bill"] - cheapest_bill
        item["winner"] = index == cheapest_index
    switch_saving = 0.0
    if current_bill is not None:
        switch_saving = max(0.0, current_bill - cheapest_bill)
    return {
        "plans": scored,
        "cheapest": scored[cheapest_index]["name"],
        "current_bill": current_bill,
        "switch_saving": switch_saving,
    }


def load_plans_file(path: str | Path) -> list[dict[str, Any]]:
    """Read plans from JSON: GridScope plans, or CDR plan details from retailers."""
    import json

    try:
        payload = json.loads(read_text_file(path))
    except json.JSONDecodeError as exc:
        raise GridScopeError(f"Plans file is not valid JSON: {exc.msg}.") from exc
    return parse_plans_payload(payload)


def _plan_record(name: str, item: Mapping[str, Any]) -> dict[str, Any]:
    rates = coerce_tariff(item)
    rates.pop("gst", None)
    record: dict[str, Any] = {"name": name, **rates}
    for key in ("notes", "source", "plan_id"):
        if item.get(key) is not None:
            record[key] = item[key]
    return record


def parse_plans_payload(payload: Any) -> list[dict[str, Any]]:
    """Plans from parsed JSON.

    Accepts GridScope's own format (a list, or {"plans": [...]}, of named rate
    sets) or Consumer Data Right plan details as retailers publish them (one
    detail, {"data": detail}, or a list of either). CDR plans are converted by
    gridscope.cdr; ones that cannot be read are skipped with the reason
    recorded, unless none can be read.
    """
    from gridscope.cdr import cdr_details, cdr_to_plan, looks_like_cdr

    if looks_like_cdr(payload):
        plans: list[dict[str, Any]] = []
        errors: list[str] = []
        for detail in cdr_details(payload):
            try:
                converted = cdr_to_plan(detail)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            plans.append(_plan_record(converted["name"], converted))
        if not plans:
            raise GridScopeError("No usable electricity plans: " + "; ".join(errors or ["empty file"]))
        if errors:
            plans[0].setdefault("notes", [])
            plans[0]["notes"] = list(plans[0]["notes"]) + [f"Skipped: {message}" for message in errors]
        return plans
    items = payload.get("plans") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        raise GridScopeError("Plans file needs a non-empty list of plans.")
    plans: list[dict[str, Any]] = []
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise GridScopeError(f"Plan {position} is not an object.")
        name = str(item.get("name") or "").strip()
        if not name:
            raise GridScopeError(f"Plan {position} needs a name.")
        plans.append(_plan_record(name, item))
    return plans


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None when (near) singular."""
    size = len(vector)
    a = [list(row) + [vector[index]] for index, row in enumerate(matrix)]
    scale = max((abs(a[index][index]) for index in range(size)), default=0.0) or 1.0
    for column in range(size):
        pivot = max(range(column, size), key=lambda r: abs(a[r][column]))
        if abs(a[pivot][column]) <= 1e-10 * scale:
            return None
        if pivot != column:
            a[column], a[pivot] = a[pivot], a[column]
        for r in range(column + 1, size):
            factor = a[r][column] / a[column][column]
            if factor != 0.0:
                for c in range(column, size + 1):
                    a[r][c] -= factor * a[column][c]
    solution = [0.0] * size
    for r in range(size - 1, -1, -1):
        total = a[r][size]
        for c in range(r + 1, size):
            total -= a[r][c] * solution[c]
        solution[r] = total / a[r][r]
    return solution


def _least_squares(features: list[list[float]], targets: list[float], columns: list[int]) -> list[float] | None:
    size = len(columns)
    normal = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for x, y in zip(features, targets):
        for i in range(size):
            xi = x[columns[i]]
            rhs[i] += xi * y
            for j in range(size):
                normal[i][j] += xi * x[columns[j]]
    return _solve_linear(normal, rhs)


TARIFF_FIT_NAMES = ("peak", "shoulder", "offpeak", "daily_supply", "export_credit")
TARIFF_FIT_MIN_CONFIDENT_DAYS = 30


def fit_tariff(rows: Iterable[Mapping[str, Any]], gst: float | None = None) -> dict[str, Any]:
    """Work out the tariff behind a file's bill column ("tariff detective").

    Each household-day with a bill becomes one equation:
        bill / (1 + gst) = peak*p + shoulder*s + offpeak*o + supply - export*e
    solved by least squares with every rate kept >= 0 (a negative estimate is
    pinned to 0 and the rest refitted). When the tiers are proportional (a
    file split 44/34/22 from one total) they cannot be told apart, so one
    blended energy rate is fitted instead; with no solar, the export credit is
    not estimable and is left out.
    """
    gst_rate = DEFAULT_TARIFF["gst"] if gst is None else max(0.0, float(gst))
    days: dict[tuple[str, str], list[Any]] = {}
    split_only = True
    for row in rows:
        if row.get("bill") is None:
            continue
        key = (str(row.get("household") or "Unknown"), str(row.get("day") or ""))
        entry = days.setdefault(key, [0.0, 0.0, 0.0, 0.0, 0.0])
        entry[0] += float(row.get("peak") or 0)
        entry[1] += float(row.get("shoulder") or 0)
        entry[2] += float(row.get("offpeak") or 0)
        entry[3] += float(row.get("solar") or 0)
        entry[4] += float(row["bill"])
        if row.get("tier_source") != "split":
            split_only = False
    if not days:
        return {"ok": False, "reason": "No bill column to fit."}
    ordered = [days[key] for key in sorted(days)]
    features = [[d[0], d[1], d[2], 1.0, -d[3], d[0] + d[1] + d[2]] for d in ordered]
    targets = [d[4] / (1.0 + gst_rate) for d in ordered]
    has_solar = any(d[3] > 0 for d in ordered)

    def columns_for(method: str) -> list[int]:
        energy = [0, 1, 2] if method == "tou" else [5]
        return energy + [3] + ([4] if has_solar else [])

    method = "blended" if split_only else "tou"
    columns = columns_for(method)
    pinned: list[int] = []
    coefficients: list[float] | None = None
    while True:
        if len(ordered) < len(columns) + 2:
            return {"ok": False, "reason": f"Need at least {len(columns) + 2} billed days to fit; found {len(ordered)}."}
        coefficients = _least_squares(features, targets, columns)
        if coefficients is None:
            if method == "tou":
                method = "blended"
                columns = [c for c in columns_for(method) if c not in pinned]
                continue
            return {"ok": False, "reason": "The bill column cannot be explained by tier usage."}
        worst = min(range(len(columns)), key=lambda i: coefficients[i])
        if coefficients[worst] >= 0:
            break
        pinned.append(columns[worst])
        columns = [c for c in columns if c != columns[worst]]
        if not columns:
            return {"ok": False, "reason": "No non-negative tariff fits these bills."}

    fitted = dict(zip(columns, coefficients))
    if method == "blended":
        blended = fitted.get(5, 0.0)
        energy_rates = (blended, blended, blended)
    else:
        energy_rates = (fitted.get(0, 0.0), fitted.get(1, 0.0), fitted.get(2, 0.0))
    tariff = {
        "peak": energy_rates[0],
        "shoulder": energy_rates[1],
        "offpeak": energy_rates[2],
        "daily_supply": fitted.get(3, 0.0),
        "export_credit": fitted.get(4, 0.0),
        "gst": gst_rate,
    }
    predicted = [
        sum(coefficient * x[column] for column, coefficient in zip(columns, coefficients)) * (1.0 + gst_rate)
        for x in features
    ]
    actual = [d[4] for d in ordered]
    mean_bill = sum(actual) / len(actual)
    ss_res = sum((a - p) ** 2 for a, p in zip(actual, predicted))
    ss_tot = sum((a - mean_bill) ** 2 for a in actual)
    names = {0: "peak", 1: "shoulder", 2: "offpeak", 3: "daily_supply", 4: "export_credit", 5: "energy"}
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    warnings: list[str] = []
    if len(ordered) < TARIFF_FIT_MIN_CONFIDENT_DAYS:
        warnings.append(
            f"Only {len(ordered)} billed days; treat the individual rates as rough."
        )
    if method == "tou" and not (tariff["peak"] >= tariff["shoulder"] >= tariff["offpeak"]):
        warnings.append(
            "The fitted rates are not ordered peak >= shoulder >= off-peak: the tiers move "
            "together in this file, so only the total is reliable."
        )
    if r2 < 0.98:
        warnings.append(f"The fit explains {r2 * 100:.1f}% of bill variation; other charges may apply.")
    if pinned:
        warnings.append(
            "Pinned at zero to keep rates non-negative: " + ", ".join(names[c] for c in pinned) + "."
        )
    return {
        "ok": True,
        "confidence": "high" if not warnings else "low",
        "warnings": warnings,
        "method": method,
        "days": len(ordered),
        "tariff": tariff,
        "export_fitted": has_solar and 4 in fitted,
        "pinned_zero": [names[c] for c in pinned],
        "r2": r2,
        "rmse": (ss_res / len(actual)) ** 0.5,
        "max_abs_error": max(abs(a - p) for a, p in zip(actual, predicted)),
        "mean_bill": mean_bill,
    }


def get_analysis(
    rows: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
    household: str | None = None,
    tou: bool = False,
    date_order: str = "dmy",
    dedupe: bool = False,
    plans: Iterable[Mapping[str, Any]] | None = None,
    battery: Mapping[str, Any] | None = None,
    ev: Mapping[str, Any] | None = None,
    state: str | None = DEFAULT_STATE,
) -> dict[str, Any]:
    rates = coerce_tariff(tariff)
    filtered = filter_household(rows, household)
    tou_applied = False
    tou_note = ""
    if tou:
        has_hour = any(row.get("hour") is not None for row in filtered)
        eligible = sum(
            1
            for row in filtered
            if row.get("tier_source") not in ("csv", "interval")
            and row.get("hour") is not None
        )
        interval_rows = any(row.get("tier_source") == "interval" for row in filtered)
        filtered = apply_tou(filtered, rates)
        if not has_hour:
            tou_note = "TOU skipped: no hour on every row."
        elif eligible == 0 and interval_rows:
            tou_note = "TOU windows are already applied to NEM12 interval data."
        elif eligible == 0:
            tou_note = "TOU skipped: this CSV already has peak/shoulder/offpeak columns."
        else:
            tou_applied = True
            tou_note = f"TOU applied to {eligible} rows."
    if dedupe:
        filtered = dedupe_rows(filtered)
    # Time-tiered rows follow this tariff's own TOU windows from here on.
    filtered = retier(filtered, rates)
    rows_by_month: dict[str, list[dict[str, Any]]] = {}
    rows_by_group: dict[str, list[dict[str, Any]]] = {}
    for row in filtered:
        rows_by_month.setdefault(row["month"], []).append(row)
        rows_by_group.setdefault(row["neighbourhood"], []).append(row)

    monthly = _aggregate(filtered, lambda row: row["month"])
    monthly.sort(key=lambda item: item["key"])
    for index, item in enumerate(monthly):
        item["tariff_bill"] = estimate_bill(rows_by_month[item["key"]], rates)
        if index == 0:
            item["mom_grid"] = None
            item["mom_bill"] = None
        else:
            prev = monthly[index - 1]
            item["mom_grid"] = float(item["grid"]) - float(prev["grid"])
            item["mom_bill"] = float(item["tariff_bill"]) - float(prev["tariff_bill"])

    groups = _aggregate(filtered, lambda row: row["neighbourhood"])
    groups.sort(key=lambda item: (-item["grid"], item["key"]))
    for item in groups:
        item["tariff_bill"] = estimate_bill(rows_by_group[item["key"]], rates)
        households = item["households"]
        item["kwh_per_household"] = (
            float(item["grid"]) / households if households else None
        )

    totals = get_totals(filtered, rates)
    plan_scores = compare_plans(filtered, plans=plans, gst=rates["gst"], current=rates)
    coverage = calendar_coverage(filtered)
    battery_options = {**DEFAULT_BATTERY, "cost_aud": None, **dict(battery or {})}
    ev_options = {**DEFAULT_EV, **dict(ev or {})}
    interval_rows = sum(1 for row in filtered if row.get("tier_source") == "interval")
    return {
        "rows": filtered,
        "monthly": monthly,
        "groups": groups,
        "daily": daily_series(filtered),
        "anomalies": get_anomalies(filtered),
        "recommendations": get_recommendations(totals, rates, plan_scores, interval=interval_rows > 0),
        "totals": totals,
        "heatmap": weekday_heatmap(filtered),
        "tariff": rates,
        "households": households_of(filtered),
        "household": household or "all",
        "plans": plan_scores,
        "source": {
            "format": "nem12" if interval_rows else "csv",
            "interval_rows": interval_rows,
            "hourly": any(row.get("hour") is not None for row in filtered),
            "controlled": any(row.get("controlled") is not None for row in filtered),
        },
        "tou": bool(tou),
        "tou_applied": tou_applied,
        "tou_note": tou_note,
        "coverage": coverage,
        "date_order": _normalise_date_order(date_order),
        "weekend": weekend_split(filtered, rates),
        "quality": data_quality(filtered),
        "what_if": what_if_peak_shift(filtered, rates, 0.10),
        "what_if_solar": what_if_solar_self(filtered, rates, 0.50),
        "what_if_battery": what_if_battery(
            filtered,
            rates,
            capacity_kwh=float(battery_options["capacity_kwh"]),
            efficiency=float(battery_options["efficiency"]),
            cost_aud=battery_options.get("cost_aud"),
        ),
        "what_if_ev": what_if_ev(
            filtered,
            rates,
            km_per_year=float(ev_options["km_per_year"]),
            kwh_per_100km=float(ev_options["kwh_per_100km"]),
            charger_kw=float(ev_options["charger_kw"]),
        ),
        "demand": demand_summary(filtered, rates),
        "emissions": emissions(filtered, state),
        "tariff_fit": fit_tariff(filtered, rates["gst"]),
    }


def compare_datasets(
    left: Iterable[Mapping[str, Any]],
    right: Iterable[Mapping[str, Any]],
    tariff: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    rates = coerce_tariff(tariff)
    left_rows = [dict(row) for row in left]
    right_rows = [dict(row) for row in right]
    if not left_rows or not right_rows:
        raise GridScopeError("Compare needs two non-empty datasets.")

    left_households = {row.get("household") for row in left_rows}
    right_households = {row.get("household") for row in right_rows}
    join = (
        "household_day"
        if len(left_households) > 1 and len(right_households) > 1
        else "day"
    )
    if join == "household_day":
        left_keys = {(row.get("household"), row["day"]) for row in left_rows}
        right_keys = {(row.get("household"), row["day"]) for row in right_rows}
        shared_keys = left_keys & right_keys
        shared = sorted({day for _, day in shared_keys})
        left_shared = [
            row for row in left_rows if (row.get("household"), row["day"]) in shared_keys
        ]
        right_shared = [
            row
            for row in right_rows
            if (row.get("household"), row["day"]) in shared_keys
        ]
    else:
        left_days = {row["day"] for row in left_rows}
        right_days = {row["day"] for row in right_rows}
        shared = sorted(left_days & right_days)
        shared_set = set(shared)
        left_shared = [row for row in left_rows if row["day"] in shared_set]
        right_shared = [row for row in right_rows if row["day"] in shared_set]

    left_totals = get_totals(left_rows, rates)
    right_totals = get_totals(right_rows, rates)
    left_shared_totals = get_totals(left_shared, rates) if left_shared else None
    right_shared_totals = get_totals(right_shared, rates) if right_shared else None
    left_months = _month_grid_and_bill(left_rows, rates)
    right_months = _month_grid_and_bill(right_rows, rates)
    monthly_delta = [
        {
            "month": month,
            "delta_kwh": right_months[month]["kwh"] - left_months[month]["kwh"],
            "delta_bill": right_months[month]["bill"] - left_months[month]["bill"],
        }
        for month in sorted(set(left_months) & set(right_months))
    ]

    def delta(right_value: float | None, left_value: float | None) -> float | None:
        if right_value is None or left_value is None:
            return None
        return right_value - left_value

    return {
        "join": join,
        "shared_days": len(shared),
        "shared_day_list": shared,
        "delta_kwh": right_totals["grid"] - left_totals["grid"],
        "delta_bill": right_totals["tariff_bill"] - left_totals["tariff_bill"],
        "delta_csv_bill": delta(right_totals["bill"], left_totals["bill"]),
        "shared_delta_kwh": (
            right_shared_totals["grid"] - left_shared_totals["grid"]
            if left_shared_totals and right_shared_totals
            else 0.0
        ),
        "shared_delta_bill": (
            right_shared_totals["tariff_bill"] - left_shared_totals["tariff_bill"]
            if left_shared_totals and right_shared_totals
            else 0.0
        ),
        "monthly_delta": monthly_delta,
        "left": left_totals,
        "right": right_totals,
    }


def _round_optional(value: Any, digits: int) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def analysis_table(analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Monthly analysis table used by CSV export."""
    table: list[dict[str, Any]] = []
    for item in analysis.get("monthly") or []:
        table.append(
            {
                "month": item["key"],
                "records": item["records"],
                "households": item["households"],
                "grid_kwh": round(float(item["grid"]), 3),
                "solar_kwh": round(float(item["solar"]), 3),
                "consumed_kwh": round(float(item["consumed"]), 3),
                "peak_kwh": round(float(item["peak"]), 3),
                "shoulder_kwh": round(float(item["shoulder"]), 3),
                "offpeak_kwh": round(float(item["offpeak"]), 3),
                "csv_bill": _round_optional(item["bill"], 2),
                "tariff_bill": _round_optional(item.get("tariff_bill"), 2),
                "mom_grid": _round_optional(item.get("mom_grid"), 3),
                "mom_bill": _round_optional(item.get("mom_bill"), 2),
            }
        )
    return table


def table_to_csv(rows: list[Mapping[str, Any]]) -> str:
    if not rows:
        return ""
    fieldnames = list(rows[0].keys())
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in fieldnames})
    return buffer.getvalue()


def serialise_analysis(analysis: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-safe analysis payload (no per-row dump unless small)."""
    return {
        "generated_by": f"gridscope {VERSION}",
        "tariff": analysis.get("tariff"),
        "household": analysis.get("household"),
        "households": analysis.get("households"),
        "totals": analysis.get("totals"),
        "monthly": analysis.get("monthly"),
        "groups": analysis.get("groups"),
        "anomalies": analysis.get("anomalies"),
        "recommendations": analysis.get("recommendations"),
        "heatmap": analysis.get("heatmap"),
        "plans": analysis.get("plans"),
        "tou": analysis.get("tou"),
        "tou_applied": analysis.get("tou_applied"),
        "tou_note": analysis.get("tou_note"),
        "coverage": analysis.get("coverage"),
        "date_order": analysis.get("date_order"),
        "weekend": analysis.get("weekend"),
        "quality": analysis.get("quality"),
        "what_if": analysis.get("what_if"),
        "what_if_solar": analysis.get("what_if_solar"),
        "what_if_battery": analysis.get("what_if_battery"),
        "what_if_ev": analysis.get("what_if_ev"),
        "demand": analysis.get("demand"),
        "emissions": analysis.get("emissions"),
        "tariff_fit": analysis.get("tariff_fit"),
        "source": analysis.get("source"),
        "daily": analysis.get("daily"),
    }
