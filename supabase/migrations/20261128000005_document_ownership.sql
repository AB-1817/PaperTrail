-- ============================================================
-- Document ownership and processing outcome (PAPERTRAIL.md 8.1)
-- Additive: new nullable columns and one index.
-- ============================================================

-- Who asked for the document; a user upload is visible to this user only.
alter table documents
  add column if not exists user_id uuid references auth.users(id) on delete set null;
-- Why access to the full text was considered permitted.
alter table documents add column if not exists access_justification text;
-- Why processing failed.
alter table documents add column if not exists error_message text;
-- Set when the same file had already been processed.
alter table documents
  add column if not exists duplicate_of uuid references documents(id) on delete set null;

create index if not exists documents_user_idx on documents (user_id);
