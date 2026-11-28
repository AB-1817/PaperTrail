# PaperTrail

PaperTrail is a research tool for finding academic papers, organising them, and asking
questions whose answers are checked against the source passages. It is a FastAPI backend, a
Next.js website, PostgreSQL through Supabase, and a Qdrant search index.

It has been built and tested on one laptop. It has not been deployed. The [status
table](#status) says which requirements of [PAPERTRAIL.md](PAPERTRAIL.md) are proven and
which are not.

## Contents

- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Run it locally](#run-it-locally)
- [Configuration](#configuration)
- [API](#api)
- [Tests](#tests)
- [Status](#status)
- [Known limits](#known-limits)
- [Documents](#documents)

## What it does

| Area | What you get |
| --- | --- |
| Library | A harvester collects paper metadata and references from OpenAlex and arXiv. Ingestion jobs can also use Semantic Scholar and Crossref. Unpaywall adds open-access links |
| Search | Keyword (BM25), meaning (dense vectors), both fused, or fused and reranked. Filters for year, open access, topic, source, author and DOI |
| Workspace | Saved papers, reading status, collections, tags and notes |
| Documents | Downloads an open-access PDF, splits it into passages with page numbers and indexes them |
| Questions | Answers built from retrieved passages. Each factual sentence is checked and marked |
| Reviews | Nine kinds of review section over 2 to 20 papers, a comparison matrix and Markdown export |
| Citation graph | Papers cited and citing, citations among them, and topics |
| Recommendations | Based on saved papers, citation links, topics and year, with the numbers behind each |
| Evaluation | Retrieval metrics and latency from stored relevance judgments |

## How it works

```
Next.js ──> FastAPI ──> PostgreSQL (Supabase)      authoritative data
   │           │  └───> Qdrant                     search index, rebuilt from PostgreSQL
   │           └──────> language model             answers and review sections
   └──────> Supabase Auth                          sign-in

Worker: harvester (providers ──> PostgreSQL)  and  indexer (queue ──> Qdrant)
```

### Search

```
query ──> field prefixes (author:, year:, doi:, title:) ──> filters applied in Qdrant
              ├──> BM25 sparse vectors (Qdrant/bm25, IDF)          150 candidates
              └──> dense vectors (BAAI/bge-base-en-v1.5, cosine)   150 candidates
                        └──> reciprocal rank fusion, k = 60
                                  └──> hybrid_rerank only: reranker scores the top 50
```

Strategies are `bm25_only`, `dense_only`, `hybrid_rrf` (default) and `hybrid_rerank`. Search
covers papers already in the library. If the index or a model is unavailable the request fails
with HTTP 503; there is no substitute ranking.

### Keeping the index current

A change to a paper adds a queue row in the same transaction. The worker claims rows with
`FOR UPDATE SKIP LOCKED`, retries failures with growing delays and stops after five attempts,
which `/api/v1/health/ready` then reports. A daily reconciliation queues anything missing. The
index follows the database with a delay.

### Checking answers

1. **Is the citation real?** The passage exists, was among those retrieved, belongs to the
   cited paper, contains the quoted words (at least four words, 90% similarity) and is on the
   stated page.
2. **Does the passage support the sentence?** A natural-language-inference model
   (`cross-encoder/nli-deberta-v3-small`) must judge it entailed with a score of 0.5 or more.
   It reads the quoted sentences first, and the surrounding passage only if they leave the
   question open.

A factual sentence without a citation counts as unverified. An answer with fewer than 60% of
its claims verified is marked insufficiently grounded. If the checking model cannot load,
nothing is marked verified. A "Verified" mark means these two automated checks passed. It is
not proof that the sentence is true.

## Run it locally

You need Docker, Python 3.12, Node.js 20 and a Supabase database (local, through the
[Supabase CLI](https://supabase.com/docs/guides/cli), or a hosted project).

**1. Settings**

```bash
cp .env.example .env                         # fill in the Supabase values
```

Create `frontend/.env.local` with `NEXT_PUBLIC_SUPABASE_URL`,
`NEXT_PUBLIC_SUPABASE_ANON_KEY` and `NEXT_PUBLIC_API_URL`. The backend and the website must
point at the same Supabase project, or signing in will not work.

**2. Database**

```bash
supabase start && supabase db reset          # local; db reset ERASES the local database
# or, for a hosted project, after taking a backup:
supabase db push
```

**3. Search index** (and GROBID, optional, for better PDF parsing)

```bash
docker compose up -d qdrant redis
docker compose --profile pdf up -d grobid
```

**4. Backend**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate                    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

With `RUN_WORKER_IN_API=true` (the default) this process also indexes and harvests. To run
the worker separately, set it to `false` and start `python -m app.outbox.run_worker`.

The first start downloads about 2 GB of models. Indexing on a laptop CPU runs at a few papers
per second at most.

**5. Website**

```bash
cd frontend
npm ci
npm run dev                                  # http://localhost:3000
```

A [five-minute demo](docs/DEMO.md) walks through the main features.

## Configuration

All settings are listed in [.env.example](.env.example). The ones that matter most:

| Setting | Meaning |
| --- | --- |
| `DATABASE_URL` | PostgreSQL on port 5432 (direct or session pooler), never 6543 |
| `SUPABASE_URL`, `SUPABASE_JWT_ISSUER`, keys | Sign-in and file storage |
| `EMBEDDING_BACKEND` | `fastembed`. `hash` is refused outside tests |
| `RERANKER_MODEL` | `BAAI/bge-reranker-base`, or the faster `Xenova/ms-marco-MiniLM-L-6-v2` |
| `RAG_CANDIDATES` | Passages reranked per question (default 100). Lower is faster |
| `PAPERTRAIL_LLM_PROVIDER` | `ollama`, `openai`, `openai_compat`, `anthropic`, `groq` or `gemini` |
| `HARVEST_ENABLED`, `HARVEST_TOPICS`, `HARVEST_MIN_PAPERS` | What the harvester collects |
| `CROSSREF_EMAIL`, `UNPAYWALL_EMAIL` | Sent to those services. Leave empty to send nothing |
| `RATE_LIMIT` | Requests per client address (default `200/minute`) |

## API

Every route is under `/api/v1`. In development the interactive reference is at
`/api/docs`.

| Prefix | Routes | Who |
| --- | --- | --- |
| `/health` | `GET /live`, `GET /ready` | anyone |
| `/search` | `GET`, `POST` | anyone |
| `/papers` | list, one paper, its references | anyone. Only a signed-in request fetches an unknown paper |
| `/graph` | `seed`, `expand`, `topics` | anyone |
| `/recommendations` | `content`, `citation` | anyone |
| `/recommendations` | `personalized`, `events` | signed in |
| `/auth` | `GET`, `PATCH /me` | signed in |
| `/workspace`, `/collections` | saved papers, reading progress, notes, tags, collections | the owner |
| `/documents` | `ingest`, `status`, `chunks` | signed in; uploads only by their owner |
| `/rag` | `query`, `traces` | signed in; traces only by their owner |
| `/reviews` | projects, papers, sections, matrix, export | the owner |
| `/ingestion` | `trigger` | administrator |
| `/ingestion` | `jobs` | the job's owner or an administrator |
| `/evaluation` | datasets, experiments, results, answer judgments | read: signed in. Write: administrator |

[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#administrators) explains how to make an
administrator.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
ruff check . && ruff format --check . && mypy app
pytest                                       # needs Docker; 10 to 15 minutes on a laptop

cd ../frontend
npm ci && npm run type-check && npm run lint && npm run build

npx playwright install chromium
cd ..
python e2e/stack.py                          # browser tests on a throwaway copy of everything
```

The backend tests use a stand-in embedding encoder, reranker and language model: they check
how things behave, not how good the results are. The browser tests use real search models
(smaller reranker and checking model), real Supabase Auth, and a stand-in language model and
file storage.

## Status

Each row is an acceptance criterion from PAPERTRAIL.md. **Met** means the linked test or
recorded run shows it. Anything else says **Not done**, with what is missing.

The phase numbers in these tables are those of the roadmap in PAPERTRAIL.md (Part 16).
CHANGES.md numbers its entries by a separate work plan, which groups the work differently:
literature reviews, for example, are roadmap Phase 7 and work-plan Phase 6.

Test names refer to [backend/tests](backend/tests/); "browser N" is workflow N in
[workflows.spec.ts](frontend/e2e/workflows.spec.ts); runs are recorded in
[CHANGES.md](CHANGES.md) and [docs/RESULTS_REGISTER.md](docs/RESULTS_REGISTER.md).

### Phase 0: design review

| Criterion | Status | Evidence |
| --- | --- | --- |
| Provider rate limits verified or marked unverified | Met | [INGESTION_PROVIDERS.md](docs/INGESTION_PROVIDERS.md) |
| Technology version choices documented | Met | PAPERTRAIL.md Part 18; pinned requirements |
| Database schema reviewed for integrity | Met | Schema reconciliation in CHANGES.md and the migrations that followed |
| Row level security on user tables, with `USING` and `WITH CHECK` | Not done | `test_every_public_table_has_row_level_security` shows it is enabled; the two clauses are not tested |
| Row level security and API authorization clearly separate | Met | PAPERTRAIL.md 3.4; `test_access_control.py` |
| No contradictions in the specification | Not done | Deviations are listed in CHANGES.md |

### Phase 1: foundation

| Criterion | Status | Evidence |
| --- | --- | --- |
| `supabase db reset` applies all migrations | Not done | Defined as a CI job that has never run. All migrations do apply to an empty PostgreSQL 15 and 17, with a stand-in for Supabase's own schemas |
| Readiness returns 200 with database and index status | Met | `test_health_reports_the_index_and_dead_lettered_rows` |
| Register, sign in, receive a session | Met | browser 1 |
| `/auth/me` returns the caller's profile | Met | `test_me_returns_the_profile_of_the_token_owner` |
| `/auth/me` returns 401 for a bad token | Met | `test_me_with_invalid_token_returns_401` |
| Protected pages need sign-in | Met | browser 10 |

### Phase 2: ingestion

| Criterion | Status | Evidence |
| --- | --- | --- |
| Ingesting a real query stores real papers | Met | Recorded live harvest (CHANGES.md, Phase 2 and first online harvest) |
| Every paper has a source record | Met | Online count in the same entry; `test_persist.py` |
| Ingesting twice creates no duplicates | Met | `test_ingestion_job_completes_and_a_rerun_inserts_nothing` |
| A reference to an unknown paper keeps its DOI | Met | `test_unknown_reference_keeps_its_doi_until_the_work_is_ingested` |
| Job status moves pending, running, completed | Met | `test_jobs_and_harvester.py` |
| Rate limits respected, verified in logs | Not done | `test_http.py` tests the limiter; no log inspection was recorded |

### Phase 3: search

| Criterion | Status | Evidence |
| --- | --- | --- |
| A search returns real papers with their sources | Met | browser 2; recorded run on 768 papers (CHANGES.md, Phase 3) |
| All four strategies work and differ | Met | [Benchmark run](docs/RESULTS_REGISTER.md), `test_search.py` |
| Filters restrict results | Met | `test_filters_are_applied_inside_the_index` |
| Page 2 does not repeat page 1 | Met | `test_the_second_page_continues_where_the_first_ended` |
| Evaluation Lab shows real metric values | Met | browser 9 |
| Index count matches the database | Met | `test_reconciliation_queues_what_the_index_is_missing`; 3,072 of 3,072 on the online database (CHANGES.md, live setup) |
| Benchmark of 20 manually judged queries | Not done | A public benchmark (BEIR SciFact) is used instead |

### Phase 4: workspace

| Criterion | Status | Evidence |
| --- | --- | --- |
| One user cannot read or change another's data | Met | `test_another_user_cannot_read_or_change_anything` |
| Saved papers persist across sign-out | Met | browser 10 |
| A duplicate collection name returns 409 | Met | `test_duplicate_names_are_conflicts` |
| A paper can be in several collections | Met | `test_a_paper_can_be_in_several_collections` |
| Reading status persists | Met | `test_a_saved_paper_keeps_its_status_and_tags` |
| Row level security tested on a real local Supabase | Not done | The tests use a stand-in for the `auth` schema |

### Phase 5: recommendations

| Criterion | Status | Evidence |
| --- | --- | --- |
| Saving papers changes recommendations | Met | `test_cold_start_is_labelled_as_recent_open_access`, `test_personalized_results_exclude_saved_and_dismissed_and_explain_numbers` |
| Every recommendation has a data-based explanation | Met | `test_personalized_results_exclude_saved_and_dismissed_and_explain_numbers`, browser 7 |
| Saved papers are not recommended | Met | `test_personalized_results_exclude_saved_and_dismissed_and_explain_numbers` |
| Dismissed papers do not return | Met | same test |
| A new user still gets results | Met | `test_cold_start_is_labelled_as_recent_open_access` |

### Phase 6: documents and questions

| Criterion | Status | Evidence |
| --- | --- | --- |
| An arXiv PDF is downloaded, parsed, split and indexed | Met | Recorded runs (CHANGES.md, Phases 4 and 5), with file storage replaced |
| A private network address is rejected | Met | `test_fetcher.py`, `test_security.py` |
| An answer about a paper carries a citation, from a real model | Not done | Only a stand-in language model has been used (`test_rag.py`, browser 8b) |
| Each citation passes the structural check | Met | `test_validators.py`, `test_a_supported_claim_is_grounded_and_recorded` |
| An unsupported claim is marked | Met | `test_uncited_and_unsupported_claims_lower_the_fraction` |
| Under 60% verified is marked insufficient | Met | same test |
| A Celery worker retries three times | Not done | Processing runs inside the API process; its retries are tested by `test_transient_failures_are_retried` |

### Phase 7: literature reviews

| Criterion | Status | Evidence |
| --- | --- | --- |
| Three papers generate all nine sections | Met | `test_all_nine_section_types_generate_for_three_papers`, stand-in model |
| Every claim has an evidence record | Met | same test |
| Sections based only on abstracts are labelled | Met | browser 8 |
| The matrix says "Not available in source" when it is | Met | `test_the_matrix_copies_from_sections_or_says_not_available` |
| Markdown export with inline citations | Met | `test_export_numbers_verified_citations_and_marks_the_rest` |
| Another user cannot open a review | Met | `test_another_user_gets_403_on_every_route` |

### Phase 8: citation graph

| Criterion | Status | Evidence |
| --- | --- | --- |
| Known citations appear as edges | Met | `test_the_graph_has_both_directions_and_topic_edges` |
| No invented edges | Met | same test |
| Expanding a node adds only new neighbours | Met | `test_expansion_returns_only_new_nodes` |
| A paper without citations shows alone | Met | `test_a_paper_without_links_is_a_single_node` |

These test the API. The graph page has no browser test.

### Phase 9: evaluation

| Criterion | Status | Evidence |
| --- | --- | --- |
| The four strategies give different scores | Met | [Benchmark run](docs/RESULTS_REGISTER.md) |
| Metric calculations tested against known values | Met | `test_metrics.py` |
| An experiment without results shows as pending | Met | browser 9 |
| No hardcoded metric values | Not done | No automated check |
| Re-running an experiment reproduces its scores | Met | `test_the_run_scores_every_strategy_and_records_how` |
| 50 annotated benchmark queries | Not done | A public benchmark is used instead |
| Ragas scores | Not done | Not integrated |

### Phase 10: release

| Criterion | Status | Evidence |
| --- | --- | --- |
| All browser tests pass | Met | Recorded run (CHANGES.md, Phase 10) |
| No high-severity dependency vulnerabilities | Met | `pip-audit` and `npm audit` (CHANGES.md, Phase 9) |
| Readiness returns 200 in production | Not done | Not deployed |
| Documentation complete and accurate | Not done | No automated check |
| CI passes on a clean checkout | Not done | The same checks pass on a fresh copy on one laptop (CHANGES.md, Phase 10); the GitHub workflows have never run |

## Known limits

- No answer or review has been produced by a real language model.
- The default Groq model, `llama-3.1-8b-instant`, has been retired by Groq. Set `GROQ_MODEL`
  to a current one.
- The support check makes mistakes. In a test on 30 abstracts it accepted 3 of 185 sentences
  taken from other papers and 1 of 27 sentences with a changed number. How often it accepts a
  correctly reworded claim has not been measured.
- Uploading to real Supabase Storage has not been tried.
- `bge-reranker-base` took 35 seconds or more per search on the development laptop, and on the
  [public benchmark](docs/RESULTS_REGISTER.md) it ranked worse than the default strategy. The
  smaller reranker was about six times faster; its quality has not been measured.
- The website has no page for submitting a PDF. Use `POST /api/v1/documents/ingest`.
- The rate limit is counted per client address in each API process. The website runs searches
  from its own server, so all visitors' searches share one limit.
- The sign-in session is kept in cookies that page scripts can read (`@supabase/ssr`). The
  specification asks for httpOnly cookies.
- Document processing and ingestion jobs run inside the API process. A restart leaves
  unfinished ones as pending or processing.
- Passage lengths are estimated from word counts, so a dense passage may be cut short when
  embedded.
- The check for instructions hidden in paper text is a list of patterns and can be evaded.
- `author:` with `bm25_only` finds nothing unless the name also appears in a title or abstract.
- Recommendation weights are untested starting values.
- Database queries have not been profiled, and the connection pool is not tuned for load.
- `supabase/config.toml` declares PostgreSQL 15; the hosted database used here runs 17.
- The repository has no license file.

## Documents

| File | Contents |
| --- | --- |
| [PAPERTRAIL.md](PAPERTRAIL.md) | The specification. Where it differs from this file, this file describes the code |
| [CHANGES.md](CHANGES.md) | What changed, recorded runs and deviations |
| [docs/DEMO.md](docs/DEMO.md) | Five-minute demonstration |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Services, models, administrators, security checklist |
| [docs/INGESTION_PROVIDERS.md](docs/INGESTION_PROVIDERS.md) | Provider limits and matching rules |
| [docs/EVALUATION_METHODOLOGY.md](docs/EVALUATION_METHODOLOGY.md) | How retrieval and answers are measured |
| [docs/RESULTS_REGISTER.md](docs/RESULTS_REGISTER.md) | Measured results |
