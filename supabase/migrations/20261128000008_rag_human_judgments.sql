-- ============================================================
-- Human judgments of generated claims, kept apart from the automated
-- validators' results (PAPERTRAIL.md 10.2). Additive: one table.
-- ============================================================

create table if not exists rag_human_judgments (
  id          uuid primary key default gen_random_uuid(),
  trace_id    uuid not null references rag_traces(id) on delete cascade,
  claim_index int not null check (claim_index >= 0),
  supported   boolean not null,
  annotator   text not null check (length(trim(annotator)) > 0),
  judged_at   timestamptz not null default now(),
  constraint rag_human_judgments_unique unique (trace_id, claim_index, annotator)
);

-- Backend access only.
alter table rag_human_judgments enable row level security;
