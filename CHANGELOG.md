# Changelog

## 2026-07-04

- Added a CSV import audit that records retained rows, invalid-date drops, bill coverage, duplicate day-household readings, and inferred time-of-use assumptions.
- Added non-negative guardrails so negative energy values are clipped and negative bill values are ignored before SQLite import.
- Added a Data Quality Audit section to generated custom HTML reports.
- Documented the new import guardrails and audit output in the README.
