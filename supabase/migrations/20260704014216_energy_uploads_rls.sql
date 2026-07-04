create extension if not exists pgcrypto with schema extensions;

create table if not exists public.energy_uploads (
    id uuid primary key default extensions.gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    name text not null default 'Untitled energy upload',
    source_filename text,
    row_count integer not null default 0 check (row_count >= 0),
    audit jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table if not exists public.energy_readings (
    id uuid primary key default extensions.gen_random_uuid(),
    upload_id uuid not null references public.energy_uploads(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    day date not null,
    household_id text not null default 'Unknown',
    neighbourhood text not null default 'Ungrouped',
    peak_kwh numeric(12, 4) not null default 0 check (peak_kwh >= 0),
    shoulder_kwh numeric(12, 4) not null default 0 check (shoulder_kwh >= 0),
    offpeak_kwh numeric(12, 4) not null default 0 check (offpeak_kwh >= 0),
    solar_export_kwh numeric(12, 4) not null default 0 check (solar_export_kwh >= 0),
    grid_import_kwh numeric(12, 4) not null default 0 check (grid_import_kwh >= 0),
    estimated_bill numeric(12, 4) check (estimated_bill is null or estimated_bill >= 0),
    created_at timestamptz not null default now()
);

create index if not exists energy_uploads_user_created_idx
    on public.energy_uploads (user_id, created_at desc);

create index if not exists energy_readings_upload_day_idx
    on public.energy_readings (upload_id, day);

create index if not exists energy_readings_user_group_day_idx
    on public.energy_readings (user_id, neighbourhood, day);

alter table public.energy_uploads enable row level security;
alter table public.energy_readings enable row level security;

grant usage on schema public to authenticated;
grant select, insert, update, delete on public.energy_uploads to authenticated;
grant select, insert, update, delete on public.energy_readings to authenticated;

create policy "Users can read their own energy uploads"
    on public.energy_uploads
    for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own energy uploads"
    on public.energy_uploads
    for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update their own energy uploads"
    on public.energy_uploads
    for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete their own energy uploads"
    on public.energy_uploads
    for delete
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can read their own energy readings"
    on public.energy_readings
    for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own energy readings"
    on public.energy_readings
    for insert
    to authenticated
    with check (
        (select auth.uid()) = user_id
        and exists (
            select 1
            from public.energy_uploads uploads
            where uploads.id = upload_id
              and uploads.user_id = (select auth.uid())
        )
    );

create policy "Users can update their own energy readings"
    on public.energy_readings
    for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check (
        (select auth.uid()) = user_id
        and exists (
            select 1
            from public.energy_uploads uploads
            where uploads.id = upload_id
              and uploads.user_id = (select auth.uid())
        )
    );

create policy "Users can delete their own energy readings"
    on public.energy_readings
    for delete
    to authenticated
    using ((select auth.uid()) = user_id);

comment on table public.energy_uploads is
    'Per-user CSV uploads imported from GridScope Studio.';

comment on table public.energy_readings is
    'Normalized daily energy readings owned by the uploading Supabase user.';
