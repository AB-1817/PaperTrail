# PaperTrail

**Find research papers, ask them questions, and see which sentences of the answer their
sources actually support.**

PaperTrail collects papers from open scholarly services, searches them by keyword and by
meaning, and writes answers and literature review sections with a language model. It then
checks every sentence against the passage it cites, and marks the ones that fail.

![An answer in PaperTrail: each sentence is marked verified or not, with the passage it cites](docs/images/answer.png)

*A real answer from `openai/gpt-oss-20b` over the project's library, recorded on 29 November
2026 and shown in the website. Two of its five sentences passed the check.*

> **State of the project.** Built and tested on one laptop; not deployed. 52 of the 65
> acceptance criteria in the [specification](PAPERTRAIL.md) are proven by a test or a
> recorded run ([status](docs/STATUS.md)). The support check is strict and often rejects
> sentences that are correct ([known limits](#known-limits)).

## Contents

- [What it does](#what-it-does)
- [Screens](#screens)
- [How it works](#how-it-works)
- [Measured results](#measured-results)
- [Run it locally](#run-it-locally)
- [Configuration](#configuration)
- [API](#api)
- [Tests](#tests)
- [Known limits](#known-limits)

## What it does

| Area | What you get |
| --- | --- |
| **Library** | A harvester collects paper metadata and references from OpenAlex and arXiv. Ingestion jobs can also use Semantic Scholar and Crossref. Unpaywall adds open-access links |
| **Search** | Keyword (BM25), meaning (dense vectors), both fused, or fused and reranked. Filters for year, open access, topic, source, author and DOI |
| **Workspace** | Saved papers, reading status, collections, tags and notes |
| **Documents** | Downloads an open-access PDF, stores it privately, splits it into passages with page numbers and indexes them |
| **Questions** | Answers built from retrieved passages. Each factual sentence is checked and marked |
| **Reviews** | Nine kinds of review section over 2 to 20 papers, a comparison matrix and Markdown export |
| **Citation graph** | Papers cited and citing, citations among them, and topics |
| **Recommendations** | Based on saved papers, citation links, topics and year, with the numbers behind each |
| **Evaluation** | Retrieval metrics and latency from stored relevance judgments |

## Screens

Search, with the strategy and filters in view and the sources of each result:

![Search results with strategy and filter controls](docs/images/search.png)

A literature review section. The third sentence presents a remark about a method's efficiency
as a limitation its authors admit. The support check rejected it, and the side panel shows the
words it cited.

![A review section with unverified sentences, one opened beside its source passage](docs/images/review.png)

## How it works

```mermaid
flowchart LR
    W[Next.js website] -->|sign in| AU[Supabase Auth]
    W -->|REST| API[FastAPI backend]
    API --> DB[(PostgreSQL)]
    API --> Q[(Qdrant index)]
    API --> ST[Supabase Storage]
    API --> LM[Language model]
    API --> GR[GROBID PDF parser]
    P[OpenAlex and arXiv] --> WK[Worker]
    WK -->|harvest| DB
    DB -->|indexing queue| WK
    WK -->|vectors| Q
```

PostgreSQL holds the authoritative data. The Qdrant index is rebuilt from it. Redis shares
rate limits and provider responses between processes.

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

A change to a paper adds a queue row in the same transaction. The worker claims rows with
`FOR UPDATE SKIP LOCKED`, retries failures with growing delays and stops after five attempts,
which `/api/v1/health/ready` then reports. A daily reconciliation queues anything missing.

### Checking answers

```mermaid
flowchart TD
    A[Question] --> B[Search passages, then rerank them]
    B --> C[Model writes sentences, each citing a passage and quoting it]
    C --> D{Are the quoted words in that passage?}
    D -- no --> U[Not verified]
    D -- yes --> E{Does a second model judge the sentence supported?}
    E -- no --> U
    E -- yes --> V[Verified]
```

1. **Is the citation real?** The passage exists, was among those retrieved, belongs to the
   cited paper, contains the quoted words (at least four words, 90% similarity) and is on the
   stated page.
2. **Does the passage support the sentence?** A natural-language-inference model
   (`cross-encoder/nli-deberta-v3-small`) must judge it entailed with a score of 0.5 or more.
   It reads the quoted sentences first, and the surrounding passage only if they leave the
   question open.

A factual sentence without a citation counts as unverified. An answer with fewer than 60% of
its claims verified is marked insufficiently grounded. If the checking model cannot load,
nothing is marked verified.

**"Verified" means these two automated checks passed.** It is not proof that the sentence is
true, or that it answers the question well.

## Measured results

### Answers from a real language model

Eight requests to `openai/gpt-oss-20b` on 29 November 2026, over a local library of 111
papers, three of them processed from PDF. The early requests exposed faults that were fixed along the
way: an empty reply, and two review sections without usable citations. For the other five
texts, rechecked with the current code:

| Measure | Result |
| --- | --- |
| Quotes found in the cited passage | 21 of 22 |
| Sentences that passed both checks | 7 of 24 |

In one answer, three sentences were rejected. Compared with their sources by hand, two were
supported and one was partly supported. This is a small run with prompts that changed between
requests, not an accuracy measurement. [Every request](docs/RESULTS_REGISTER.md).

### Retrieval

[BEIR SciFact](docs/RESULTS_REGISTER.md), a public benchmark of 5,183 biomedical abstracts
and 300 queries, at commit `0aa597e`. It measures this stack, not your library.

| Strategy | nDCG@10 | MRR | Median time per query |
| --- | --- | --- | --- |
| `bm25_only` | 0.6830 | 0.6514 | 71 ms |
| `dense_only` | 0.7364 | 0.7027 | 291 ms |
| `hybrid_rrf` (default) | 0.7404 | 0.7145 | 329 ms |

`hybrid_rerank` was run on 50 of the queries. It ranked worse than `hybrid_rrf` (nDCG@10
0.797 against 0.839) and took about 38 seconds per query on a laptop CPU.

### The support check on known cases

On 30 public abstracts, claims judged supported:

| Claim | Supported |
| --- | --- |
| A sentence copied from the cited abstract | 185 of 185 |
| A sentence taken from another paper | 3 of 185 |
| A copied sentence with a number changed | 1 of 27 |

Copied sentences are the easiest case. Reworded ones fare much worse, as the live run shows.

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

For questions and reviews, set `PAPERTRAIL_LLM_PROVIDER` and that provider's key. These
features send passages from papers to the provider.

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

### Against a local Supabase, without editing `.env`

If `.env` points at a hosted project, `python scripts/run_local.py` starts the backend on port
8001 against the local Supabase containers, with its own search index and no harvesting. Point
`NEXT_PUBLIC_API_URL` at `http://localhost:8001`.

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
| `GROQ_MODEL` | Default `openai/gpt-oss-20b` |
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

## Known limits

**Answers and reviews**

- The support check rejects many reworded sentences that are correct, so answers are often
  marked insufficiently grounded. Its accuracy on reworded claims has not been measured.
- It also accepts some wrong ones: 3 of 185 sentences from other papers, and 1 of 27 with a
  changed number.
- "Verified" does not mean relevant. A review section can cite background sentences that are
  accurate but do not answer the section's question.
- Models do not always follow the citation format. In the live run, review sections that
  compare methods copied very long quotes and were cut off at the 1,200-token output limit.
- A rate limit from the model provider is returned as an error; the request is not retried.
- The check for instructions hidden in paper text is a list of patterns and can be evaded.

**Documents and search**

- The website has no page for submitting a PDF. Use `POST /api/v1/documents/ingest`.
- Uploads have been tried against a local Supabase Storage, not a hosted one.
- Document processing and ingestion jobs run inside the API process. A restart leaves
  unfinished ones as pending or processing.
- Passage lengths are estimated from word counts, so a dense passage may be cut short when
  embedded.
- `bge-reranker-base` took 35 seconds or more per search on the development laptop. The
  smaller reranker was about six times faster; its quality has not been measured.
- `author:` with `bm25_only` finds nothing unless the name also appears in a title or abstract.

**Running it for others**

- Not deployed, and the GitHub workflows have never run.
- The rate limit is counted per client address in each API process. The website runs searches
  from its own server, so all visitors' searches share one limit.
- The sign-in session is kept in cookies that page scripts can read (`@supabase/ssr`). The
  specification asks for httpOnly cookies.
- Recommendation weights are untested starting values.
- Database queries have not been profiled, and the connection pool is not tuned for load.
- `supabase/config.toml` declares PostgreSQL 15; the hosted database used here runs 17.
- The repository has no license file.