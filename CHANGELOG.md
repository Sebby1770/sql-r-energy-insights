# Changelog

All notable changes to GridScope Studio are documented in this file.

## [1.2.1] - 2026-12-14

### Added
- **"A new version is ready" prompt.** The offline studio serves returning visitors its cached copy first, so right after a deploy they saw the previous version once. When a new deploy's service worker takes over a page that was already open, a banner now offers **Reload**, with **Later** to dismiss. It never reloads on its own, because that would throw away a file you've loaded, and it says so when one is loaded. First visits never see it, and tabs left open check for updates when you switch back to them. Verified with a real deploy-while-open in the browser.

## [1.2.0] - 2026-12-07

The real-plans release: compare actual retailer offers, published in the Consumer Data Right format, on your own data, and bill controlled-load hot water correctly.

### Added
- **CDR plan import** (`gridscope/cdr.py`; browser `cdrToPlan` / `parsePlansPayload`). It reads Consumer Data Right `EnergyPlanDetail` files: a single detail, a `{"data": …}` response, or lists of either.
  - TOU windows are fitted to the plan's weekly tier map, and any mismatched hours are reported. Shoulder rates are hour-weighted.
  - Stepped single rates are billed in daily blocks.
  - Feed-in uses the retailer scheme's midday rate.
  - Supply, demand (per day, or per month converted) and controlled-load rates are read.
  - Anything approximated becomes a note on the plan.
  - CLI `--plans-file` accepts CDR files and `--plans` prints the notes. The studio has **Load plans** and **Try sample retailer plans**, with notes on each card. Sample: `data/sample_cdr_plans.json`, four plans from fictional retailers.
- **Controlled load.**
  - NEM12 `E2`+ channels alongside `E1` become `controlled` kWh, kept out of grid, tiers and demand.
  - Controlled load is billed at `controlled_load` $/kWh (the off-peak rate if unset) plus `controlled_supply` $/day.
  - It counts in emissions. CSVs can carry a `controlled_load_kwh` column.
  - CLI `--tariff-controlled`, `--tariff-controlled-supply`, `--no-controlled-load`; studio fields and a toggle.
- **Stepped (block) tariffs:** `blocks: [[kWh per day, $/kWh], …, [null, $/kWh]]`, billed per household-day.
- **`no_peak` weekends:** weekends follow the shoulder hours, with no peak.
- Golden parity grows to 16 cases. The CDR conversion itself runs in both engines, on the NEM12 and daily samples and a controlled-load NEM12 file.

### Fixed
- `optional_number(0)` / `optionalNumber(0)` returned "missing", because `value or ""` treated a real zero as empty. A $0 controlled-load or block rate would have been ignored.

## [1.1.0] - 2026-12-04

The your-tariff release: GridScope fits the tariff behind your bills, bills interval data by your retailer's own time-of-use windows, and shows where every dollar goes.

### Added
- **Tariff detective.** `fit_tariff()` solves the household-day bill column for peak, shoulder, off-peak, supply and feed-in rates by non-negative least squares. It falls back to a blended rate when the tiers are proportional, and leaves feed-in out when nothing was exported. It reports R², RMSE, the largest error, a confidence level and plain-English warnings. On the generated sample it recovers the exact rates the bills were made from. `analysis.tariff_fit`; the CLI prints a "Fitted" line and `--use-fitted-tariff` bills with it; the studio card has **Use these rates**.
- **Your TOU windows.** Tariffs and plans take `peak_start`/`peak_end`, `shoulder_start`/`shoulder_end` and `weekend_tier` (`offpeak`, `shoulder`, `peak`, `weekday`). The defaults reproduce the old fixed windows exactly. NEM12 and TOU-applied rows are re-tiered by the tariff (`retier()`), and each plan in the comparison bills by its own windows. The EV what-if tiers charging by them too. CLI `--peak-window`, `--shoulder-window`, `--weekend`; studio fields; scenario links carry them.
- **Where the bill goes:** a waterfall of each tier's energy, supply, demand, feed-in credit and GST up to the total.
- Golden parity grows to 13 cases: custom windows with weekend shoulder and a plan with its own windows, custom TOU on hourly data, and a low-confidence tariff fit. The fitted rates are compared number by number.

### Changed
- `apply_tou` marks rows `tier_source: "tou"` so later re-tiering knows their tiers came from the clock.

