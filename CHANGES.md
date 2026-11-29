# PaperTrail Implementation Audit & Progress Log (CHANGES.md)

## Live checks with real file storage and a real model — 29 November 2026

### Documents, through the running backend into local Supabase Storage
Three arXiv PDFs: ReDeEP and Ragas as open access, "Attention Is All You Need" as a user's
upload. GROBID 0.8.0, local Supabase Storage (not the hosted one).
```
processed          : 23 pages / 39 passages in 34 s, 8 / 13 in 11 s, 15 / 22 in 26 s
buckets            : research-pdfs, research-pdfs, user-documents
downloaded file    : sha256 equals the stored checksum, all three
direct file access : refused without a key, by public address, with the browser key and
                     as another signed-in user, all three
other user's view  : open-access documents 200, the upload 403
indexed            : 74 of 74 passages
failed checks      : 0
```

### Questions and review sections with `openai/gpt-oss-20b`
`GROQ_MODEL` was changed in `.env`, and the default in `app/core/config.py` and `.env.example`.
Eight requests, all listed in [docs/RESULTS_REGISTER.md](docs/RESULTS_REGISTER.md).

### Faults found by these requests, fixed
- The model's reasoning used the whole output limit and the answer came back empty, which was
  reported as "insufficient evidence". `gpt-oss` models are now asked for low reasoning effort,
  and an empty reply is an error (`LLM_EMPTY_ANSWER`).
- A review section came back with no citations, then with the citations listed after the text.
  The citation rule and an example are now repeated after the task.
- A marker written `[ CITAtion:` is now read.
- The model counted passages as papers. It is told to name papers.
- **A false "verified":** with no full stops after its citations, a 761-word section was read as
  one claim and marked verified because one of three citations passed. A citation followed by a
  capitalized word now ends the sentence; the same text gives 1 verified claim of 4.

### Recorded runs
```
ruff check, ruff format --check : clean
mypy app                        : no issues in 113 source files
pytest tests (CI=1)             : 448 passed
```

### Not done or not verified
- The support check rejects many sentences: 7 of 24 passed. Of three rejected in one answer,
  a manual comparison found two supported and one partly. Its accuracy is not measured.
- Review sections comparing methods were cut off at 1,200 output tokens. Asking for short
  quotes did not prevent it.
- A provider rate limit is returned as an error, without a retry.
- The browser tests and the website checks were not rerun after these changes. The website's
  sources did not change.

### Documentation
README rewritten, with screenshots of the local website (`docs/images/`). The acceptance
criteria moved to [docs/STATUS.md](docs/STATUS.md): 52 of 65 met.

## Live setup updated — 28 and 29 November 2026

### Online database
Migrations `20261128000004` to `8` were applied in one transaction, after a backup and a
rehearsal on a restored copy of that backup.
```
backup restored with every table's row count intact
online change identical to the rehearsal : 6 schema items removed, 74 added
removed : 3 browser write policies, NOT NULL on 3 evidence_citations columns
rows in existing tables : unchanged (3,072 papers)
```

### Worker and search index
`EMBEDDING_BACKEND` was set to `fastembed` and the worker restarted on the current code, with
the contact addresses blank.
```
indexed with BAAI/bge-base-en-v1.5 : 3,072 of 3,072 papers in about 81 minutes
worker warnings and errors         : 0
one hybrid search, online library  : 0.6 s once the models were loaded, relevant titles first
```

### Local database
10 pending migrations applied after a backup: 13 recorded, 111 papers unchanged, row level
security on every public table. `scripts/run_local.py` starts the backend against it. The
website's home, search (20 results) and sign-in pages loaded; a new local account was accepted
by `/auth/me`.

### Real language model: still no answer
One question was sent to the configured Groq model `llama-3.1-8b-instant`. Groq returned 404.
Groq's [deprecation page](https://console.groq.com/docs/deprecations) lists that model as
retired on 16 August 2026 and names `openai/gpt-oss-20b` instead. The retired name is also the
default in `app/core/config.py`.

## Audit remediation, Phase 10 (documentation and release) — 28 November 2026

### Changed
- README rewritten from the code and recorded runs, with a status table: every acceptance
  criterion of the specification roadmap, the test or run that proves it, or "Not done".
- New five-minute demonstration script (docs/DEMO.md) that uses only real data.
- `.env.example` lists the language model providers and the rate and reranking limits.

