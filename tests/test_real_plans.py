"""1.2: Consumer Data Right plan import, controlled load, stepped blocks, no-peak weekends."""

import json
from pathlib import Path

import pytest

from gridscope.analysis import (
    GridScopeError,
    coerce_tariff,
    compare_plans,
    emissions,
    estimate_bill,
    get_analysis,
    load_csv,
    parse_energy_csv,
    parse_energy_text_details,
    parse_plans_payload,
    tou_bucket,
)
from gridscope.cdr import cdr_details, cdr_to_plan, looks_like_cdr, parse_time

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PLANS = json.loads((ROOT / "data" / "sample_cdr_plans.json").read_text(encoding="utf-8"))


def nem12_with_controlled_load(e2_suffix="E2"):
    """Monday: E1 0.5 kWh every half hour, E2 hot water 1.0 kWh 23:00-05:00, B1 export 0.2 midday."""
    def line(values):
        return ",".join(f"{v:.3f}" for v in values)

    e1 = [0.5] * 48
    e2 = [1.0 if i >= 46 or i < 10 else 0.0 for i in range(48)]
    b1 = [0.2 if 20 <= i < 30 else 0.0 for i in range(48)]
    return (
        "100,NEM12,202501010000,A,B\n"
        f"200,6123456789,E1{e2_suffix}B1,1,E1,N1,M1,KWH,30,\n300,20250106,{line(e1)},A,,,,\n"
        f"200,6123456789,E1{e2_suffix}B1,2,{e2_suffix},N2,M1,KWH,30,\n300,20250106,{line(e2)},A,,,,\n"
        f"200,6123456789,E1{e2_suffix}B1,1,B1,N1,M1,KWH,30,\n300,20250106,{line(b1)},A,,,,\n900\n"
    )


def detail(name, contract, plan_id="X@EME"):
    return {"planId": plan_id, "displayName": name, "brandName": "Test Retail", "electricityContract": contract}


def tou_contract(entries, supply="1.0000", fit=None):
    contract = {"tariffPeriod": [{"startDate": "01-01", "endDate": "12-31", "dailySupplyCharge": supply,
                                  "rateBlockUType": "timeOfUseRates", "timeOfUseRates": entries}]}
    if fit is not None:
        contract["solarFeedInTariff"] = fit
    return contract


def rate(price, volume=None):
    item = {"unitPrice": f"{price}", "measureUnit": "KWH"}
    if volume is not None:
        item["volume"] = volume
    return item


WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI"]
ALL_DAYS = WEEKDAYS + ["SAT", "SUN"]


def test_parse_time_formats():
    assert parse_time("15:00") == 900
    assert parse_time("1500") == 900
    assert parse_time("15:30:00") == 930
    assert parse_time("T07:00+10:00") == 420
    assert parse_time("23:59") == 1440
    assert parse_time("23:59:59") == 1440
    assert parse_time("noon") is None


def test_detects_and_unwraps_cdr_payloads():
    assert looks_like_cdr(SAMPLE_PLANS)
    assert len(cdr_details(SAMPLE_PLANS)) == 4
    single = SAMPLE_PLANS["data"]["plans"][0]
    assert looks_like_cdr({"data": single}) and looks_like_cdr(single) and looks_like_cdr([single])
    assert not looks_like_cdr([{"name": "Flat", "peak": 0.3}])
    assert not looks_like_cdr({"plans": [{"name": "Flat"}]})


def test_sample_plans_convert_with_honest_notes():
    plans = {plan["plan_id"]: plan for plan in parse_plans_payload(SAMPLE_PLANS)}
    flat = plans["EXAMPLE-FLAT-CL@EME"]
    assert flat["name"] == "Example Energy · Flat Saver + Hot Water"
    assert flat["peak"] == flat["offpeak"] == pytest.approx(0.295)
    assert flat["controlled_load"] == pytest.approx(0.165)
    assert flat["controlled_supply"] == pytest.approx(0.035)
    assert flat["export_credit"] == pytest.approx(0.05)
    assert flat["notes"] == [] and flat["source"] == "cdr"

    tou = plans["EXAMPLE-TOU@EME"]
    assert (tou["peak"], tou["shoulder"], tou["offpeak"]) == pytest.approx((0.42, 0.26, 0.17))
    assert (tou["peak_start"], tou["peak_end"], tou["shoulder_start"], tou["shoulder_end"]) == (15, 21, 7, 22)
    assert tou["weekend_tier"] == "no_peak"  # weekend shoulder 7-22, no weekend peak: fitted exactly
    assert not any("weekly hours differ" in note for note in tou["notes"])
    assert tou["export_credit"] == pytest.approx(0.04)  # the midday feed-in rate, not the evening one
    assert any("discount" in note for note in tou["notes"])

    demand = plans["SAMPLE-DEMAND@EME"]
    assert demand["demand_rate"] == pytest.approx(0.29)
    assert (demand["demand_start"], demand["demand_end"]) == (16, 21)
    assert demand["shoulder_start"] == demand["shoulder_end"]  # two-rate plan: no shoulder

    seasonal = plans["SAMPLE-SEASONAL@EME"]
    assert seasonal["blocks"] == [[10.0, pytest.approx(0.27)], [None, pytest.approx(0.31)]]
    assert seasonal["export_credit"] == pytest.approx(0.10)  # premium (closed) scheme skipped
    assert any("seasonal tariff periods" in note for note in seasonal["notes"])


