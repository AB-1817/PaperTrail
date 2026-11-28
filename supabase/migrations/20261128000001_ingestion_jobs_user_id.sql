-- ============================================================
-- Add user_id to ingestion_jobs
-- Safe to run on existing data: adds a nullable column, backfills nothing.
-- No Data API policy is created: jobs are served only by the backend routes,
-- which authorize them (see 20261121000005_restrict_direct_data_api_reads).
-- ============================================================

alter table ingestion_jobs
  add column if not exists user_id uuid references auth.users(id) on delete set null;

create index if not exists ingestion_jobs_user_idx on ingestion_jobs (user_id);
