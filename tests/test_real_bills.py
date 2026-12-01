"""1.0 engine: demand charges, EV what-if, emissions."""

from pathlib import Path

import pytest

from gridscope.analysis import (
    EMISSION_FACTORS,
    GridScopeError,
    add_ev_load,
    coerce_tariff,
    demand_summary,
    emissions,
    estimate_bill,
    get_analysis,
    load_csv,
    parse_energy_csv,
    parse_energy_text,
    simulate_battery,
    what_if_ev,
)

ROOT = Path(__file__).resolve().parents[1]


def nem12_day(day, imports, interval=30):
    """One NMI, one day; ``imports`` is a list of kWh per interval."""
    count = 1440 // interval
    assert len(imports) == count
    return (
        "100,NEM12,202501010000,A,B\n"
        f"200,6123456789,E1,1,E1,N1,M,KWH,{interval},\n"
        f"300,{day}," + ",".join(f"{v:.3f}" for v in imports) + ",A,,,,\n900\n"
    )


def test_tariff_demand_fields_are_coerced():
    rates = coerce_tariff({"demand": "0.5", "demand_start": 16, "demand_end": 20})
    assert rates["demand_rate"] == pytest.approx(0.5)
    assert (rates["demand_start"], rates["demand_end"]) == (16, 20)
    clamped = coerce_tariff({"demand_start": -3, "demand_end": 99})
    assert (clamped["demand_start"], clamped["demand_end"]) == (0, 24)
    # An empty or inverted window falls back to the default 15-21.
    inverted = coerce_tariff({"demand_start": 20, "demand_end": 18})
    assert (inverted["demand_start"], inverted["demand_end"]) == (15, 21)


def test_nem12_rows_carry_the_hours_peak_interval_kw():
    imports = [0.2] * 48
    imports[36] = 1.5  # 18:00-18:30 at 3 kW
    imports[37] = 0.5  # 18:30-19:00 at 1 kW
    rows = parse_energy_text(nem12_day("20250106", imports))
    evening = next(row for row in rows if row["hour"] == 18)
    assert evening["grid"] == pytest.approx(2.0)
    assert evening["demand_kw"] == pytest.approx(3.0)
    night = next(row for row in rows if row["hour"] == 2)
    assert night["demand_kw"] == pytest.approx(0.4)


def test_demand_charge_uses_the_weekday_window_peak_per_month():
    imports = [0.2] * 48
    imports[36] = 1.5  # Monday 18:00, inside 15-21: 3 kW
    imports[4] = 2.5  # Monday 02:00, outside the window: 5 kW
    rows = parse_energy_text(nem12_day("20250106", imports))
    summary = demand_summary(rows, {"demand_rate": 0.5})
    assert summary["hourly"] is True
    assert summary["peak_kw"] == pytest.approx(3.0)
    month = summary["months"][0]
    assert (month["month"], month["day"], month["hour"], month["days"]) == ("2025-01", "2025-01-06", 18, 1)
    assert summary["charge"] == pytest.approx(0.5 * 3.0 * 1)
    without = estimate_bill(rows, {"demand_rate": 0})
    with_demand = estimate_bill(rows, {"demand_rate": 0.5})
    assert with_demand - without == pytest.approx(1.5 * 1.1)


def test_weekend_peaks_are_not_billed_and_daily_rows_carry_no_demand():
    weekend = parse_energy_text(nem12_day("20250104", [1.0] * 48))
    assert demand_summary(weekend, {"demand_rate": 1})["charge"] == pytest.approx(0)
    daily = parse_energy_csv("day,grid_import_kwh\n2025-01-06,30\n")
    summary = demand_summary(daily, {"demand_rate": 1})
    assert summary["hourly"] is False
    assert summary["charge"] == 0


def test_hourly_csv_demand_is_the_hours_total():
    text = (
        "date,time,grid_import_kwh\n"
        "2025-01-06,17:00,1.0\n"
        "2025-01-06,17:30,1.5\n"
        "2025-01-06,19:00,2.0\n"
    )
    summary = demand_summary(parse_energy_csv(text), {"demand_rate": 1})
    assert summary["peak_kw"] == pytest.approx(2.5)
    assert summary["months"][0]["hour"] == 17


def test_battery_trims_measured_demand():
    imports = [0.0] * 48
    imports[36] = 1.5
    rows = parse_energy_text(nem12_day("20250106", imports))
    rows[12]["solar"] = 2.0  # midday export to charge from
    adjusted, energy = simulate_battery(rows, capacity_kwh=5, efficiency=1.0)
    evening = next(row for row in adjusted if row["hour"] == 18)
    assert energy["delivered_kwh"] == pytest.approx(1.5)
    assert evening["demand_kw"] == pytest.approx(3.0 - 1.5)


