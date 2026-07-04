# Supabase Setup

GridScope can keep its reproducible local SQLite workflow while also storing user-owned uploads in Supabase Postgres.

## Local Workflow

```sh
supabase start
supabase db reset
```

The migration creates:

- `public.energy_uploads`: one authenticated user's CSV upload and its audit metadata
- `public.energy_readings`: normalized daily readings connected to an upload

Both tables have row level security enabled. Policies use `(select auth.uid()) = user_id`, and authenticated users can only read, insert, update, or delete their own uploads and readings.

## Import Shape

Run the normal CSV pipeline first:

```sh
Rscript R/run_analysis.R --input data/sample_energy_upload.csv --output output/custom-report.html
```

Then map:

- `data/user_readings_normalized.csv` rows into `energy_readings`
- `output/tables/user_input_audit.csv` into the `energy_uploads.audit` JSON field
- the retained row count into `energy_uploads.row_count`

New Supabase projects may not expose SQL-created tables to the Data API automatically, so the migration includes explicit `GRANT` statements for `authenticated` while keeping `anon` out of the analytics tables.
