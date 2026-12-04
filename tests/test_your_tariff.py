"""1.1 engine: custom TOU windows, re-tiering, and the tariff detective."""

from pathlib import Path

import pytest

from gridscope.analysis import (
    add_ev_load,
    apply_tou,
    coerce_tariff,
    compare_plans,
    estimate_bill,
    fit_tariff,
    get_analysis,
    load_csv,
    parse_energy_csv,
    parse_energy_text,
    retier,
    tou_bucket,
)

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = {"peak_start": 15, "peak_end": 21, "shoulder_start": 7, "shoulder_end": 23}


def nem12_flat_day(day, kwh_per_half_hour=0.5):
    values = ",".join(f"{kwh_per_half_hour:.3f}" for _ in range(48))
    return (
        "100,NEM12,202501010000,A,B\n200,6123456789,E1,1,E1,N1,M,KWH,30,\n"
        f"300,{day},{values},A,,,,\n900\n"
    )


def test_default_windows_match_the_old_fixed_rule():
    for hour in range(24):
        old = "peak" if 14 <= hour <= 19 else "shoulder" if 7 <= hour <= 13 or hour in (20, 21) else "offpeak"
        assert tou_bucket("Wed", hour) == old
        assert tou_bucket("Wed", hour, coerce_tariff(None)) == old
    assert tou_bucket("Sat", 17) == "offpeak"


def test_custom_windows_and_weekend_treatment():
    rates = coerce_tariff({**WINDOWS, "weekend_tier": "shoulder"})
    assert tou_bucket("Mon", 20, rates) == "peak"
    assert tou_bucket("Mon", 22, rates) == "shoulder"
    assert tou_bucket("Mon", 23, rates) == "offpeak"
    assert tou_bucket("Sun", 17, rates) == "shoulder"
    weekday_rule = coerce_tariff({"weekend_tier": "weekday"})
    assert tou_bucket("Sat", 17, weekday_rule) == "peak"


def test_window_coercion():
    rates = coerce_tariff({"peak_start": "16", "peak_end": 99, "weekend": "SHOULDER"})
    assert (rates["peak_start"], rates["peak_end"]) == (16, 24)
    assert rates["weekend_tier"] == "shoulder"
    inverted = coerce_tariff({"peak_start": 20, "peak_end": 18, "weekend_tier": "sometimes"})
    assert (inverted["peak_start"], inverted["peak_end"]) == (14, 20)
    assert inverted["weekend_tier"] == "offpeak"
    no_shoulder = coerce_tariff({"shoulder_start": 9, "shoulder_end": 9})
    assert tou_bucket("Tue", 9, no_shoulder) == "offpeak"


def test_retier_moves_interval_kwh_but_leaves_csv_tiers_alone():
    rows = parse_energy_text(nem12_flat_day("20250106"))  # Monday, 1 kWh an hour
    custom = retier(rows, WINDOWS)
    assert sum(row["peak"] for row in custom) == pytest.approx(6)  # 15:00-21:00
    assert sum(row["shoulder"] for row in custom) == pytest.approx(10)  # 7-15 and 21-23
    assert sum(row["offpeak"] for row in custom) == pytest.approx(8)
    assert sum(row["peak"] for row in rows) == pytest.approx(6)  # input untouched (14-20 default)
    csv_rows = parse_energy_csv("day,hour,peak_kwh,shoulder_kwh,offpeak_kwh\n2025-01-06,22,5,0,0\n")
    assert retier(csv_rows, WINDOWS)[0]["peak"] == pytest.approx(5)


def test_apply_tou_uses_the_tariff_windows_and_marks_rows():
    rows = parse_energy_csv("timestamp,grid_import_kwh\n2025-01-06T20:00,4\n")
    default = apply_tou(rows)
    assert default[0]["shoulder"] == pytest.approx(4)
    assert default[0]["tier_source"] == "tou"
    custom = apply_tou(rows, WINDOWS)
    assert custom[0]["peak"] == pytest.approx(4)


def test_bill_and_plans_follow_each_tariffs_windows():
    rows = parse_energy_text(nem12_flat_day("20250106"))
    analysis = get_analysis(rows, tariff={**WINDOWS, "peak": 0.5, "shoulder": 0.3, "offpeak": 0.1})
    expected_energy = 6 * 0.5 + 10 * 0.3 + 8 * 0.1
    assert analysis["totals"]["tariff_bill"] == pytest.approx((expected_energy + 1.10) * 1.1)
    assert sum(row["peak"] for row in analysis["rows"]) == pytest.approx(6)
    # Default plans keep the default 14-20 windows even though the rows came
    # back tiered by the custom tariff.
    flex = next(p for p in analysis["plans"]["plans"] if p["name"] == "Flex Saver")
    default_energy = 6 * 0.40 + 9 * 0.28 + 9 * 0.18
    assert flex["bill"] == pytest.approx((default_energy + 1.10) * 1.1)
    # A plan with its own windows bills by them.
    plan = {"name": "Late Peak", "peak": 0.5, "shoulder": 0.3, "offpeak": 0.1, "daily_supply": 1.1, **WINDOWS}
    scored = compare_plans(rows, plans=[plan])
    assert scored["plans"][0]["bill"] == pytest.approx((expected_energy + 1.10) * 1.1)