### Fixed
- **Daily supply is charged per household-day.** It was charged once per calendar day for the whole file, so multi-household files were under-billed. On the four-household sample that was $1,265 a year. The detective exposed it: billing with the fitted rates now reproduces the file's own bills to within 0.1%. Single-household results are unchanged.

## [1.0.0] - 2026-12-01

The real-bills release. GridScope now prices demand tariffs, answers "what would an EV cost me, and when should I charge it?", reports emissions, shares scenarios, and works offline.

### Added
- **Demand charges.** Tariffs and plans take `demand_rate` ($/kW/day) and a weekday window (`demand_start`/`demand_end`, default 15–21). Each household-month is billed on its highest demand in the window, times the days of data that month. NEM12 rows now carry `demand_kw`, the busiest interval in each hour scaled to kW, and hourly CSVs use the hour's kWh. `demand_summary()`, `totals.demand_charge`, `analysis.demand`, CLI `--tariff-demand` and `--demand-window`, studio fields and a callout naming the month's peak. A "Trim the demand peak" recommendation prices a 20% lower peak. The battery what-if now trims the demand it discharges into.
- **EV what-if.** `what_if_ev()` / `add_ev_load()` add one EV per household and bill overnight (01:00), solar-first (soak up export, then overnight) and evening (18:00) charging. Each reports the added cost per year and per 100 km and how much came from your own solar, and the cheapest habit is marked. Evening charging also raises that hour's demand by up to the charger's kW. CLI `--ev-km` and `--ev-kwh-per-100km`; studio card with a 0–40,000 km slider.
- **Emissions.** `emissions()` uses the NGA Factors 2026 scope 2 grid factors by state (NT from the 2025 edition), crediting exported solar at the same factor. CLI `--state`; studio grid selector and metrics.
- **Scenario links.** The studio's "Copy scenario link" encodes tariff, demand, battery, EV, state and parsing settings, never data, in the URL fragment. Opening the link restores them.
- **Offline studio.** A web manifest, icon and service worker cache the studio and samples. `scripts/build_site.py` stamps the cache name with a hash of the shipped files so deploys never serve stale assets.
- Golden parity grows to 10 cases: a NEM12 demand tariff with an EV and battery, hourly demand in SA, and demand ignored on daily data. Demand, EV and emissions are compared number by number.

### Changed
- Charts read the active theme's colours, so daylight mode draws them in the daylight palette.
- JSON export and copy summary include EV, demand and emissions. The Python report's live studio receives the CLI's EV and state settings.
- Theme storage is wrapped so private windows that refuse `localStorage` still work.

## [0.9.0] - 2026-11-22

The smart-meter release: GridScope now reads the interval files Australian
retailers and distributors actually hand out, scores unusual days robustly, and
answers "would a battery pay for itself?".

### Added
- **NEM12 intake.** `python3 -m gridscope your-nem12.csv`, the studio file picker and drag-and-drop all detect AEMO NEM12 files from the first line. 100/200/300/400/900 records; `E*` import and `B*` export channels; Wh/kWh/MWh; 1–60 minute intervals. Intervals roll up to hourly rows tiered with the TOU windows (`tier_source: "interval"`). Estimated/substituted intervals (including `V` days resolved through 400 records) and missing intervals are counted in data quality. Times are NEM market time (AEST, no daylight saving).
- **Battery what-if.** One battery per household, run in time order: charge from solar that would have been exported, discharge into import (peak, then shoulder, then off-peak) with round-trip losses. Reports the GST-inclusive saving, annualised saving, cycles per battery and, given an installed cost, payback years. CLI `--battery-kwh`, `--battery-efficiency`, `--battery-cost`; studio capacity slider and cost field.
- **Plan switch saving.** Plan comparison now bills the current tariff too and reports `switch_saving`; a quantified "Switch to <plan>" recommendation joins the savings list. Score your own retailer offers with `--plans-file offers.json`.
- **Daily trace** chart with unusual days marked, a source badge (NEM12 interval length, NMI, estimated intervals), a NEM12 sample loader, and method / z-score columns in the unusual-days table.
- `time` / `interval_time` columns (`13:30`, `1:30 pm`) for generic interval CSVs.
- `analysis["daily"]` (per-day grid, solar and consumed) and `analysis["source"]` in the JSON export; `py_daily.csv` and `py_battery.csv` tables.
- Realistic samples generated by `scripts/make_samples.py`: a year of daily readings for four households with planted events, and a year of 30-minute NEM12 data. `--check` keeps the checked-in files reproducible.
- Golden parity tests run seven cases (daily, NEM12, hourly, filtered, custom plans, dedupe) through the Python and browser engines and compare every number.
- The GitHub Pages site is assembled by `scripts/build_site.py` from the same studio panel the reports use, instead of a hand-copied duplicate.