### Recorded run: fresh clone of `66bc434`, new Python 3.12 environment
```
pip install -r requirements.txt -r requirements-dev.txt : exit 0
ruff check, ruff format --check                         : clean (169 files)
mypy app                                                : no issues in 113 source files
pytest (CI=1)                                           : 441 passed
pip-audit                                               : no known vulnerabilities
npm ci, type-check, lint, build                         : exit 0
npm audit --audit-level=high                            : 0 vulnerabilities
docker build of the backend; model cache writable       : exit 0
all 13 migrations on an empty PostgreSQL 15.20          : applied
docker compose up: backend, Qdrant, Redis               : readiness 200, database ok
gitleaks detect (history of this branch)                : 23 commits, no leaks
python e2e/stack.py                                     : 11 passed
```
The migration and Compose checks used throwaway databases with a stand-in for Supabase's own
schemas.

### Not done or not verified
- `supabase db reset`, part of the work plan's final check, was not run: it erases a local
  database.
- The Compose worker service was not started; it downloads about 2 GB of models.
- Nothing has been pushed, so the GitHub workflows have never run.
- The demonstration script has not been rehearsed.

## Audit remediation, Phase 9 (security) — 28 November 2026

### Changed
- A token's algorithm header selects its check: HS256 with the shared secret, ES256 or RS256
  with the project's published keys.
- Administrators are users with `app_metadata.role = "admin"`. Evaluation writes and ingestion
  triggers require one; reading evaluation data requires sign-in; an ingestion job is visible to
  its owner and administrators.
- Only a signed-in request fetches and stores an unknown paper. Anonymous requests read what is
  already stored.
- Request bodies are limited to 1 MB, counted as they arrive, so a missing or false
  `Content-Length` does not get past.
- **The rate limit now works; before this it was never applied.** No middleware enforced it,
  and `slowapi`'s middleware, tried here, cannot find routes in the installed FastAPI and lets
  every request through. Requests are now counted before routing, per client address
  (`RATE_LIMIT`, default 200 per minute). `slowapi` is replaced by `limits`.
- The readiness route no longer returns database error text.
- `test_access_control.py` lists the public routes and fails if any other route works without
  sign-in. It also checks row level security under the Data API role.
- CI runs the backend, migration, website, browser and secret-scan jobs; `deploy.yml` publishes
  the backend image; `.pre-commit-config.yaml` scans for secrets before a commit.

### Recorded runs
```
ruff check, ruff format --check : clean (169 files)
mypy app                        : no issues in 113 source files
pytest tests (CI=1)             : 441 passed
pip-audit, npm audit            : no known vulnerabilities
gitleaks detect (git history)   : 30 commits scanned, no leaks
all 13 migrations, empty PostgreSQL 15.20 (stand-in auth and storage schemas) : applied
```
The website sources did not change after the Phase 8 gates. The first run of the new tests had
2 failures: no route was being checked, and requests over the limit were accepted.

### Not done or not verified
- Row level security is tested with a stand-in for Supabase's `auth` schema, not on a real
  local Supabase.
- The GitHub workflows have never run, and the pre-commit hook is not installed.

## Audit remediation, Phase 8 (workspace and website) — 28 November 2026

### Changed
- Workspace API: tags, note editing, 409 for a duplicate name, 403 for another user's items,
  the papers of a collection, a summary and the state of one paper.
- Website: the workspace, question, recommendation, review, graph and evaluation pages show
  stored data; papers can be saved, collected, tagged and annotated; typed API client; loading,
  error and empty states; sign out.
- The search page has strategy, year, source and open-access controls. The API supported
  filters, but the page had none.
- A paper's references can be listed by DOI, and an unknown paper is a 404, not an empty list.
- Browser tests (`python e2e/stack.py`): the ten workflows of PAPERTRAIL.md 14.3 and a
  question, on a throwaway PostgreSQL, Qdrant, Supabase Auth, API, worker and built website.
  The language model and file storage are stand-ins.

### Fault found by the browser tests (from Phase 5), fixed
The checking model was given up to 220 words around a quote. It then rejected sentences copied
from the passage, so true claims in answers and reviews were marked unverified. It now judges
the quoted sentences first, and the surrounding passage only if they leave the question open.
The Phase 5 tests used short passages and a stand-in model, so they did not show this.

Measured with `python -m app.evaluation.citation_probe ../e2e/fixtures/papers.json` (30 public
abstracts, real model `cross-encoder/nli-deberta-v3-small`), counting claims judged supported:
```
claims                                  count   passage only   quoted sentences first
sentence copied from the abstract         185       2  (1.1%)          185 (100.0%)
sentence from another paper               185       2  (1.1%)            3   (1.6%)
copied sentence, first number changed      27       0  (0.0%)            1   (3.7%)
```
The new rule also accepts wrong claims a little more often. The three accepted sentences from
other papers were general ones ("This survey aims to ...") cited to papers on similar topics;
the accepted alteration changed a year inside a reference. Copied sentences are the easiest
case: how often a correctly reworded claim is accepted has not been measured.

