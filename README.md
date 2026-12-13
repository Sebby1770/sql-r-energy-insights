# GridScope Studio

![version](https://img.shields.io/badge/version-1.2.1-c6f35a)

**Live site:** [https://sebby1770.github.io/sql-r-energy-insights/](https://sebby1770.github.io/sql-r-energy-insights/)

GridScope turns a household energy file into a retailer-style bill, the cheapest plan, quantified savings, unusual days, a battery payback estimate, what an EV would cost to charge, and the household's grid emissions. It handles demand tariffs too. It reads billing/meter CSVs and **NEM12 smart-meter interval files**, the format Australian retailers and distributors export.

There are three ways to run it, all sharing one set of formulas:

- **The studio** on GitHub Pages runs entirely in the browser, and works offline once visited. The sample loads on first visit, and your file never leaves the tab.
- **The Python engine** (`python3 -m gridscope`) analyses the same files on the command line. It is stdlib only and needs no R.
- **The original R + SQLite pipeline** builds the demo portfolio report.

## Quick start

```sh
# Daily billing CSV
python3 -m gridscope data/sample_energy_upload.csv --html output/py-report.html --plans

# NEM12 interval file (detected automatically), with a battery payback estimate
python3 -m gridscope data/sample_nem12.csv --html output/py-nem12-report.html --battery-cost 9000

# A demand tariff, an EV and Victorian emission factors
python3 -m gridscope data/sample_nem12.csv --tariff-demand 0.35 --ev-km 15000 --state VIC

# or
make demo-py demo-nem12
```

The CLI always prints a summary. For the NEM12 sample on a demand tariff ($0.35/kW/day), with a $9,000 battery quote and Victorian emission factors:

```text
GridScope 1.2.1
Source      NEM12 · 30-min intervals · 6408091234
Records     8760
Days        365
Households  1
Grid kWh    3093.2
Solar kWh   7176.7
Supply      $401.50
GST         $87.92
Ex GST      $879.23
Tariff bill $967.15
Cost/kWh    $0.313
Cheapest    Solar Plus
Weekday     2113.6 kWh / $733.57
Weekend     979.6 kWh / $150.26
Intervals   102 estimated/substituted, 0 missing
Switch save $550.28
Demand      $265.41 (peak 3.92 kW, weekdays 15-21h)
EV          12,000 km/yr: overnight $404/yr · solar $180/yr · evening $1526/yr
Emissions   2.29 t CO2-e/yr from the grid (VIC 0.74 kg/kWh), solar export offsets 5.31 t
Battery     10.0 kWh saves $712.37 ($712/yr annualised), payback 12.6 yr
```

R demo portfolio:

```sh
make demo                     # output/report.html
make custom INPUT=data/sample_energy_upload.csv OUTPUT=output/custom-report.html
```

## Input formats

### NEM12 (smart-meter interval data)

Download your interval data from your retailer or distributor portal (it is often called "NEM12", "interval data" or "detailed usage") and drop it in. GridScope reads:

- `200` channel records. Suffixes starting with **E** are import (usage) and become grid kWh. Suffixes starting with **B** are export (solar feed-in). Reactive channels (`Q`, `K`, kVArh) are skipped and named in the source badge.
- `300` interval days at 1, 5, 10, 15, 30 or 60-minute intervals, in Wh, kWh or MWh.
- `400` per-interval quality for `V` days. Estimated or substituted (`E`, `S`, `F`) and missing (`N` or blank) intervals are counted in data quality instead of being hidden.

Intervals roll up to one row per NMI, day and hour. Because the time of every kWh is known, import is tiered with the TOU windows below rather than the 44/34/22 split used for single-total CSVs. Times are NEM market time (AEST, no daylight saving), as the file states them.

### Column CSV

Required:

- `day` or `date` (also `reading_date`, `timestamp`)
- either `grid_import_kwh` or `total_kwh`, or the tiered fields `peak_kwh`, `shoulder_kwh` and `offpeak_kwh`

Optional:

- `household_id` (or `account_id`, `site_id`, `meter_id`)
- `neighbourhood` or `suburb`
- `solar_export_kwh`
- `estimated_bill`
- `hour`, or `time` / `interval_time` (`13:30`, `1:30 pm`), or a timestamp with a time. These enable the hour-of-day heatmap and optional TOU retiering.

If only a total or grid-import column is supplied, usage is split 44% peak / 34% shoulder / 22% off-peak so tariff maths still works.

Dates like `01/02/2025` default to **DMY** (1 February). Pass `--date-order mdy` or `auto`.

## Tariff and bill

Default rates are in AUD:

| Component | Rate |
| --- | ---: |
| Peak | 0.40 /kWh |
| Shoulder | 0.28 /kWh |
| Off-peak | 0.18 /kWh |
| Solar export credit | 0.08 /kWh |
| Daily supply | 1.10 /day |
| GST | 0.10 |

```text
energy  = peak×peak + shoulder×shoulder + off-peak×off-peak
export  = solar×export_credit
ex GST  = energy + daily_supply×household_days + demand − export
inc GST = ex GST × (1 + gst)
```

Every household pays its own supply charge, so a file covering four households for a year carries 4 × 365 supply days. Before 1.1 it was charged once per calendar day, which undercounted multi-household bills.

The studio's tariff editor rebills live. On the CLI:

```sh
python3 -m gridscope data/sample_energy_upload.csv \
  --tariff-peak 0.42 --tariff-shoulder 0.28 --tariff-offpeak 0.16 \
  --tariff-export 0.07 --tariff-supply 1.10 --tariff-gst 0.10
```

**TOU windows** are part of your tariff and apply to NEM12 data, and to hourly CSVs with `--tou`. By default, weekday peak runs 14:00–20:00 and shoulder 07:00–22:00 outside peak; everything else, including weekends, is off-peak. Set your own retailer's windows:

```sh
python3 -m gridscope my-nem12.csv --peak-window 15-21 --shoulder-window 7-23 --weekend shoulder
```

`--weekend` takes `offpeak`, `shoulder`, `peak`, `weekday` (weekends follow the weekday windows), or `no_peak` (weekends use the shoulder hours, with no peak, a common Australian structure). Interval readings are re-tiered by your windows. Plans in a `--plans-file` can carry their own `peak_start`/`peak_end`/`shoulder_start`/`shoulder_end`/`weekend_tier`, and each plan bills the same kWh by its own windows. Files with peak/shoulder/off-peak columns keep the split they came with. The studio's tariff editor has the same fields.

### Tariff detective

If your file has a bill column, GridScope works out the tariff behind it. Each billed household-day is one equation:

```text
bill / (1 + gst) = peak kWh × p + shoulder kWh × s + off-peak kWh × o + supply − export kWh × e
```

It is solved by least squares, with every rate kept at zero or above. When the tiers are proportional (a file split 44/34/22 from one total), they can't be told apart, so one blended rate is fitted instead. With no solar, the feed-in rate isn't estimable and is left out. The result reports R², the typical daily error and a confidence level, with plain warnings when there are fewer than 30 billed days, the rates come out in an implausible order, or the fit is loose. On the generated sample it recovers the rates the bills were made from: 0.41 / 0.29 / 0.19 per kWh, $1.05 a day and 0.07 feed-in, with R² 1.000.

```sh
python3 -m gridscope my-bills.csv                       # prints a "Fitted" line
python3 -m gridscope my-bills.csv --use-fitted-tariff   # bill with those rates
```

In the studio, the detective card's **Use these rates** button copies the fit into the tariff editor.

### Demand charges

Many newer network tariffs add a **demand charge**: dollars per kW per day, applied to the month's highest demand in a weekday window. GridScope bills it the way those tariffs do:

- NEM12 files keep the busiest interval in each hour, so a 30-minute spike of 3 kWh counts as 6 kW. Hourly CSVs use the hour's total kWh, which is the average kW over that hour.
- For each household and calendar month, the highest weekday reading in the window (default 15:00–21:00) is charged at `demand_rate × peak kW × days of data that month`.
- Daily data has no time of day, so it carries no demand charge. The CLI and studio say so.

```sh
python3 -m gridscope data/sample_nem12.csv --tariff-demand 0.35 --demand-window 16-20
```

With a demand rate set, a "Trim the demand peak" recommendation prices a 20% lower monthly peak. The battery what-if trims demand too: x kWh delivered in an hour takes x kW off that hour's peak. The studio's tariff editor has demand rate and window fields.

## Real retailer plans (Consumer Data Right)

Every generally available Australian energy plan is published in the **Consumer Data Right** (CDR) format, which is the data behind Energy Made Easy. GridScope reads those plan files directly, so you can compare real offers on your own meter data:

```sh
python3 -m gridscope my-nem12.csv --plans --plans-file retailer-plans.json
```

In the studio, use **Load plans** (or **Try sample retailer plans**) above the plan cards. A file can hold one plan detail, a `{"data": …}` API response, or a list of either.

How a CDR plan is read:

- **Usage rates and windows.** GridScope builds the plan's hour-by-hour tier map for the week from its `timeOfUseRates`, then fits the closest peak window, shoulder window and weekend rule. If any of the 168 weekly hours can't be matched, the plan carries a note saying how many. Differing shoulder rates (`SHOULDER1`/`SHOULDER2`) are averaged by weekly hours.
- **Stepped single rates** (`volume` blocks) are billed in daily blocks per household. Blocks priced per month or quarter are converted to daily volumes.
- **Feed-in** uses the retailer scheme, not a closed premium scheme. For time-varying feed-in it takes the rate in force at midday on a weekday, when solar exports.
- **Supply, demand and controlled load.** It reads the daily supply charge, demand charges (per day, or per month converted to per day; kVA is treated as kW), and controlled-load rates with their own supply.
- **Not applied, but noted:** extra seasonal periods (the first season is used all year), banded supply, discounts (often conditional) and fees.

Every approximation appears as a note on the plan card and in the CLI output. `data/sample_cdr_plans.json` holds four plans from fictional retailers that exercise each path.

## Controlled load

Many NEM12 files carry a second import channel, usually off-peak hot water on its own meter element. When an NMI has an `E1` channel and further `E` channels (`E2`, `E3`…), the extras are treated as **controlled load**:

- They are kept out of grid import, the tiers and demand.
- They are billed at the controlled-load rate, plus its own daily supply on days it was metered.
- If the tariff has no controlled-load rate, they are billed at the off-peak rate.

CSV files can supply a `controlled_load_kwh` column. Use `--no-controlled-load` (or the studio checkbox) to bill every channel as general usage, and `--tariff-controlled` / `--tariff-controlled-supply` to set the rates.

## Plans and switching

Three named plans are scored on the loaded usage, alongside your current tariff:

| Plan | Peak | Shoulder | Off-peak | Export | Supply |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flex Saver | 0.40 | 0.28 | 0.18 | 0.08 | 1.10 |
| Solar Plus | 0.38 | 0.27 | 0.17 | 0.12 | 1.35 |
| Flat Comfort | 0.32 | 0.32 | 0.32 | 0.05 | 1.60 |

The analysis reports what your current tariff bills (`plans.current_bill`) and how much the cheapest plan would save (`plans.switch_saving`). When a plan beats your tariff, a quantified **Switch to <plan>** recommendation is added.

Score the offers you have actually been quoted:

```sh
python3 -m gridscope my-usage.csv --plans --plans-file offers.json
```

```json
{
  "plans": [
    {"name": "Retailer A Night Saver", "peak": 0.52, "shoulder": 0.30, "offpeak": 0.12,
     "export_credit": 0.05, "daily_supply": 1.05},
    {"name": "Retailer B Flat", "peak": 0.31, "shoulder": 0.31, "offpeak": 0.31,
     "export_credit": 0.06, "daily_supply": 1.20}
  ]
}
```

GST follows the tariff GST setting.

## Battery what-if

Would a home battery pay for itself on *your* usage? GridScope runs one battery per household through the readings in time order:

1. In each reading, the battery charges from solar that would otherwise have been exported, up to its capacity.
2. It then discharges into grid import: peak first, then shoulder, then off-peak. Round-trip losses are taken on the way out.
3. Charge carries over between readings. With interval data, midday solar feeds the evening peak. With daily data, each day charges then discharges.

The saving is the difference between the GST-inclusive bills before and after, including the export credit you give up. It is annualised as `saving × 365 / days` and divided into the installed cost to give a payback period. There is no inverter power (kW) limit, so very short intervals are slightly flattered. A single season of data skews the annualised figure.

```sh
python3 -m gridscope data/sample_nem12.csv --battery-kwh 13.5 --battery-efficiency 0.9 --battery-cost 11000
```

The studio has a capacity slider (0–20 kWh) and a field for the installed cost from your quote.

## EV charging what-if

What would an EV add to your bill, and when should you charge it? GridScope adds one EV per household (default 12,000 km a year at 17 kWh/100 km, on a 7.2 kW charger) and bills three habits:

- **Overnight**: charging at 01:00, which is off-peak.
- **Solar first**: first uses that day's exported solar (you give up its feed-in credit), then tops up overnight.
- **Evening**: charging at 18:00, which is peak on weekdays. With hourly data it also raises that hour's demand by up to the charger's kW, which a demand tariff punishes.

For each habit you get the added GST-inclusive cost per year and per 100 km, and the cheapest habit is marked. On the NEM12 sample with a demand tariff, a 12,000 km/yr EV costs $404/yr overnight, $180/yr solar-first and $1,526/yr in the evening.

```sh
python3 -m gridscope data/sample_nem12.csv --ev-km 15000 --ev-kwh-per-100km 16
```

## Emissions

Grid import is multiplied by the state's location-based scope 2 factor from the Australian **National Greenhouse Accounts Factors 2026** (DCCEEW): NSW/ACT 0.60, VIC 0.74, QLD 0.65, SA 0.21, WA (SWIS) 0.45, TAS 0.21, and national 0.59 kg CO₂‑e/kWh. The 2026 table does not list the NT grid, so NT uses the 2025 edition's 0.56. Exported solar is credited at the same factor. That is the usual simplification for "what my panels displace". Results are annualised tonnes.

```sh
python3 -m gridscope data/sample_energy_upload.csv --state QLD
```

## Scenario links and offline use

- **Copy scenario link** puts your tariff, demand, battery, EV, state and parsing settings into the URL fragment. It never includes your data. Anyone opening the link sees the same settings applied to their own file.
- The Pages site registers a service worker that caches the studio and both samples, so it works with no connection after the first visit. `scripts/build_site.py` names the cache after a hash of the shipped files, so every deploy replaces it. Returning visitors see the cached copy first, so when a new deploy takes over an open page the studio shows a **new version is ready** banner with a Reload button. It never reloads on its own, so a loaded file is never lost.

## Unusual days

Anomalies are scored on **household-day totals**. Interval readings are summed per day first, so a busy evening hour is not "unusual". Each day is compared with a seasonal baseline: the same household's days within ±15 days, so a cold July day is judged against July and not against the whole year.

- With at least 7 days in that window and a non-zero spread, GridScope uses the **modified z-score**, `0.6745 × (kWh − median) / MAD` (MAD is the median absolute deviation). A day is flagged when |z| ≥ 3.5 (Iglewicz & Hoaglin). Medians are not dragged around by the spikes being hunted, unlike a mean.
- Short or perfectly flat histories fall back to a ratio rule against the median: at least 1.5× is a spike, at most 0.5× is a dip.
- Households with fewer than 4 days are compared against the median of every household-day.

Each flag reports `method` (`mad` or `ratio`), `z_score`, `baseline_kwh` and percent of baseline. The sample year has four planted events (a heatwave, a week away, a faulty heater, a pool pump left on). All four are caught, with |z| from about 4 (the week away) to 21 (the heatwave).

## Studio tools

- CSV or NEM12 upload, drag-and-drop (one file to analyse, two to compare), daily and NEM12 sample loaders, and a source badge
- A hero card showing what this usage could save, with peak-shift (0–30%), solar self-consumption (0–100%), **battery** (0–20 kWh, with payback) and **EV** (0–40,000 km, three charging habits) what-ifs
- Plan cards with the winner outlined, plus the switch saving against your current tariff. **Load real retailer plans** in CDR format (or GridScope JSON), with a note on each card explaining how the plan was read
- Household filter, date order, TOU toggle, duplicate merge, a grid selector for emissions, and a live tariff editor with demand rate and window, TOU windows and weekend treatment
- Emissions (grid, solar offset and net tonnes a year) and a demand-charge callout showing each month's peak
- Weekday/weekend split, a coverage callout, and data-quality flags (duplicates, negatives, estimated and missing intervals)
- Charts: **where the bill goes** (a waterfall of tiers, supply, demand, feed-in credit and GST), monthly demand, cost, **daily trace with unusual days marked**, load mix, and a weekday × month/hour heatmap
- A **tariff detective** card when the file has a bill column, with one click to use the fitted rates
- Ledger tables for months, groups and unusual days (with method and z), plus savings opportunities
- Compare a second file: Δ kWh, Δ bill, shared days and a monthly delta
- JSON and CSV export, copy summary, print bill, **copy scenario link**, offline use, and a dark/daylight theme (charts follow it)

## Development

```sh
python3 -m pip install pytest
make test          # pytest: engine, CLI, NEM12, battery, site build, Python↔JS parity (node)
make test-r        # base-R tests for the R + SQLite pipeline
make samples       # regenerate data/sample_*.csv (deterministic; CI runs make samples-check)
make site          # build the GitHub Pages studio into _site/
make verify-py     # tests + both Python reports
make verify        # R demo + custom pipelines
```

`gridscope/analysis.py` (plus `gridscope/nem12.py`) is the source of truth. `assets/analysis.js` reimplements the same formulas so the studio can analyse files in the browser. `tests/test_parity_golden.py` runs seven cases through both engines and compares every number, so the two copies cannot drift silently.

### Requirements

- Python 3.11+ (stdlib only at runtime)
- Optional: Node 18+ for the parity tests
- Optional: R 4.x and `sqlite3` for `make demo`, `make custom` and `make test-r`

## Project structure

```text
.
├── gridscope/            Python engine (analysis.py, nem12.py), CLI, HTML report
├── assets/
│   ├── analysis.js       Browser copy of the engine
│   ├── studio.js         Studio UI
│   ├── studio.css
│   └── studio-panel.html Studio markup shared by the site and every report
├── web/                  GitHub Pages page template (built by scripts/build_site.py)
├── scripts/
│   ├── make_samples.py   Deterministic sample generator
│   └── build_site.py     Pages site assembler
├── data/
│   ├── sample_energy_upload.csv   A year of daily readings, four households
│   └── sample_nem12.csv           A year of 30-minute NEM12 for one NMI
├── tests/                pytest suites, fixtures/, and test_analysis.R
├── R/run_analysis.R      R + SQLite pipeline
├── sql/                  Schema, seed and queries for the R pipeline
└── output/               Generated reports, tables and figures
```

## Outputs

- `output/py-report.html` and `output/py-nem12-report.html`: Python reports with the full studio embedded
- `output/report.html`: the R demo portfolio report
- `output/custom-report.html`: generated when an input CSV is supplied to R
- `output/tables/`: CSV summaries (`py_*.csv` from Python, including `py_daily.csv` and `py_battery.csv`, and `user_*.csv` from R)
- `output/figures/`: PNG charts generated by R
