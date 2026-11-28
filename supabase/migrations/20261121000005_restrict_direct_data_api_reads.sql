-- Copied from the online database's migration history on 2026-11-28
-- (applied there as version 20261121151413).

-- These records are served through authenticated/authorized FastAPI routes.
-- Do not expose all users' documents, parsed chunks, or ingestion jobs through PostgREST.
drop policy if exists documents_select_authenticated on public.documents;
drop policy if exists document_chunks_select_authenticated on public.document_chunks;
drop policy if exists ingestion_jobs_select_authenticated on public.ingestion_jobs;