### Recorded runs
```
ruff check, ruff format --check : clean (166 files)
mypy app                        : no issues in 112 source files
pytest tests (CI=1)             : 351 passed
npm run type-check, lint        : no errors
python e2e/stack.py             : npm ci (382 packages), next build completed, 11 passed
```
Three earlier browser runs failed: a test matched a second paper whose title contains the
first one's; the fault above; and sign-up exceeding the sign-in server's 10 s limit on an
overloaded laptop (raised to 60 s in the test stack).

### Not done or not verified
- The browser run uses a stand-in language model and file storage, the smaller reranker and the
  quantized checking model.
- The citation graph page has no browser test, and the website has no page for submitting a PDF.
- The sign-in session is in cookies that page scripts can read; the specification asks for
  httpOnly cookies, which `@supabase/ssr` does not provide here.

## Audit remediation, Phase 7 (evaluation) — 28 November 2026

### Changed
- Experiments run the real index and record latency p50/p95/p99, nDCG, precision and recall at
  5/10/20, MRR, MAP, the models, BM25 parameters, index version and query count. A fixed query
  order makes a query limit repeatable; a repeated run replaces its results.
- `python -m app.evaluation.benchmark` loads the public BEIR SciFact test set (checksum
  pinned), runs the four strategies and compares Qdrant BM25 with `rank_bm25`. It refuses a
  database that holds other papers.
- Answer quality is reported as automated rates and, separately, human judgments
  (`rag_human_judgments`, new routes under `/evaluation/rag`).

### Deviation from the specification
- No 20-query benchmark annotated for this project exists. The public SciFact set is used
  instead and labelled as such; it measures this stack on biomedical claims, not on a user's
  library.

### Recorded run
```
ruff check, ruff format --check, mypy app : clean
pytest -q                                 : 329 passed
```
Benchmark numbers (commit `0aa597e`) are in
[docs/RESULTS_REGISTER.md](docs/RESULTS_REGISTER.md). `hybrid_rrf` ranked best; on 50 queries
`hybrid_rerank` ranked worse than it and took about 38 s per query.

## Audit remediation, Phase 6 (reviews, matrix, graph, recommendations) — 28 November 2026

### Changed
- Reviews take 2 to 20 papers. Each section retrieves the best passages of every paper (chunks,
  or the abstract without full text), and its claims pass the same two validators as answers.
  Evidence is stored per claim; `is_abstract_only` is recalculated on every generation.
- Markdown export numbers only citations that passed, marks other sentences unverified and lists
  references.
- Matrix cells are excerpts copied from a matching section, with page and passage, or
  "Not available in source". An abstract can only fill the research problem.
- Graph: papers cited and citing, citations among them, topic nodes, year and topic filters,
  expansion returning new nodes, isolated papers, 404 for unknown papers.
- Recommendations use stored embeddings: interest vector (30-day half-life, reading status),
  coupling and co-citation, topic overlap, publication year, MMR. Saved, dismissed and same-DOI
  papers are excluded; every run stores its configuration. Cold start says "recent open-access
  papers".
- Another user's review returns 403. Browser writes to generated sections are no longer allowed.

### Choices the specification does not fix
- `diversity_lambda` 0.3 is the weight of redundancy in MMR.
- A saved paper without a reading status weighs like "to_read"; "archived" weighs 0.2.
- Publication recency halves every 5 years.

### Recorded run
```
ruff check, ruff format --check, mypy app : clean
pytest -q                                 : 323 passed
```
### Not done or not verified
- The recommendation weights are untested starting values.
- With pypdf there are no section headings, so matrix cells other than the research problem
  stay unavailable.
- Review generation has only run with a stub language model.
- The pages that show claims, evidence and the matrix are part of Phase 8.

## Audit remediation, Phase 5 (question answering) — 28 November 2026

### Changed
- Evidence comes from hybrid search over `document_chunks_v1`, plus abstracts of papers with no
  readable full text, labelled as such; the top candidates are reranked. Another user's upload
  is excluded in the index filter and again in SQL.
- Passages containing instruction-like text are left out and counted; citation markers inside
  passage text are neutralized; instruction-like output is discarded (HTTP 502).
- Every factual sentence is a claim; a sentence without a citation counts against the fraction.
- Layer 1: passage exists, paper exists, was retrieved, the quoted words are in it, page matches.
  Layer 2: `cross-encoder/nli-deberta-v3-small` (pinned revision) with ONNX Runtime. If it cannot
  load, nothing is marked grounded and the response is flagged. The LLM-judge validator is gone.
