# Changelog

## 2026-07-04

- Added Vercel static deployment configuration with cached output assets and security headers.
- Added generated `output/index.html` plus copied report assets so the report can deploy directly from `output/`.
- Added a Supabase local project and authenticated RLS migration for user-owned energy uploads/readings.
- Added a CSV import audit that records retained rows, invalid-date drops, bill coverage, duplicate day-household readings, and inferred time-of-use assumptions.
- Added non-negative guardrails so negative energy values are clipped and negative bill values are ignored before SQLite import.
- Added a Data Quality Audit section to generated custom HTML reports.
- Added ranked action plans to the R-generated reports, CSV exports, and in-browser CSV upload flow.
- Documented the new import guardrails and audit output in the README.
