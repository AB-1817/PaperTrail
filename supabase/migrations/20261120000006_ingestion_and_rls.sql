-- ============================================================
-- Migration 006 — Ingestion keys, harvest checkpoints, and RLS on shared tables
-- ============================================================

-- ── Row level security (PAPERTRAIL.md 5.1) ───────────────────
-- Academic and system data is readable by signed-in users and written only by
-- backend services. Without RLS the public anon key could reach these tables.
-- The backend connects as the table owner / service role, which bypasses RLS.
do $$
declare
  t text;
begin
  foreach t in array array[
    'papers', 'authors', 'institutions', 'paper_authors', 'paper_references',
    'paper_sources', 'paper_topics', 'evaluation_datasets', 'relevance_judgments',
    'retrieval_experiments', 'evaluation_results', 'qdrant_indexing_queue'
  ]
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists %I on public.%I', t || '_select_authenticated', t);
    execute format(
      'create policy %I on public.%I for select to authenticated using (true)',
      t || '_select_authenticated', t
    );
  end loop;
end $$;

-- ── Deduplication by title + year (PAPERTRAIL.md 4.4) ────────
-- Must produce the same string as app.ingestion.normalizer.normalize_title.
create or replace function public.normalize_title(title text)
returns text
language sql
immutable
parallel safe
set search_path = pg_catalog
as $$
  select btrim(
    regexp_replace(
      regexp_replace(lower(title), '[^a-z0-9[:space:]]', ' ', 'g'),
      '[[:space:]]+', ' ', 'g'
    )
  )
$$;

create index if not exists papers_title_norm_year_idx
  on papers (public.normalize_title(title), year);

-- ── References to works that are not ingested yet ────────────
-- OpenAlex lists references by its own work id; the DOI is resolved later.
alter table paper_references add column if not exists provider_ref_id text;
-- Each unresolved id is looked up (and fetched) at most once.
alter table paper_references add column if not exists doi_checked_at timestamptz;
alter table paper_references add column if not exists expanded_at timestamptz;

alter table paper_references drop constraint if exists paper_references_has_target;
alter table paper_references add constraint paper_references_has_target check (
  cited_paper_id is not null or doi_fallback is not null or provider_ref_id is not null
);

-- One row per (citing paper, cited work), so re-ingesting adds nothing.
create unique index if not exists paper_refs_target_unique
  on paper_references (citing_paper_id, source, (coalesce(provider_ref_id, doi_fallback)))
  where coalesce(provider_ref_id, doi_fallback) is not null;

create index if not exists paper_refs_provider_ref_idx
  on paper_references (provider_ref_id) where cited_paper_id is null;

-- ── Harvester checkpoints ────────────────────────────────────
create table if not exists harvest_state (
  provider      text not null,
  topic         text not null,
  next_page     int  not null default 1 check (next_page >= 1),
  exhausted     boolean not null default false,
  refreshed_at  timestamptz,
  updated_at    timestamptz not null default now(),
  primary key (provider, topic)
);

-- Internal bookkeeping: RLS on with no policy means backend access only.
alter table harvest_state enable row level security;