- Claims and verdicts are stored in `evidence_citations`; each answer has a `rag_traces` row.
  Browser inserts into `evidence_citations` are no longer allowed.

### Recorded runs
```
ruff check, ruff format --check, mypy app : clean
pytest -q                                 : 299 passed
```
Real run on arXiv 1706.03762 (GROBID, real BGE embeddings and reranker, real NLI model).
**No language model was called**: eight claims were written by hand with quotes from the paper.
```
indexed 22 chunks in 13.1 s; reranker and NLI ready in 58.0 s (includes download)
latency: retrieval and rerank of 22 passages 16.3 s, validation 1.9 s
verdicts as expected: 6/8
  false claim judged "unrelated" instead of "contradicted" : 1 (six vs twelve layers)
  true claim judged "contradicted"                         : 1 ("The authors used the Adam optimizer")
  false or unrelated claims accepted as supported          : 0
```

### Not done or not verified
- No run with a real language model, so how often a model produces usable quotes is unknown.
- Eight hand-written claims are not a measurement of validator accuracy (see Phase 7).
- Reranking 100 candidates (the specified number, `RAG_CANDIDATES`) takes over a minute on
  this CPU with `bge-reranker-base`.
- The injection patterns are a heuristic list and can be evaded.

## Audit remediation, Phase 4 (documents) — 28 November 2026

### Changed
- Downloads follow at most 3 redirects by hand. Every hop must be HTTPS on port 443, on the
  allowlist (except verified Unpaywall locations) and resolve only to public addresses; the
  connection goes to the checked address while TLS verifies the hostname. The body is streamed
  under the 50 MB cap and must be `application/pdf` starting `%PDF-`.
- A repeated file is recorded as a duplicate. The PDF is stored at
  `papers/{paper_id}/{sha256}.pdf` (`research-pdfs`, or `user-documents` for uploads).
- Documents have an owner. Uploads are readable only by their owner (403 for others);
  `arxiv_oa` must be that paper's arXiv file and `unpaywall_oa` a location Unpaywall lists.
- GROBID is called at `GROBID_URL`, asynchronously, with sentence coordinates for page
  numbers; pypdf runs in a thread when GROBID fails, and `parser_used` records which ran.
- Chunks keep their own character offset and page number. Transient failures are retried three
  times; the reason for a failure is stored.
- Chunk vectors carry `owner_id` (an addition to the payload in 6.4). Removed `celery`.
- Tests no longer read the developer's `.env`.

### Recorded runs
```
ruff check, ruff format --check, mypy app : clean
pytest -q                                 : 241 passed
```
Real run: arXiv 1706.03762 downloaded from arxiv.org and processed with
`lfoppiano/grobid:0.8.0` and a throwaway PostgreSQL 17 (storage replaced):
```
download  : 2215244 bytes, sha256 bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697
grobid    : complete, 15 pages, 22 chunks, 33.2 s; first words on the recorded page 22/22
pypdf     : complete, 15 pages, 26 chunks, 5.0 s;  first words on the recorded page 26/26
```

### Not done or not verified
- Upload to a real Supabase Storage bucket has not been run.
- Token counts are estimates (words / 0.75); a dense chunk may exceed the encoder's 512 tokens
  and be truncated when embedded.
- Processing runs as an in-process background task (ADR-009 expects Celery here). A restart
  leaves unfinished documents `processing` or `pending`.

## Phase 3 fresh clone (`b18f181`)
```
pip install, ruff check, ruff format --check, mypy app : exit 0
pytest (CI=1)                                          : 175 passed
pip-audit, npm audit                                   : no known vulnerabilities
npm ci, type-check, lint, build                        : exit 0
docker build backend; model cache writable             : exit 0
```

## Audit remediation, Phase 3 (retrieval) — 28 November 2026

### Changed
- Search reads Qdrant. `paper_abstracts_v1` and `document_chunks_v1` each hold a 768-dimension
  cosine vector (`BAAI/bge-base-en-v1.5`) and a `Qdrant/bm25` sparse vector with IDF, HNSW
  m=16 and ef_construct=100, and the payload indexes of PAPERTRAIL.md 6.4.
- The four strategies take 150 candidates per retriever, fuse them with RRF (k=60, computed
  in the backend because Qdrant 1.12 does not take k) and rerank the top 50 with the model in
  `RERANKER_MODEL`. Filters are applied inside Qdrant.
