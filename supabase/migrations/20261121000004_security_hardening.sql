-- Copied from the online database's migration history on 2026-11-28
-- (applied there as version 20261121151214).

-- Lock down global scholarly/evaluation tables from direct Data API access.
-- The FastAPI service accesses these through its trusted server-side DB connection.
alter table public.institutions enable row level security;
alter table public.papers enable row level security;
alter table public.paper_authors enable row level security;
alter table public.authors enable row level security;
alter table public.paper_sources enable row level security;
alter table public.paper_references enable row level security;
alter table public.paper_topics enable row level security;
alter table public.evaluation_datasets enable row level security;
alter table public.relevance_judgments enable row level security;
alter table public.retrieval_experiments enable row level security;
alter table public.evaluation_results enable row level security;

-- Keep the auth signup trigger private and non-callable through the public Data API.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;
grant usage on schema private to supabase_auth_admin;

create or replace function private.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.profiles (id)
  values (new.id)
  on conflict (id) do nothing;
  return new;
end;
$$;

grant execute on function private.handle_new_user() to supabase_auth_admin;
revoke execute on function private.handle_new_user() from public, anon, authenticated;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function private.handle_new_user();

drop function if exists public.handle_new_user();