def test_ev_evening_charging_uses_the_tariffs_windows():
    rows = parse_energy_csv("day,peak_kwh,shoulder_kwh,offpeak_kwh\n2025-01-06,1,1,1\n")
    km = 365 * 100 / 17 * 5
    late_peak = coerce_tariff({"peak_start": 19, "peak_end": 23})
    adjusted, _ = add_ev_load(rows, "evening", km_per_year=km, tariff=late_peak)
    assert adjusted[0]["shoulder"] == pytest.approx(1 + 5)  # 18:00 is shoulder here


def _billed_days(rates, days=40, solar=True):
    lines = ["day,household_id,peak_kwh,shoulder_kwh,offpeak_kwh,solar_export_kwh,estimated_bill"]
    for index in range(days):
        peak = 5 + (index * 7) % 9 * 0.5
        shoulder = 4 + (index * 5) % 7 * 0.4
        offpeak = 3 + (index * 3) % 5 * 0.6
        export = (index * 11) % 6 * 0.8 if solar else 0.0
        bill = (
            peak * rates["peak"] + shoulder * rates["shoulder"] + offpeak * rates["offpeak"]
            + rates["supply"] - export * rates["export"]
        ) * 1.1
        lines.append(f"2025-03-{index % 28 + 1:02d},H-{index // 28},{peak},{shoulder},{offpeak},{export},{bill:.6f}")
    return parse_energy_csv("\n".join(lines))


def test_detective_recovers_known_rates():
    truth = {"peak": 0.47, "shoulder": 0.31, "offpeak": 0.17, "supply": 1.23, "export": 0.06}
    fit = fit_tariff(_billed_days(truth))
    assert fit["ok"] and fit["method"] == "tou" and fit["confidence"] == "high"
    for name, key in (("peak", "peak"), ("shoulder", "shoulder"), ("offpeak", "offpeak"),
                      ("daily_supply", "supply"), ("export_credit", "export")):
        assert fit["tariff"][name] == pytest.approx(truth[key], abs=1e-5)
    assert fit["r2"] == pytest.approx(1.0)
    assert fit["warnings"] == []


def test_detective_recovers_the_generated_sample():
    fit = get_analysis(load_csv(ROOT / "data" / "sample_energy_upload.csv"))["tariff_fit"]
    assert fit["days"] == 1460 and fit["confidence"] == "high"
    expected = {"peak": 0.41, "shoulder": 0.29, "offpeak": 0.19, "daily_supply": 1.05, "export_credit": 0.07}
    for name, value in expected.items():
        assert fit["tariff"][name] == pytest.approx(value, abs=0.002)


def test_detective_without_solar_leaves_export_out():
    truth = {"peak": 0.4, "shoulder": 0.3, "offpeak": 0.2, "supply": 1.0, "export": 0.0}
    fit = fit_tariff(_billed_days(truth, solar=False))
    assert fit["export_fitted"] is False
    assert fit["tariff"]["export_credit"] == 0.0
    assert fit["tariff"]["daily_supply"] == pytest.approx(1.0, abs=1e-5)


def test_detective_blends_split_tiers():
    lines = ["day,total_kwh,estimated_bill"]
    for index in range(20):
        total = 10 + index
        lines.append(f"2025-04-{index + 1:02d},{total},{(total * 0.3 + 0.9) * 1.1:.6f}")
    fit = fit_tariff(parse_energy_csv("\n".join(lines)))
    assert fit["method"] == "blended"
    assert fit["tariff"]["peak"] == fit["tariff"]["offpeak"] == pytest.approx(0.3, abs=1e-6)
    assert fit["tariff"]["daily_supply"] == pytest.approx(0.9, abs=1e-5)
    assert any("Only 20 billed days" in w for w in fit["warnings"])


def test_detective_pins_negative_rates_and_needs_enough_days():
    # Bills that fall as usage rises would need a negative rate.
    lines = ["day,total_kwh,estimated_bill"]
    for index in range(10):
        lines.append(f"2025-05-{index + 1:02d},{10 + index},{20 - index:.2f}")
    fit = fit_tariff(parse_energy_csv("\n".join(lines)))
    assert fit["ok"] and "energy" in fit["pinned_zero"]
    assert fit["tariff"]["peak"] == 0.0
    few = fit_tariff(parse_energy_csv("day,total_kwh,estimated_bill\n2025-01-01,10,4\n2025-01-02,11,4.2\n"))
    assert few["ok"] is False and "Need at least" in few["reason"]
    assert fit_tariff(parse_energy_csv("day,total_kwh\n2025-01-01,10\n"))["ok"] is False