- Search no longer calls providers or writes to the database. The response states `total`,
  `matching_filters`, the models used and `index_status`; an unreachable index or a model that
  cannot load returns 503.
- No substitute models: hash vectors are accepted only with `ENVIRONMENT=test`, and the
  indexing worker refuses to start if a model cannot load.
- Outbox: one-statement claim with `FOR UPDATE SKIP LOCKED`, exponential backoff, dead letter
  after five attempts (log event and `/health/ready`), release of claims older than five
  minutes, daily reconciliation, delete triggers, batched encoding.
- A paper is queued again when an indexed field or its list of providers changes.
- Evaluation runs use the same index, record models and parameters, and open their own session.
- Removed the in-memory ranking, the hash fallback and the lexical rerank fallback. The search
  page shows the index state and has page links.
- A name written "Family, Given" is now read correctly. It had left one paper stored twice.

### Deviations from PAPERTRAIL.md
- `author_names` also has a payload index, so that the author filter ignores case.
- `hybrid_rerank` pages through all 50 reranked results, not only 20.
- Changing the embedding model re-queues every paper into the same collection. Keeping the old
  collection until the new one is validated (6.5) needs a new collection suffix by hand.

### Recorded runs (working copy)
```
ruff check .                : All checks passed!
ruff format --check .       : 144 files already formatted
mypy app                    : Success: no issues found in 105 source files
pytest -q                   : 175 passed
pip-audit                   : No known vulnerabilities found
npm run type-check, lint    : no errors
npm run build               : completed
docker compose config -q    : ok
```
The integration tests use the test hash encoder and a stub reranker: they check retrieval
mechanics, not ranking quality.

### Real run with the real models
768 papers copied read-only from the online database into a throwaway PostgreSQL 17, migrations
applied from empty, then `python -m app.outbox.run_worker` and `uvicorn app.main:app` against it
and a throwaway Qdrant 1.12.6, on a 16-thread laptop CPU:
```
queue after indexing   : done 768, max attempts 1; 2.0 papers/s; ready 426 s after start
                         (includes the model download)
health                 : database ok, search_index ok, indexing_queue ok
latency, second call   : bm25_only 66-148 ms | dense_only 130-148 ms | hybrid_rrf 123-218 ms
                         hybrid_rerank 32.9-35.2 s
pagination             : page 1 and page 2 returned 10 each, 0 shared
filters                : year 2025-2026 101 matches, all returned years in range;
                         open access 654; source arxiv 431
worker and API logs    : 0 tracebacks
```
Reranking 50 stored abstracts alone:
```
BAAI/bge-reranker-base          34.5 s
Xenova/ms-marco-MiniLM-L-6-v2    5.4 s    (7 of the top 10 shared with bge)
```

### Not done or not verified
- `hybrid_rerank` with the specified model is too slow for interactive use on this CPU.
- Ranking quality is not measured (Phase 7). The speed figures use a local database.
- Migration `20261128000004` is not applied to the online database, and the running worker there
  is still the Phase 2 code with hash vectors. `.env` still sets `EMBEDDING_BACKEND=hash`, which
  this code refuses.
- Chunks are indexed, but nothing searches `document_chunks_v1` yet (Phase 5).
- `author:` alone with `bm25_only` finds nothing unless the name occurs in a title or abstract.
- The Compose images were not rebuilt in the working copy; GitHub CI has not run.
- The earlier duplicate rows stay in the online database. One other pair is the same work listed
  twice by OpenAlex under two DOIs with a malformed author name; the matching rules keep both.

## Online migrations applied and first harvest — 28 November 2026

Migrations `20261128000001`-`3` were applied to the online database in one transaction, after
comparing the schema before and after inside that transaction.
```
history versions added            : 20261128090144, 20261128090145, 20261128090146
schema items removed              : 1 (paper_references_has_target, replaced by a wider check)
schema items added                : 21
policies on shared/system tables  : 0
storage buckets                   : 3, all private
```

The first harvest into the online database (`python -m app.outbox.run_worker`, with
`CROSSREF_EMAIL` and `UNPAYWALL_EMAIL` blanked for the run) showed two faults that a local
database had hidden:

- A round trip to the database takes 387 ms (median) and each author cost two statements:
  15 papers in about 4 minutes. Authors and locks are now written in one statement each,
  matching uses one query, and a harvest cycle keeps one connection.
- SQL echo was on in development. It printed every query and its data, and non-ASCII names
  raised `UnicodeEncodeError` on Windows. Echo is removed and log output is UTF-8.

