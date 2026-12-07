"""Command-line interface: python3 -m gridscope path/to.csv --html out.html"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from gridscope.analysis import (
    DEFAULT_BATTERY,
    DEFAULT_EV,
    DEFAULT_STATE,
    DEFAULT_TARIFF,
    EMISSION_FACTORS,
    VERSION,
    GridScopeError,
    apply_tou,
    compare_datasets,
    dedupe_rows,
    filter_household,
    get_analysis,
    load_csv,
    load_plans_file,
    parse_energy_text_details,
    read_text_file,
    serialise_analysis,
)
from gridscope.report import write_html_report, write_tables


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m gridscope",
        description=(
            "Analyse a household energy CSV or a NEM12 smart-meter interval file "
            "without R."
        ),
    )
    parser.add_argument(
        "input", help="Path to a meter/billing CSV or a NEM12 file (detected automatically)"
    )
    parser.add_argument("--html", help="Write a studio HTML report to this path")
    parser.add_argument("--json", dest="json_path", help="Write analysis JSON to this path")
    parser.add_argument(
        "--tables",
        help="Directory for CSV tables (default: <html-dir>/tables when --html is set)",
    )
    parser.add_argument("--compare", help="Second CSV to compare against the primary file")
    parser.add_argument("--household", help="Restrict analysis to one household_id")
    parser.add_argument(
        "--date-order",
        choices=("dmy", "mdy", "auto"),
        default="dmy",
        help="How to read calendar dates such as 01/02/2025 (default: dmy)",
    )
    parser.add_argument("--tariff-peak", type=float, default=DEFAULT_TARIFF["peak"])
    parser.add_argument("--tariff-shoulder", type=float, default=DEFAULT_TARIFF["shoulder"])
    parser.add_argument("--tariff-offpeak", type=float, default=DEFAULT_TARIFF["offpeak"])
    parser.add_argument(
        "--tariff-export",
        type=float,
        default=DEFAULT_TARIFF["export_credit"],
        help="Solar export credit in AUD/kWh",
    )
    parser.add_argument(
        "--tariff-supply",
        type=float,
        default=DEFAULT_TARIFF["daily_supply"],
        help="Daily supply charge in AUD/day",
    )
    parser.add_argument(
        "--tariff-gst",
        type=float,
        default=DEFAULT_TARIFF["gst"],
        help="GST rate applied to energy + supply - export (default: 0.10)",
    )
    parser.add_argument(
        "--tariff-demand",
        type=float,
        default=DEFAULT_TARIFF["demand_rate"],
        help="Demand charge in AUD per kW per day on each month's weekday-window peak (default: 0)",
    )
    parser.add_argument(
        "--demand-window",
        default=f"{int(DEFAULT_TARIFF['demand_start'])}-{int(DEFAULT_TARIFF['demand_end'])}",
        help="Weekday demand window as START-END hours (default: 15-21)",
    )
    parser.add_argument(
        "--peak-window",
        default=f"{int(DEFAULT_TARIFF['peak_start'])}-{int(DEFAULT_TARIFF['peak_end'])}",
        help="Weekday peak hours as START-END for your tariff (default: 14-20)",
    )
    parser.add_argument(
        "--shoulder-window",
        default=f"{int(DEFAULT_TARIFF['shoulder_start'])}-{int(DEFAULT_TARIFF['shoulder_end'])}",
        help="Weekday shoulder hours as START-END, outside peak (default: 7-22)",
    )
    parser.add_argument(
        "--weekend",
        choices=("offpeak", "shoulder", "peak", "weekday", "no_peak"),
        default=DEFAULT_TARIFF["weekend_tier"],
        help="How weekends are tiered (default: offpeak; 'weekday' = same as weekdays; "
        "'no_peak' = shoulder hours apply, no peak)",
    )
    parser.add_argument(
        "--tariff-controlled",
        type=float,
        default=None,
        help="Controlled-load rate in AUD/kWh (default: the off-peak rate)",
    )
    parser.add_argument(
        "--tariff-controlled-supply",
        type=float,
        default=DEFAULT_TARIFF["controlled_supply"],
        help="Controlled-load daily supply in AUD/day (default: 0)",
    )
    parser.add_argument(
        "--no-controlled-load",
        action="store_true",
        help="Bill NEM12 E2+ channels as general usage instead of controlled load",
    )
    parser.add_argument(
        "--use-fitted-tariff",
        action="store_true",
        help="Bill with the rates fitted from the file's bill column (tariff detective)",
    )
    parser.add_argument(
        "--tou",
        action="store_true",
        help="Retier grid kWh from hour using NSW-style weekday windows",
    )
    parser.add_argument(
        "--plans",
        action="store_true",
        help="Compare Flex Saver / Solar Plus / Flat Comfort on this usage",
    )
    parser.add_argument(
        "--plans-file",
        help="JSON list of retailer offers to score instead of the three built-in plans",
    )
    parser.add_argument(
        "--dedupe",
        action="store_true",
        help="Sum duplicate (household, day, hour) rows before analysis",
    )
    parser.add_argument(
        "--battery-kwh",
        type=float,
        default=DEFAULT_BATTERY["capacity_kwh"],
        help="Usable battery capacity for the battery what-if (default: 10)",
    )
    parser.add_argument(
        "--battery-efficiency",
        type=float,
        default=DEFAULT_BATTERY["efficiency"],
        help="Battery round-trip efficiency, 0-1 (default: 0.90)",
    )
    parser.add_argument(
        "--battery-cost",
        type=float,
        default=None,
        help="Installed battery cost in AUD; adds a payback estimate",
    )
    parser.add_argument(
        "--ev-km",
        type=float,
        default=DEFAULT_EV["km_per_year"],
        help="Kilometres a year for the EV what-if (default: 12000; 0 to skip)",
    )
    parser.add_argument(
        "--ev-kwh-per-100km",
        type=float,
        default=DEFAULT_EV["kwh_per_100km"],
        help="EV consumption in kWh per 100 km (default: 17)",
    )
    parser.add_argument(
        "--state",
        type=str.upper,
        choices=tuple(EMISSION_FACTORS),
        default=DEFAULT_STATE,
        help="Grid for emission factors (default: NSW)",
    )
    parser.add_argument("--version", action="version", version=f"GridScope {VERSION}")
    return parser


def _print_summary(analysis: dict, comparison: dict | None, source: dict | None = None) -> None:
    totals = analysis["totals"]
    weekend = analysis.get("weekend") or {}
    quality = analysis.get("quality") or {}
    print(f"GridScope {VERSION}")
    if source and source.get("format") == "nem12":
        nmis = ", ".join(source.get("nmis") or []) or "unknown NMI"
        print(f"Source      NEM12 · {source.get('interval_minutes')}-min intervals · {nmis}")
        if source.get("controlled_channels"):
            channels = ", ".join(label.split(":", 1)[1] for label in source["controlled_channels"])
            print(
                f"Controlled  {float(totals.get('controlled') or 0):.1f} kWh on {channels} "
                f"(${float(totals.get('controlled_charge') or 0):.2f} ex GST)"
            )
    print(f"Records     {totals['records']}")
    print(f"Days        {totals['days']}")
    print(f"Households  {totals['households']}")
    print(f"Grid kWh    {totals['grid']:.1f}")
    print(f"Solar kWh   {totals['solar']:.1f}")
    print(f"Supply      ${totals['supply_charge']:.2f}")
    print(f"GST         ${totals['gst_amount']:.2f}")
    print(f"Ex GST      ${totals['tariff_bill_ex_gst']:.2f}")
    print(f"Tariff bill ${totals['tariff_bill']:.2f}")
    cost = totals.get("cost_per_kwh")
    if cost is not None:
        print(f"Cost/kWh    ${float(cost):.3f}")
    cheapest = (analysis.get("plans") or {}).get("cheapest")
    if cheapest:
        print(f"Cheapest    {cheapest}")
    if weekend:
        print(
            f"Weekday     {weekend.get('weekday_kwh', 0):.1f} kWh / "
            f"${float(weekend.get('weekday_bill') or 0):.2f}"
        )
        print(
            f"Weekend     {weekend.get('weekend_kwh', 0):.1f} kWh / "
            f"${float(weekend.get('weekend_bill') or 0):.2f}"
        )
    if quality.get("duplicate_keys") or quality.get("negative_energy"):
        print(
            f"Quality     {quality.get('duplicate_keys', 0)} duplicate reading(s), "
            f"{quality.get('negative_energy', 0)} negative row(s)"
        )
    if quality.get("estimated_intervals") or quality.get("missing_intervals"):
        print(
            f"Intervals   {quality.get('estimated_intervals', 0)} estimated/substituted, "
            f"{quality.get('missing_intervals', 0)} missing"
        )
    switch = float((analysis.get("plans") or {}).get("switch_saving") or 0)
    if switch > 0.005:
        print(f"Switch save ${switch:.2f}")
    demand = analysis.get("demand") or {}
    if float(demand.get("rate") or 0) > 0:
        if demand.get("hourly"):
            print(
                f"Demand      ${float(totals.get('demand_charge') or 0):.2f} "
                f"(peak {float(demand.get('peak_kw') or 0):.2f} kW, weekdays "
                f"{demand.get('start')}-{demand.get('end')}h)"
            )
        else:
            print("Demand      not billed: daily data has no time of day")
    ev = analysis.get("what_if_ev") or {}
    if ev.get("best_mode"):
        modes = ev["modes"]
        print(
            f"EV          {float(ev['km_per_year']):,.0f} km/yr: "
            + " · ".join(
                f"{name} ${float(modes[name]['annual_aud']):.0f}/yr"
                for name in ("overnight", "solar", "evening")
            )
        )
    footprint = analysis.get("emissions") or {}
    if footprint:
        print(
            f"Emissions   {float(footprint['annual_grid_t']):.2f} t CO2-e/yr from the grid "
            f"({footprint['state']} {float(footprint['factor']):.2f} kg/kWh), "
            f"solar export offsets {float(footprint['annual_offset_t']):.2f} t"
        )
    fit = analysis.get("tariff_fit") or {}
    if fit.get("ok"):
        rates = fit["tariff"]
        energy = (
            f"energy ${rates['peak']:.3f}"
            if fit["method"] == "blended"
            else f"peak ${rates['peak']:.3f} · shoulder ${rates['shoulder']:.3f} · off-peak ${rates['offpeak']:.3f}"
        )
        feed_in = f" · feed-in ${rates['export_credit']:.3f}" if fit["export_fitted"] else ""
        print(
            f"Fitted      {energy} · supply ${rates['daily_supply']:.3f}/day{feed_in} "
            f"(R² {fit['r2']:.3f}, {fit['confidence']} confidence, {fit['days']} days)"
        )
    battery = analysis.get("what_if_battery") or {}
    if battery.get("capacity_kwh"):
        line = (
            f"Battery     {battery['capacity_kwh']:.1f} kWh saves "
            f"${float(battery.get('saving_aud') or 0):.2f} "
            f"(${float(battery.get('annual_saving_aud') or 0):.0f}/yr annualised)"
        )
        if battery.get("payback_years") is not None:
            line += f", payback {float(battery['payback_years']):.1f} yr"
        print(line)
    if comparison is not None:
        print(f"Shared days {comparison['shared_days']}")
        print(f"Δ kWh       {comparison['delta_kwh']:.1f}")
        print(f"Δ bill      ${comparison['delta_bill']:.2f}")


def _print_plans(plans: dict) -> None:
    rows = (plans or {}).get("plans") or []
    if not rows:
        return
    print("Plans")
    width = max(13, max(len(str(item["name"])) for item in rows))
    for item in rows:
        mark = "*" if item.get("winner") else " "
        print(
            f"{mark} {item['name']:<{width}} ${item['bill']:.2f}  "
            f"Δ ${item['delta_vs_cheapest']:.2f}"
        )
        for note in item.get("notes") or []:
            print(f"    · {note}")
    cheapest = (plans or {}).get("cheapest")
    if cheapest:
        print(f"Cheapest     {cheapest}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    def window(value: str, flag: str, example: str) -> tuple[float, float]:
        try:
            start, end = (float(part) for part in value.split("-", 1))
        except ValueError:
            parser.error(f"{flag} must look like {example}")
        return start, end

    demand_start, demand_end = window(args.demand_window, "--demand-window", "15-21")
    peak_start, peak_end = window(args.peak_window, "--peak-window", "14-20")
    shoulder_start, shoulder_end = window(args.shoulder_window, "--shoulder-window", "7-22")
    tariff = {
        "demand_rate": args.tariff_demand,
        "demand_start": demand_start,
        "demand_end": demand_end,
        "peak_start": peak_start,
        "peak_end": peak_end,
        "shoulder_start": shoulder_start,
        "shoulder_end": shoulder_end,
        "weekend_tier": args.weekend,
        "controlled_load": args.tariff_controlled,
        "controlled_supply": args.tariff_controlled_supply,
        "peak": args.tariff_peak,
        "shoulder": args.tariff_shoulder,
        "offpeak": args.tariff_offpeak,
        "export_credit": args.tariff_export,
        "daily_supply": args.tariff_supply,
        "gst": args.tariff_gst,
    }

    try:
        input_path = Path(args.input)
        source_text = read_text_file(input_path)
        rows, source = parse_energy_text_details(
            source_text,
            date_order=args.date_order,
            controlled="none" if args.no_controlled_load else "auto",
        )
        plans = load_plans_file(args.plans_file) if args.plans_file else None
        if args.use_fitted_tariff:
            from gridscope.analysis import fit_tariff

            fit = fit_tariff(rows, tariff["gst"])
            if not fit.get("ok"):
                raise GridScopeError(f"Cannot fit a tariff: {fit.get('reason')}")
            fitted = dict(fit["tariff"])
            if not fit["export_fitted"]:
                fitted.pop("export_credit", None)
            tariff.update(fitted)
        analysis = get_analysis(
            rows,
            tariff=tariff,
            household=args.household,
            tou=args.tou,
            date_order=args.date_order,
            dedupe=args.dedupe,
            plans=plans,
            battery={
                "capacity_kwh": args.battery_kwh,
                "efficiency": args.battery_efficiency,
                "cost_aud": args.battery_cost,
            },
            ev={"km_per_year": args.ev_km, "kwh_per_100km": args.ev_kwh_per_100km},
            state=args.state,
        )
        comparison = None
        if args.compare:
            compare_rows = load_csv(args.compare, date_order=args.date_order)
            if args.household:
                filtered = filter_household(compare_rows, args.household)
                if filtered:
                    compare_rows = filtered
            if args.tou:
                compare_rows = apply_tou(compare_rows)
            if args.dedupe:
                compare_rows = dedupe_rows(compare_rows)
            comparison = compare_datasets(analysis["rows"], compare_rows, tariff)

        html_path = Path(args.html) if args.html else None
        tables_dir = Path(args.tables) if args.tables else None
        if html_path is not None and tables_dir is None:
            tables_dir = html_path.parent / "tables"

        if html_path is not None:
            if not html_path.is_absolute():
                html_path = (Path.cwd() / html_path).resolve()
            write_html_report(
                analysis,
                html_path,
                source_csv=source_text,
                source_label=input_path.name,
                compare=comparison,
                tables_dir=tables_dir,
            )
            print(f"Wrote report: {html_path}")

        if tables_dir is not None and html_path is None:
            written = write_tables(analysis, tables_dir)
            for path in written:
                print(f"Wrote table: {path}")

        if args.json_path:
            payload = serialise_analysis(analysis)
            payload["source"] = {**(analysis.get("source") or {}), **source}
            if comparison is not None:
                payload["compare"] = comparison
            json_path = Path(args.json_path)
            json_path.parent.mkdir(parents=True, exist_ok=True)
            json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"Wrote JSON: {json_path}")

        _print_summary(analysis, comparison, source)
        if args.plans:
            _print_plans(analysis.get("plans") or {})

        if tables_dir is not None and html_path is not None:
            print(f"Wrote tables: {tables_dir}")
        return 0
    except GridScopeError as exc:
        print(f"gridscope: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"gridscope: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
