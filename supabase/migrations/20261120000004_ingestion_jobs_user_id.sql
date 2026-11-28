-- ============================================================
-- Migration 004 — Add user_id to ingestion_jobs
-- PaperTrail v0.4
-- Safe to run on existing data: adds nullable column, backfills nothing.
-- ============================================================

alter table ingestion_jobs
  add column if not exists user_id uuid references auth.users(id) on delete set null;

create index if not exists ingestion_jobs_user_idx on ingestion_jobs (user_id);

-- RLS: users can only see their own jobs (or jobs with no owner for system jobs)
drop policy if exists "ingestion_jobs_select_authenticated" on ingestion_jobs;

create policy "ingestion_jobs_select_own" on ingestion_jobs
  for select using (user_id = auth.uid() or user_id is null);