Gates after the fix (working copy; no frontend file changed since the clean-clone run of
`2a1de86`):
```
ruff check .           : All checks passed!
ruff format --check .  : 139 files already formatted
mypy app               : Success: no issues found in 108 source files
pytest -q              : 106 passed
new tests on old code  : 3 failed, 1 passed
```

The worker was then stopped and restarted. Read-only counts about 6 minutes after the restart:
```
papers 85 | paper_sources 85 | paper_references 2497 | authors 426
papers without a source 0 | duplicate DOIs 0 | duplicate title+year groups 0
index queue: 73 done, 14 pending | worker log: 0 tracebacks, 0 warnings
```
Not yet seen: the bootstrap reaching 2,000 papers, and citation links in this database (0 so
far; they are resolved when the first harvest cycle ends). The index uses the `hash` embedding
setting until Phase 3.

## Online database reconciliation — 28 November 2026

A read-only inspection of the online database (PostgreSQL 17.12) found two applied migrations
that were not in the repository. They enable row level security on the shared tables and remove
direct Data API reads of documents, chunks and ingestion jobs.

**Correction:** an earlier note said the public key could read the online tables. It could not:
that applied to the local database only, and the online test could not distinguish an empty table
from a blocked one.

- Copied `20261121000004_security_hardening` and `20261121000005_restrict_direct_data_api_reads`
  from the online migration history into the repository.
- Renumbered the pending migrations to `20261128000001`-`3` so they follow them.
- Removed every Data API read policy from the pending migrations, including the one on
  `ingestion_jobs`. This is stricter than PAPERTRAIL.md 5.1.
- Integration tests now run on PostgreSQL 17, like the online database.

Rehearsal on PostgreSQL 17 (schema comparison; the online database was only read):
```
online constraints/policies removed : 1 (paper_references_has_target, replaced by a wider check)
added to the online schema          : 21 (harvest_state, 4 columns, 5 indexes, normalize_title)
policies or RLS changed on existing tables : 0
repository-from-empty vs online-after-change differences : 0
pytest tests -q                     : 102 passed
```
Applied later the same day (see above). `supabase/config.toml` still declares PostgreSQL 15 for
local development.

## Audit remediation, Phase 2 (ingestion) — 28 November 2026

### Changed
- One write path (`ingestion/persist.py`) for search, ingestion jobs and the harvester. Matching order: DOI, title + first author + year, provider id; merges fill empty fields only; concurrent writers are serialized. Fixes the ORCID insert failure and duplicate rows for papers without a DOI.
- No made-up ids: search and paper detail return stored rows only and report failures (503/502, `degraded` in search metadata, a notice in the UI). HTTP errors use the standard response envelope.
- Providers: shared Redis token bucket and response cache; failures raise; OpenAlex null-object crash, reference ids, API key header, 100 per page; arXiv 1 request per 3 s; reference and citation lookups for OpenAlex and Semantic Scholar; Crossref reference DOIs; Unpaywall wired and skipped without a configured email.
- References are stored, their DOIs looked up, cited works linked, and the most cited missing works fetched.
- Harvester runs beside the outbox worker: bootstrap to 2,000 papers, daily refresh, checkpoints, per-provider budget pauses, one active instance, cap of 10,000.
- New migration: `normalize_title` index, reference columns and uniqueness, `harvest_state` (renumbered `20261128000003`, see below).
- Removed the unused in-memory deduplicator; `types-redis` removed (redis ships its own types); respx 0.23.1.

### Recorded runs (working copy)
```
ruff check app tests            -> All checks passed!
ruff format --check app tests   -> 137 files already formatted
mypy app                        -> Success: no issues found in 108 source files
pytest tests -q                 -> 101 passed (72 unit/security, 29 integration on postgres:15-alpine)
pip-audit                       -> No known vulnerabilities found
npm run type-check / lint       -> exit 0
npm run build                   -> Compiled successfully; 13/13 static pages
npm audit --audit-level=high    -> found 0 vulnerabilities
```
Fresh clone of `2a1de86` with a new Python 3.12 virtualenv, `CI=true` (no test may skip):
```
ruff check / format --check     -> All checks passed! / 137 files already formatted
mypy app                        -> Success: no issues found in 108 source files
pytest unit integration security -> 101 passed
pip-audit                       -> No known vulnerabilities found
npm ci                          -> 379 packages; found 0 vulnerabilities
npm run type-check / lint       -> exit 0
npm run build                   -> Compiled successfully; 13/13 static pages
npm audit --audit-level=high    -> found 0 vulnerabilities
```
Live harvest into a throwaway database (real OpenAlex and arXiv, no key or email sent;
2 topics, page size 25, minimum 80):
```
cycle 1: mode=bootstrap pages=4 inserted=122 updated=3 linked=478 total=122
cycle 2: mode=refresh   pages=4 inserted=123 updated=2 linked=370 total=245
papers 245 | sources 248 (arxiv 100, openalex 148) | papers without a source 0
duplicate normalized title+year 0 | with abstract 244 | references 9377
references with DOI 2573 | linked (graph edges) 848 | jobs completed 8
database size 16 MB | throttle backend: redis
```