def test_split_peak_windows_are_reported_not_hidden():
    entries = [
        {"type": "PEAK", "rates": [rate(0.5)], "timeOfUse": [
            {"days": WEEKDAYS, "startTime": "07:00", "endTime": "09:00"},
            {"days": WEEKDAYS, "startTime": "17:00", "endTime": "20:00"}]},
        {"type": "OFF_PEAK", "rates": [rate(0.2)], "timeOfUse": [
            {"days": WEEKDAYS, "startTime": "09:00", "endTime": "17:00"},
            {"days": WEEKDAYS, "startTime": "20:00", "endTime": "07:00"},
            {"days": ["SAT", "SUN"], "startTime": "00:00", "endTime": "23:59"}]},
    ]
    plan = cdr_to_plan(detail("Split peak", tou_contract(entries)))
    assert (plan["peak_start"], plan["peak_end"]) == (7, 20)
    assert any("40 of 168 weekly hours differ" in note for note in plan["notes"])


def test_differing_shoulder_rates_are_hour_weighted():
    entries = [
        {"type": "PEAK", "rates": [rate(0.5)], "timeOfUse": [{"days": WEEKDAYS, "startTime": "16:00", "endTime": "20:00"}]},
        {"type": "SHOULDER1", "rates": [rate(0.3)], "timeOfUse": [{"days": WEEKDAYS, "startTime": "07:00", "endTime": "16:00"}]},
        {"type": "SHOULDER2", "rates": [rate(0.24)], "timeOfUse": [{"days": WEEKDAYS, "startTime": "20:00", "endTime": "22:00"}]},
        {"type": "OFF_PEAK", "rates": [rate(0.15)], "timeOfUse": [
            {"days": WEEKDAYS, "startTime": "22:00", "endTime": "07:00"}, {"days": ["SAT", "SUN"], "startTime": "00:00", "endTime": "00:00"}]},
    ]
    plan = cdr_to_plan(detail("Two shoulders", tou_contract(entries)))
    assert plan["shoulder"] == pytest.approx((0.3 * 45 + 0.24 * 10) / 55)
    assert any("Shoulder rates differ" in note for note in plan["notes"])


def test_demand_controlled_and_fit_edge_cases():
    contract = {
        "tariffPeriod": [{"startDate": "01-01", "endDate": "12-31", "dailySupplyCharge": "1",
                          "rateBlockUType": "singleRate", "singleRate": {"rates": [rate(0.3)]},
                          "demandCharges": [{"amount": "9.1", "measureUnit": "KVA", "chargePeriod": "MONTH",
                                             "startTime": "17:00", "endTime": "20:30", "days": ALL_DAYS}]}],
        "controlledLoad": [{"rateBlockUType": "timeOfUseRates", "timeOfUseRates": [
            {"type": "SOLAR_SPONGE", "rates": [rate(0.08)]}, {"type": "OFF_PEAK", "rates": [rate(0.14)], "dailySupplyCharge": "0.02"}]}],
        "solarFeedInTariff": [{"tariffUType": "timeVaryingTariffs", "timeVaryingTariffs": [
            {"type": "PEAK", "rates": [rate(0.09)], "timeVariations": [{"days": ALL_DAYS, "startTime": "17:00", "endTime": "21:00"}]}]}],
    }
    plan = cdr_to_plan(detail("Edge", contract))
    assert plan["demand_rate"] == pytest.approx(9.1 * 12 / 365)
    assert (plan["demand_start"], plan["demand_end"]) == (17, 21)  # 20:30 rounds up to the hour
    assert plan["controlled_load"] == pytest.approx(0.14) and plan["controlled_supply"] == pytest.approx(0.02)
    assert plan["export_credit"] == pytest.approx(0.09)
    notes = " ".join(plan["notes"])
    for fragment in ("per kVA", "per month", "includes weekends", "off-peak rate", "no window covers midday"):
        assert fragment in notes


