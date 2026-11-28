-- ============================================================
-- Indexing outbox: claims, retries, index version and delete propagation
-- (PAPERTRAIL.md 6.6)
-- Additive: new columns, indexes and triggers. No existing row is changed.
-- ============================================================

alter table qdrant_indexing_queue
  add column if not exists next_attempt_at timestamptz not null default now();
-- When a worker took the row, so abandoned claims can be released.
alter table qdrant_indexing_queue add column if not exists claimed_at timestamptz;
-- Which index (collection and models) a finished row was written to.
alter table qdrant_indexing_queue add column if not exists index_version text;

create index if not exists qdrant_queue_due_idx
  on qdrant_indexing_queue (next_attempt_at, created_at)
  where status in ('pending', 'failed');

create index if not exists qdrant_queue_entity_idx
  on qdrant_indexing_queue (entity_type, entity_id);

-- ── Deleting a row removes its vector ────────────────────────
create or replace function public.enqueue_paper_unindex()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
  insert into public.qdrant_indexing_queue (id, entity_type, entity_id, operation)
  values (gen_random_uuid(), 'paper', old.id, 'delete');
  return old;
end;
$$;

create or replace function public.enqueue_chunk_unindex()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
  insert into public.qdrant_indexing_queue (id, entity_type, entity_id, operation)
  values (gen_random_uuid(), 'chunk', coalesce(old.qdrant_id, old.id), 'delete');
  return old;
end;
$$;

drop trigger if exists papers_unindex on papers;
create trigger papers_unindex
  after delete on papers
  for each row execute function public.enqueue_paper_unindex();

drop trigger if exists document_chunks_unindex on document_chunks;
create trigger document_chunks_unindex
  after delete on document_chunks
  for each row execute function public.enqueue_chunk_unindex();
