-- ============================================================
-- Review grounding results and recommendation runs (PAPERTRAIL.md 7.2, 9)
-- Additive: new columns and one table. Browser write policies on
-- generated review sections are removed.
-- ============================================================

alter table synthesis_sections add column if not exists grounding_status text;
alter table synthesis_sections add column if not exists grounded_claim_fraction real;
-- Models used and how much full text or abstract evidence went into the section.
alter table synthesis_sections
  add column if not exists generation_info jsonb not null default '{}';

-- Whether the claim as a whole passed (some citation passed, none contradicted).
alter table evidence_citations add column if not exists claim_grounded boolean;

create table if not exists recommendation_runs (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references auth.users(id) on delete cascade,
  strategy   text not null,
  config     jsonb not null,
  inputs     jsonb not null default '{}',
  results    jsonb not null default '[]',
  created_at timestamptz not null default now()
);

create index if not exists recommendation_runs_user_idx
  on recommendation_runs (user_id, created_at desc);

-- Backend access only.
alter table recommendation_runs enable row level security;

-- Generated text and its grounding results are written by the backend only.
drop policy if exists synthesis_sections_insert_own on synthesis_sections;
drop policy if exists synthesis_sections_update_own on synthesis_sections;