### Changed
- **Anomaly detection** is scored on household-day totals against a seasonal baseline: the same household within ±15 days. With at least 7 days in the window and a non-zero MAD it uses the modified z-score (`0.6745 × (x − median) / MAD`, flagged at |z| ≥ 3.5); short or flat series fall back to the 1.5× / 0.5× ratio rule against the median. The old rule compared each row with a mean, which the spikes themselves dragged upward, flagged size differences between households, and on interval data flagged individual hours. Each flag now carries `method` and `z_score`.
- Duplicate detection and `--dedupe` key on (household, day, hour). Hourly files are no longer reported as duplicates of themselves, and dedupe no longer collapses a day of hourly readings into one row.
- The data sample at `data/sample_energy_upload.csv` is now the generated year (1,460 rows). The previous 18-row file lives on as `tests/fixtures/legacy_sample.csv` for the exact-value tests.
- Heatmap and per-month / per-group bills are built in a single pass (interval files made the old triple loop slow).

### Fixed
- The R pipeline failed on current SQLite (3.54 drops the CSV header when `-header` precedes `-csv`), so `make demo` crashed in the plan chart; CI hid it behind `continue-on-error`. SQLite stderr is now captured separately instead of being spliced into query results.
- Browser and Python engines disagreed on tie-breaking when two groups had equal grid import, and on fractional hour values (`13.5` rounded vs truncated).

## [0.8.0] - 2026-08-31

### Changed
- Studio visual identity: night switchyard (copper traces, phosphor readouts, bay-labelled consoles). Dark by default with a Daylight mode. GitHub Pages and Python HTML reports share the same skin.

## [0.7.0] - 2026-08-31

### Added
- GitHub Pages studio at https://sebby1770.github.io/sql-r-energy-insights/ (sample CSV loads on first visit).
- Drag-and-drop one CSV to analyse, or two to compare.
- Copy a short bill summary and print the current bill.

## [0.6.1] - 2026-08-31

### Added
- CLI always prints a human summary (bill, cost/kWh, cheapest plan, weekday/weekend) even when writing HTML or JSON.

## [0.6.0] - 2026-08-31

### Added
- Totals `cost_per_kwh` (`tariff_bill / consumed`, else null). Studio metric card.
- Solar self-consumption what-if: `what_if_solar_self` estimates GST-inclusive saving without mutating rows (`fraction * solar * max(0, shoulder − export) * (1+gst)`). Analysis includes a 50% default (`what_if_solar`); studio slider 0–100% rebills live.
- `dedupe_rows`: merge duplicate `(household, day)` keys by summing energy (and bill when both present). `get_analysis(..., dedupe=False)`, CLI `--dedupe`, studio checkbox. `data_quality` still counts duplicates on the raw set; after dedupe, `analysis.quality.duplicate_keys` is 0.
- Group `kwh_per_household` (`grid / households`). Studio group table column.

### Changed
- VERSION 0.6.0. Sample CSV parse totals are unchanged (18 rows, 272.7 grid, 60.3 solar).

## [0.5.0] - 2026-08-31

### Added
- Totals `peak_share` and `solar_share` (percent of consumed).
- `weekend_split`: weekday vs Saturday/Sunday unique days, consumed kWh, and GST-inclusive bills (`analysis["weekend"]`).
- `data_quality`: duplicate `(household, day)` keys, negative energy rows, and zero-grid days (`analysis["quality"]`). Studio callout when duplicates or negatives are present; rows are never dropped.
- Peak-shift what-if: `shift_peak` copies rows and moves a fraction of peak kWh into off-peak; `what_if_peak_shift` returns baseline/shifted bills and `saving_aud`. Analysis includes a 10% default; studio slider 0–30% rebills live.
- Compare `monthly_delta`: `{month, delta_kwh, delta_bill}` for months present on both sides. Studio table when compare is on.

