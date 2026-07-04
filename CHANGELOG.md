# Changelog

All notable changes to GridScope Studio are documented in this file.

## [0.2.0] - 2026-07-06

### Added
- SQL queries for unusual usage days and savings opportunities.
- Anomaly chart and recommendation cards in custom HTML reports.
- Browser-side anomaly detection, savings recommendations, and JSON export.
- Dark mode toggle with persisted theme preference.
- CSV import audit covering retained rows, invalid dates, bill coverage, duplicate readings, and inferred time-of-use assumptions.
- Non-negative import guardrails that clip invalid energy values and ignore negative bill values before SQLite import.
- Data Quality Audit section in generated custom reports.
- Ranked action plans in generated reports, CSV exports, and the in-browser upload flow.
- Vercel static deployment configuration with copied report assets, a generated `output/index.html`, and browser security headers.
- Optional Supabase local project and authenticated RLS migration for owner-scoped uploads and readings.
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