### Not done or not verified
- The hosted database is not filled: `DATABASE_URL` still points to the local database, and migrations 004-006 are applied to neither.
- Until `20261128000003` is applied to the database in `DATABASE_URL`, storing papers fails (search returns 503) and the harvester waits.
- Semantic Scholar, Crossref and Unpaywall limits are unverified [U]; their adapters were not exercised against the live services.
- `search` still fetches live per request and page 2 is still empty (Phase 3).
- `GET /ingestion/jobs/{id}` is still readable by any signed-in user (Phase 9).

## Audit remediation, Phase 1 (build) — 28 November 2026

Commit under test: `b3b087e`.

### Changed
- Backend: ruff, ruff format and strict mypy are clean. B008 is ignored per file for FastAPI route modules only.
- Dependencies: upgraded FastAPI (Starlette 1.10.0), PyJWT, cryptography, python-multipart, pypdf, pytest; added defusedxml.
- Frontend: Next.js 15.5.29 with React 19.2.9, patched Supabase and PostCSS packages, ESLint config, no `any`.
- Behaviour: untitled provider records are skipped; the login page rejects off-site `next` targets; regenerating a review section updates `is_abstract_only`; swallowed exceptions are now logged.
- Compose: container service URLs, `/healthz` probe without curl, Qdrant 1.12.6, worker in the default profile, `BACKEND_PORT`, GROBID profile renamed `phase6` -> `pdf`, one outbox consumer (`RUN_WORKER_IN_API=false`).
- Added migration `20261120000005_storage_buckets.sql`.
- CI: removed the invalid job-level `hashFiles` condition; added frontend build and `npm audit`.

### Recorded runs (fresh clone, new Python 3.12 virtualenv)
```
ruff check app tests            -> All checks passed!
ruff format --check app tests   -> 122 files already formatted
mypy app                        -> Success: no issues found in 103 source files
pytest tests -q                 -> 35 passed
pip-audit -r requirements.txt -r requirements-dev.txt -> No known vulnerabilities found
npm ci                          -> added 379 packages; found 0 vulnerabilities
npm run type-check              -> exit 0
npm run lint                    -> exit 0 (--max-warnings=0)
npm run build                   -> Compiled successfully; 13/13 static pages
npm audit --audit-level=high    -> found 0 vulnerabilities
```
After adding the worker-flag and untitled-record tests (working copy):
```
ruff check app tests            -> All checks passed!
ruff format --check app tests   -> 125 files already formatted
mypy app                        -> Success: no issues found in 103 source files
pytest tests -q                 -> 42 passed
```

### Local container checks
- `docker compose up -d --wait qdrant redis`: both healthy.
- `BACKEND_PORT=8001 docker compose up -d --wait backend`: healthy; reached `http://qdrant:6333` (200); API worker disabled.
- Worker container (database deliberately unreachable): started and reached Qdrant by service name.
- Migrations 004 and 005 (005 twice) and `seed.sql` applied inside a rolled-back transaction on the local Supabase database: no errors, three private buckets.
- The existing Qdrant volume was reused by 1.12.6: `paper_abstracts` green, 110 points.

### Not done or not verified
- GitHub Actions has not run: nothing has been pushed.
- `supabase db reset` from an empty database was not run, to avoid erasing local data.
- Migrations 004 and 005 are applied to neither the local nor the hosted database.
- With `DATABASE_URL` or `OPENAI_BASE_URL` pointing at `localhost`, Compose containers cannot reach them.
- No frontend test framework yet, so the login redirect check has no automated test (Phase 8).
- `celery` is still listed in requirements although the worker does not use it (decide in Phase 4).
- The planned title+year unique index is replaced by a provider-id upsert key in Phase 2.

## Production Fixes — 22 November 2026

- Made the outbox worker fail gracefully while Qdrant is unavailable; it retries every 15 seconds and logs a single warning until recovery instead of repeatedly raising connection-refused errors.

