# Academic Ingestion Providers

Limits marked **verified** were read from the provider's own documentation on the date shown.
**[U]** means unverified: the client uses a conservative value.

| Provider | Used for | Auth | Client limit | Provider rule | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| OpenAlex | search, metadata, references, citations, harvest | optional `OPENALEX_API_KEY`, sent as a bearer header | 8 req/s | 10 req/s without key, 30 with. Daily budget $0.10 without key, $1 with a free key | verified 2026-11-28 |
| arXiv | preprint search and harvest | none | 1 req per 3 s, one connection | the same; limit applies across all your machines | verified 2026-11-28 |
| Semantic Scholar | search, references, citations | optional `SEMANTIC_SCHOLAR_API_KEY` | 0.5 req/s (1 keyed) | documentation page could not be read | [U] |
| Crossref | search, DOI records, reference DOIs | optional `CROSSREF_EMAIL` | 5 req/s | not checked | [U] |
| Unpaywall | open-access PDF links | `UNPAYWALL_EMAIL` required | 5 req/s | documentation page could not be read | [U] |

## OpenAlex notes (verified 2026-11-28)
- The `mailto` parameter is ignored since the polite pool was retired.
- Cost per 1,000 calls: single work free, list/filter $0.10, search $1.
- `per_page` maximum is 100. Page-number paging stops at 10,000 results; cursor paging needs a key.
- `from_updated_date` and `from_created_date` need a paid plan, so refresh uses
  `from_publication_date` with an upper bound of today (some records are dated in the future).
- `concepts` are deprecated; the adapter reads `topics`.
- Up to 100 ids per request with `filter=openalex:W1|W2`.
- References are OpenAlex work ids. DOIs are looked up in batches and stored in
  `paper_references.doi_fallback`.

## Shared client behaviour
- Token bucket and response cache live in Redis, shared by the API and the worker. Without
  Redis the same limits apply per process; `/api/v1/health/ready` reports this as degraded.
- Cache lifetime: 1 hour for searches, 24 hours for single records and for arXiv.
- Retries: transport errors, 429 and 5xx, up to 3 attempts, honouring `Retry-After`.
- A spent daily budget pauses that provider until the reset time the provider reports.
- Failures raise; they are never returned as empty results.

## Matching and merging (`app/ingestion/persist.py`)
1. DOI, 2. normalized title + first author family name + year, 3. (provider, provider id).
A match adds a source record and fills empty fields only. Authors are matched by ORCID only.

## Harvester
Runs next to the outbox worker. It pages through `HARVEST_TOPICS` on OpenAlex and arXiv until
`HARVEST_MIN_PAPERS`, then fetches new publications every `HARVEST_INTERVAL_HOURS`, never
growing past `HARVEST_MAX_PAPERS` through refresh or reference expansion. Checkpoints are in
`harvest_state`; every page is a row in `ingestion_jobs`. A database advisory lock allows one
active harvester.

## Deviation from PAPERTRAIL.md 5.1
Shared and system tables are not readable through the Supabase Data API, even by signed-in
users (migrations `20261121000004` and `20261121000005`). All reads go through the backend.

## Deviation from PAPERTRAIL.md 4.3
`raw_metadata` omits OpenAlex's abstract index, referenced works and related works, which are
already stored in normalized form. Set `STORE_FULL_RAW_METADATA=true` to keep everything.