def test_unusable_plans_are_skipped_with_reasons():
    gas_only = {"planId": "GAS", "displayName": "Gas only", "gasContract": {}}
    good = SAMPLE_PLANS["data"]["plans"][0]
    plans = parse_plans_payload([gas_only, good])
    assert len(plans) == 1
    assert any("Skipped: Gas only: no electricity contract" in note for note in plans[0]["notes"])
    with pytest.raises(GridScopeError, match="No usable electricity plans"):
        parse_plans_payload([gas_only])


def test_stepped_blocks_bill_per_household_day():
    rows = parse_energy_csv(
        "day,household_id,total_kwh\n2025-01-06,A,15\n2025-01-06,B,6\n2025-01-07,A,12\n"
    )
    tariff = {"blocks": [[10, 0.2], [None, 0.4]], "daily_supply": 0, "gst": 0}
    # A day 1: 10*0.2 + 5*0.4; B: 6*0.2; A day 2: 10*0.2 + 2*0.4
    assert estimate_bill(rows, tariff) == pytest.approx(4.0 + 1.2 + 2.8)
    assert coerce_tariff({"blocks": [[10, 0.2], [5, 0.4]]})["blocks"] == [[10, 0.2], [None, 0.4]]
    assert coerce_tariff({"blocks": [["x", 0.2]]})["blocks"] is None


def test_no_peak_weekends():
    rates = coerce_tariff({"weekend_tier": "no_peak"})
    assert tou_bucket("Sat", 17, rates) == "shoulder"  # peak hours become shoulder
    assert tou_bucket("Sat", 9, rates) == "shoulder"
    assert tou_bucket("Sun", 23, rates) == "offpeak"
    assert tou_bucket("Mon", 17, rates) == "peak"


def test_nem12_controlled_load_channel():
    rows, meta = parse_energy_text_details(nem12_with_controlled_load())
    assert meta["controlled_channels"] == ["6123456789:E2"]
    assert sum(row["grid"] for row in rows) == pytest.approx(24.0)  # E1 only
    assert sum(row["controlled"] for row in rows) == pytest.approx(12.0)
    assert all(row["demand_kw"] == pytest.approx(1.0) for row in rows)  # E1 0.5 kWh / 30 min; E2 excluded
    general, meta_none = parse_energy_text_details(nem12_with_controlled_load(), controlled="none")
    assert meta_none["controlled_channels"] == []
    assert sum(row["grid"] for row in general) == pytest.approx(36.0)
    assert all("controlled" not in row for row in general)
    # Without an E1 channel nothing is treated as controlled load.
    lone, _ = parse_energy_text_details(nem12_with_controlled_load().replace(",E1,", ",E3,"))
    assert all("controlled" not in row for row in lone)


def test_controlled_load_billing_and_fallback():
    rows, _ = parse_energy_text_details(nem12_with_controlled_load())
    # Zero peak and shoulder rates keep E1's cost fixed so only the controlled load moves.
    base = {"peak": 0, "shoulder": 0, "offpeak": 0.2, "daily_supply": 0, "export_credit": 0, "gst": 0}
    with_cl = estimate_bill(rows, {**base, "controlled_load": 0.15, "controlled_supply": 0.05})
    without = estimate_bill(rows, {**base, "controlled_load": 0, "controlled_supply": 0})
    assert with_cl - without == pytest.approx(12 * 0.15 + 0.05)
    fallback = estimate_bill(rows, base)  # no controlled-load rate: billed at off-peak
    assert fallback - without == pytest.approx(12 * 0.2)
    analysis = get_analysis(rows, tariff={**base, "controlled_load": 0.15})
    assert analysis["totals"]["controlled"] == pytest.approx(12.0)
    assert analysis["source"]["controlled"] is True
    assert emissions(rows, "VIC")["grid_kg"] == pytest.approx((24 + 12) * 0.74)


def test_csv_controlled_load_column():
    rows = parse_energy_csv("day,grid_import_kwh,controlled_load_kwh\n2025-01-06,10,4\n")
    assert rows[0]["controlled"] == pytest.approx(4)
    assert rows[0]["grid"] == pytest.approx(10)


def test_cdr_plans_compete_on_real_data():
    plans = parse_plans_payload(SAMPLE_PLANS)
    scores = compare_plans(load_csv(ROOT / "data" / "sample_nem12.csv"), plans=plans, current=coerce_tariff(None))
    assert len(scores["plans"]) == 4
    assert all(item["source"] == "cdr" and item["plan_id"] for item in scores["plans"])
    seasonal = next(item for item in scores["plans"] if item["plan_id"] == "SAMPLE-SEASONAL@EME")
    assert seasonal["notes"]
    # The household exports a lot, so the 10c feed-in plan wins despite dearer usage.
    assert scores["cheapest"] == seasonal["name"]