### Changed
- VERSION 0.5.0. Sample CSV parse totals are unchanged (18 rows, 272.7 grid, 60.3 solar).

## [0.4.1] - 2026-08-31

### Added
- Calendar coverage summary (`coverage`): recorded days, span, density, and `kind` (`daily` / `sparse` / `short`). Missing dates are listed only for dense daily series (cap 60).
- Month-over-month `mom_grid` and `mom_bill` on monthly aggregates, with studio table columns.
- Compare join mode: `household_day` when both files have more than one household, otherwise `day`.
- Studio coverage callout and TOU status banner.
- Node/JS parity test against `assets/analysis.js` (skipped if `node` is missing).

### Changed
- TOU retiering no longer overwrites peak/shoulder/off-peak values that came from CSV columns (`tier_source: "csv"`). Split-from-total rows remain eligible.
- `apply_tou` skips the whole frame only when every row lacks an hour, not when a single row is missing one.
- Sample CSV parse totals are unchanged (18 rows, 272.7 grid, 60.3 solar).

## [0.4.0] - 2026-08-31

### Added
- Daily supply charge (`1.10` AUD/day) and GST (`0.10`) on the retailer-style bill.
- Named plan comparison: Flex Saver, Solar Plus, Flat Comfort (`compare_plans`, CLI `--plans`, studio cards).
- Quantified recommendation savings (`saving_aud`) plus a studio hero card.
- Date-order control (`dmy` default, `mdy`, `auto`) on parse, CLI, and studio.
- Household-aware anomalies: per-household mean when that household has ≥ 4 rows, else global; `baseline` and `baseline_kwh` on each flag.
- Optional NSW-style TOU retiering from hour (`--tou`, studio checkbox).
- Studio onboarding strip, supply/GST tariff fields, and anomaly baseline column.

### Changed
- `estimate_bill` is now GST-inclusive: `(energy + daily_supply × distinct_days − export) × (1 + gst)`.
- Totals expose `tariff_bill` (inc GST), `tariff_bill_ex_gst`, `supply_charge`, and `gst_amount`.
- Ambiguous dates such as `01/02/2025` are 1 February under the new `dmy` default (was the 0.3 `auto` heuristic).
- Recommendations are sorted by `saving_aud` descending; spend review includes a projected 30-day cost.
- Existing tests that asserted kWh-only bills were updated to the supply + GST formula. Sample CSV parse totals are unchanged (18 rows, 272.7 grid, 60.3 solar).

## [0.3.0] - 2026-08-17

### Added
- Python analysis engine and CLI (`python3 -m gridscope`) that does not need R.
- `make demo-py`, `make test`, and `make verify-py` targets.
- Tariff bill math (peak / shoulder / off-peak / export credit) with live studio rebill.
- Dataset compare: delta kWh, delta bill, and shared days.
- Household filter when a file contains multiple `household_id` values.
- Weekday heatmap (month buckets, or hour when a timestamp hour is present).
- CSV export of the current monthly analysis table.
- pytest coverage for parse, anomalies, tariff bills, compare, and missing columns.
- GitHub Actions job that always runs pytest on Python 3.11.

### Changed
- Browser analysis extracted to `assets/analysis.js`; formulas stay aligned with `gridscope/analysis.py`.
- R and Python HTML reports share `assets/studio-panel.html` so both UIs get the new controls.
- R pipeline job in CI is `continue-on-error` so the Python tests remain the required gate.

## [0.2.0] - 2026-07-06

### Added
- SQL queries for unusual usage days and savings opportunities.
- Anomaly chart and recommendation cards in custom HTML reports.
- Browser-side anomaly detection, savings recommendations, and JSON export.
- Dark mode toggle with persisted theme preference.
- `Makefile` with `demo`, `custom`, `verify`, and `clean` targets.
- GitHub Actions CI to run the R/SQLite pipeline and verify outputs.

### Changed
- Personal analysis panel now includes unusual-day charts and savings guidance.
- Studio styling updated with theme variables for light and dark modes.
- README expanded with new analysis outputs and workflow commands.

## [0.1.0] - 2026-05-06

### Added
- R + SQLite analytics pipeline with reusable SQL query files.
- Browser report with local CSV upload and sample data.
- Demo portfolio analysis with charts, tables, and observations.
