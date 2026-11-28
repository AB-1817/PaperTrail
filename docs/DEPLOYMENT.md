# PaperTrail Deployment Guide

No hosting provider has been chosen and PaperTrail has not been deployed. This describes what a
deployment needs. `.github/workflows/deploy.yml` only publishes the backend image.

## Services

| Service | What it does | Notes |
| --- | --- | --- |
| Supabase | PostgreSQL, sign-in, file storage | Session pooler or direct connection (port 5432), never 6543 |
| Backend API | `uvicorn app.main:app` | Set `RUN_WORKER_IN_API=false` when a worker runs |
| Worker | `python -m app.outbox.run_worker` | Indexes papers and runs the harvester. Run exactly one for the harvester |
| Qdrant 1.12 | Search index | Rebuilt from PostgreSQL if lost |
| Redis | Shared rate limits and response cache | Without it each process limits itself |
| GROBID (optional) | Better PDF parsing | `docker compose --profile pdf up`; pypdf is used otherwise |
| Frontend | `npm run build && npm start` | Needs the `NEXT_PUBLIC_*` variables at build time |
| Language model | Answers and review sections | `PAPERTRAIL_LLM_PROVIDER` |

## Local stack

```bash
cp .env.example .env              # fill in the values
docker compose up -d              # backend, worker, qdrant, redis

cd frontend
npm ci
npm run dev
```

The database comes from Supabase: either `supabase start && supabase db reset` (needs the
Supabase CLI; **`db reset` erases the local database**) or a hosted project.

Containers cannot reach `localhost` on the host. If `DATABASE_URL` or the language model runs on
your machine, use `host.docker.internal` in `.env`.

## Database migrations

Apply the files in `supabase/migrations/` in name order (`supabase db push` for a hosted
project). Back up first. The worker waits, and says which migration is missing, if the database
is behind. `supabase/config.toml` declares PostgreSQL 15 for local development; the hosted
project this was developed against runs 17, which is what the tests use.

## Models

The first start downloads the models into `FASTEMBED_CACHE_DIR` (default
`~/.cache/papertrail/models`; the `model_cache` volume under Compose):

| Model | Setting | About |
| --- | --- | --- |
| `BAAI/bge-base-en-v1.5` | `EMBEDDING_MODEL` | 0.2 GB |
| `BAAI/bge-reranker-base` | `RERANKER_MODEL` | 1.0 GB |
| `cross-encoder/nli-deberta-v3-small` | `NLI_MODEL` | 0.6 GB |

On a CPU, reranking with `bge-reranker-base` takes tens of seconds for 50 passages.
`Xenova/ms-marco-MiniLM-L-6-v2` is about six times faster and ranks differently. Lower
`RAG_CANDIDATES` (default 100) to speed up answers.

## Administrators

Evaluation writes and ingestion triggers need an administrator: a user whose `app_metadata`
holds `{"role": "admin"}`. Only the service role can set it, for example in the Supabase SQL
editor:

```sql
update auth.users
set raw_app_meta_data = coalesce(raw_app_meta_data, '{}') || '{"role": "admin"}'
where email = 'you@example.org';
```

The user must sign in again to receive a token with the new claim.

## Signing keys

HS256 tokens are verified with `SUPABASE_JWT_SECRET`; ES256 and RS256 tokens with the keys
published at `SUPABASE_JWT_ISSUER/.well-known/jwks.json`. A project using the newer signing keys
needs no secret.

## Security checklist
- `SUPABASE_SERVICE_ROLE_KEY` is set only for the backend and worker, never as `NEXT_PUBLIC_*`.
- `ALLOWED_ORIGINS` lists only your frontend.
- `ENVIRONMENT=production` hides the API documentation.
- `RATE_LIMIT` (default `200/minute`) is per client address and counted by each API process.
  Behind a proxy, make sure the client address is forwarded, or every user shares one limit.
  The website runs searches from its own server, so all visitors' searches share that
  server's limit.
- `PDF_FETCH_ALLOWED_DOMAINS` lists only domains you trust.
- Contact addresses in `CROSSREF_EMAIL` and `UNPAYWALL_EMAIL` are sent to those services.
- Run `pre-commit install` so that secrets are scanned before each commit.