def test_ev_modes_tier_and_solar_soak():
    text = (
        "day,peak_kwh,shoulder_kwh,offpeak_kwh,solar_export_kwh,grid_import_kwh\n"
        "2025-01-06,4,4,2,3,10\n"  # Monday
        "2025-01-11,4,4,2,10,10\n"  # Saturday
    )
    rows = parse_energy_csv(text)
    km = 365 * 100 / 17 * 5  # exactly 5 kWh a day at 17 kWh/100km
    evening, _ = add_ev_load(rows, "evening", km_per_year=km)
    assert evening[0]["peak"] == pytest.approx(4 + 5)  # weekday 18:00 is peak
    assert evening[1]["offpeak"] == pytest.approx(2 + 5)  # weekends are off-peak
    overnight, _ = add_ev_load(rows, "overnight", km_per_year=km)
    assert overnight[0]["offpeak"] == pytest.approx(2 + 5)
    solar, energy = add_ev_load(rows, "solar", km_per_year=km)
    assert solar[0]["solar"] == pytest.approx(0)  # 3 kWh soaked, 2 kWh overnight
    assert solar[0]["offpeak"] == pytest.approx(2 + 2)
    assert solar[1]["solar"] == pytest.approx(5)  # 5 of 10 kWh soaked, none bought
    assert energy["from_solar_kwh"] == pytest.approx(8)
    assert energy["from_grid_kwh"] == pytest.approx(2)
    assert rows[0]["peak"] == pytest.approx(4)  # inputs untouched
    with pytest.raises(GridScopeError, match="Unknown EV charging mode"):
        add_ev_load(rows, "whenever")


def test_what_if_ev_costs_and_best_mode():
    rows = parse_energy_csv(
        "day,peak_kwh,shoulder_kwh,offpeak_kwh,solar_export_kwh\n2025-01-06,4,4,2,0\n"
    )
    km = 365 * 100 / 17 * 5
    result = what_if_ev(rows, km_per_year=km)
    overnight = result["modes"]["overnight"]
    assert overnight["added_bill"] == pytest.approx(5 * 0.18 * 1.1)
    assert overnight["annual_aud"] == pytest.approx(5 * 0.18 * 1.1 * 365)
    km_in_data = km / 365
    assert overnight["per_100km_aud"] == pytest.approx(5 * 0.18 * 1.1 / (km_in_data / 100))
    assert result["modes"]["evening"]["added_bill"] == pytest.approx(5 * 0.40 * 1.1)
    assert result["best_mode"] == "overnight"  # no solar: solar-first falls back to overnight, tie -> overnight
    assert what_if_ev(rows, km_per_year=0)["best_mode"] is None


def test_evening_ev_charging_raises_demand_charges():
    rows = parse_energy_text(nem12_day("20250106", [0.2] * 48))
    tariff = {"demand_rate": 1.0}
    result = what_if_ev(rows, tariff, km_per_year=365 * 100 / 17 * 5, charger_kw=7.2)
    evening = result["modes"]["evening"]["added_bill"]
    overnight = result["modes"]["overnight"]["added_bill"]
    # Evening adds peak energy and 5 kW to the window's peak (0.4 kW -> 5.4 kW).
    assert evening - overnight == pytest.approx((5 * (0.40 - 0.18) + 1.0 * 5.0) * 1.1)


def test_emissions_by_state():
    rows = parse_energy_csv("day,grid_import_kwh,solar_export_kwh\n2025-01-06,10,4\n")
    result = emissions(rows, "vic")
    assert result["state"] == "VIC"
    assert result["factor"] == pytest.approx(0.74)
    assert result["grid_kg"] == pytest.approx(7.4)
    assert result["offset_kg"] == pytest.approx(2.96)
    assert result["annual_net_t"] == pytest.approx((7.4 - 2.96) * 365 / 1000)
    assert emissions(rows, "SA")["grid_kg"] == pytest.approx(2.1)
    assert set(EMISSION_FACTORS) >= {"NSW", "ACT", "VIC", "QLD", "SA", "WA", "TAS", "NT"}
    with pytest.raises(GridScopeError, match="Unknown state"):
        emissions(rows, "XX")


def test_analysis_includes_demand_ev_emissions_and_demand_recommendation():
    analysis = get_analysis(
        load_csv(ROOT / "data" / "sample_nem12.csv"),
        tariff={"demand_rate": 0.35},
        ev={"km_per_year": 15000},
        state="QLD",
    )
    assert analysis["demand"]["charge"] > 0
    assert analysis["totals"]["demand_charge"] == pytest.approx(analysis["demand"]["charge"])
    assert analysis["what_if_ev"]["km_per_year"] == pytest.approx(15000)
    assert analysis["what_if_ev"]["best_mode"] == "solar"
    assert analysis["emissions"]["state"] == "QLD"
    trim = next(item for item in analysis["recommendations"] if item["opportunity"] == "Trim the demand peak")
    assert trim["saving_aud"] == pytest.approx(0.2 * analysis["demand"]["charge"] * 1.1)
    # A battery helps more when it also shaves demand peaks.
    plain = get_analysis(load_csv(ROOT / "data" / "sample_nem12.csv"))
    assert analysis["what_if_battery"]["saving_aud"] > plain["what_if_battery"]["saving_aud"]
