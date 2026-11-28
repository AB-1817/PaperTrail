-- ============================================================
-- Migration 005 — Storage buckets (PAPERTRAIL.md 5.5)
-- All buckets are private. No storage.objects policy is created for
-- anon/authenticated: only the service role reads or writes, and the
-- backend hands out signed URLs after its own ownership check.
-- ============================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('research-pdfs',  'research-pdfs',  false, 52428800, array['application/pdf']),
  ('user-documents', 'user-documents', false, 52428800, array['application/pdf']),
  ('review-exports', 'review-exports', false, 10485760,
     array['application/pdf', 'text/markdown'])
on conflict (id) do update
  set public             = excluded.public,
      file_size_limit    = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;