- Removed frontend seed/fallback paper records and all mock paper detail, PDF, reference, and recommendation fallbacks.
- Search now always combines database records with live OpenAlex/arXiv provider results and performs provider deduplication.
- Paper detail resolution now uses the requested DOI/arXiv/provider ID and resolves open-access PDF URLs through live provider metadata and Unpaywall.
- Added real Qdrant paper/chunk upsert and delete handling to the indexing outbox worker.
- Added OpenAI and Anthropic LLM providers and corrected the configured provider setting name.
- Citation semantic validation now uses the configured LLM as an NLI-style fail-closed verifier instead of token overlap.
- Fixed missing-auth responses to return `401` with `WWW-Authenticate: Bearer`.
- Fixed the initial migration order for the Qdrant outbox table.

## Phase 0 - Baseline Audit Findings

### 1. Ruff Lint Check (`ruff check app tests`)
- **Total Errors**: 207 errors found across `app/` and `tests/`.
- **Key Categories**:
  - `B008`: Do not perform function call `Depends` in argument defaults (FastAPI dependency convention).
  - `S608`: Possible SQL injection vector via string-based query construction.
  - `B904`: Missing `raise ... from err` or `raise ... from None` inside except clauses.
  - `F401`: Unused imports across multiple modules.
  - `I001`: Unsorted/unformatted import blocks.
  - `E501`: Line length exceedances (>100 chars).

### 2. Ruff Format Check (`ruff format --check app tests`)
- **Status**: 31 files would be reformatted, 87 files formatted.

### 3. Mypy Type Check (`mypy app`)
- **Status**: Found 30 errors in 14 files (checked 102 source files).
- **Key Failures**:
  - `app/rag/llm_provider.py`: `"Settings" has no attribute "llm_provider"` (AttributeError).
  - `app/workspace/router.py`: `Name "HTTPException" is not defined` (NameError).
  - `app/papers/service.py`: `Argument "id" to "PaperResponse" has incompatible type "str"; expected "UUID"`.
  - `app/workspace/repository.py` & `app/reviews/projects.py`: `Result[Any]` has no attribute `rowcount`.
  - `app/providers/`: Type parameter mismatches and `str | None` assignment errors.

### 4. Pytest Suite (`pytest tests -v`)
- **Status**: 32 passed, 1 failed.
- **Failing Test**:
  - `tests/security/test_auth_enforcement.py::test_me_without_token_returns_401`: FastAPI `HTTPBearer` returned `403 Forbidden` instead of `401 Unauthorized` with `WWW-Authenticate` header when credentials are missing.

---

## Phase 1 & 2 - Crash Bugs & Seamless Live Fetch Remediations

- **Seamless Live-Fetch & Persistence**:
  - Implemented automatic resolution in `papers/service.py` via `app/ingestion/live_fetch.py`: if a paper is not in the database, it live-fetches metadata from OpenAlex (by DOI) or arXiv (by arXiv ID), persists to Postgres, and returns instantly.
  - Search endpoint (`POST/GET /api/v1/search`) searches local Postgres DB first; if empty, it queries OpenAlex and arXiv live, persists the results for future requests, ranks them with the requested strategy, and returns real papers.
  - Removed all fabricated seed data and manual ingestion panels.
- **Frontend Crash Bugs Resolved**:
  - Fixed `SiteHeader.tsx` importing `@/lib/supabase/server` with `cookies` from `next/headers`, which broke all client-side pages (`/graph`, `/reviews`, `/recommendations`, `/evaluation`, `/workspace`). Converted `SiteHeader.tsx` to a robust client component.
  - Resolved `next/font` variable font axis failure (`Axes can only be defined for variable fonts`) in `app/layout.tsx` by using standard web fonts with Inter and Fraunces fallbacks.
  - Added `<Suspense>` boundaries around `useSearchParams()` in `app/graph/page.tsx` and `app/(auth)/login/page.tsx`.
  - Patched Next.js `recursive-delete.js` to handle OneDrive cloud reparse points gracefully on Windows (`EINVAL` readlink error).
  - All 12 Next.js routes now build with 0 errors (`next build` passes).
- **Backend Architecture & Routes**:
  - Reordered routes in `papers/router.py`: `GET ""` (list) and `GET "/{paper_id}/references"` registered before `GET "/{paper_id:path}"` catch-all.
  - Implemented `get_paper_by_doi` in `papers/repository.py`.
  - Added `llm_provider` setting with `PAPERTRAIL_LLM_PROVIDER` alias in `core/config.py`.
  - Converted FastAPI `startup`/`shutdown` handlers to modern `@asynccontextmanager` `lifespan(app)` in `main.py`.
  - Fixed Python 3.10 `datetime.UTC` compatibility in ingestion adapters.
  - All 35 pytest unit and security tests pass with 100% success rate.

