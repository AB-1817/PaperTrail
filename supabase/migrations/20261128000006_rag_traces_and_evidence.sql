-- ============================================================
-- Answer traces, and evidence for answers as well as review sections
-- (PAPERTRAIL.md 8.3, 8.4, 9.4)
-- Adds one table and columns; relaxes three NOT NULL constraints.
-- ============================================================

create table if not exists rag_traces (
  id                      uuid primary key default gen_random_uuid(),
  user_id                 uuid not null references auth.users(id) on delete cascade,
  question                text not null,
  paper_scope             uuid[],
  retrieved_ids           text[] not null default '{}',
  context_ids             text[] not null default '{}',
  excluded_ids            text[] not null default '{}',
  models                  jsonb not null default '{}',
  latency_ms              jsonb not null default '{}',
  input_tokens            int,
  output_tokens           int,
  answer                  text,
  grounding_status        text not null,
  grounded_claim_fraction real,
  created_at              timestamptz not null default now()
);

create index if not exists rag_traces_user_idx on rag_traces (user_id, created_at desc);

-- Backend access only: the routes check ownership.
alter table rag_traces enable row level security;

-- An evidence row belongs to a review section or to an answer. A claim without any
-- citation is recorded too, so it has no paper and no passage.
alter table evidence_citations alter column section_id drop not null;
alter table evidence_citations alter column paper_id drop not null;
alter table evidence_citations alter column passage drop not null;
alter table evidence_citations
  add column if not exists trace_id uuid references rag_traces(id) on delete cascade;
-- Position of the claim in the generated text.
alter table evidence_citations add column if not exists claim_index int;
alter table evidence_citations
  add column if not exists evidence_source text
    check (evidence_source in ('full_text', 'abstract'));

alter table evidence_citations drop constraint if exists evidence_citations_has_parent;
alter table evidence_citations add constraint evidence_citations_has_parent
  check (section_id is not null or trace_id is not null);

create index if not exists evidence_citations_trace_idx
  on evidence_citations (trace_id) where trace_id is not null;

-- Evidence is written by the validators only; a browser must not be able to add or
-- alter validation results. Owners can still read their own rows.
drop policy if exists evidence_citations_insert_own on evidence_citations;
