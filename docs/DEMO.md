# Five-minute demonstration

Every paper, passage and number shown comes from your own database and the providers it was
filled from. Nothing is seeded or made up for the demo.

## Before you start

1. Start the app as described in the [README](../README.md#run-it-locally).
2. Let the worker run until the library has a few hundred papers and
   `GET /api/v1/health/ready` reports `search_index: ok`. Indexing takes a while on a laptop.
3. For the last two demonstrations (**Ask** and **Reviews**), configure a language model
   (`PAPERTRAIL_LLM_PROVIDER`). These steps send passages from papers to that model, and a paid
   provider charges for it. They have been tried with a real model
   ([results](RESULTS_REGISTER.md#live-language-model--29-november-2026)), but this script has
   not been rehearsed from start to finish.
4. Register once at `http://localhost:3000/register`. A hosted Supabase project may ask you to
   confirm the address.
5. Process one PDF ahead of time (below), so that the demo does not wait for it.

### Process one PDF

The website has no page for this yet. In a Bash shell, with your own values:

```bash
API=http://localhost:8000/api/v1
TOKEN=$(curl -s "$SUPABASE_URL/auth/v1/token?grant_type=password" \
  -H "apikey: $SUPABASE_ANON_KEY" -H "Content-Type: application/json" \
  -d '{"email":"you@example.org","password":"your-password"}' |
  python -c "import json,sys; print(json.load(sys.stdin)['access_token'])")

# Fetches the paper into the library if it is not there yet.
PAPER=$(curl -s "$API/papers/1706.03762" -H "Authorization: Bearer $TOKEN" |
  python -c "import json,sys; print(json.load(sys.stdin)['id'])")

curl -s -X POST "$API/documents/ingest" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"paper_id\":\"$PAPER\",\"access_type\":\"arxiv_oa\",
       \"source_url\":\"https://arxiv.org/pdf/1706.03762\"}"
```

`GET $API/documents/status/{document_id}` shows `complete` when it is ready. With GROBID
running, section names and the comparison matrix are better.

## The demonstration

| Minute | Do | Point out |
| --- | --- | --- |
| 0:00 | **Search** for a topic the harvester collects, such as "retrieval augmented generation". Switch the strategy and set a year filter | The number of indexed papers, the source of each result, and how the filters change the list |
| 1:00 | Open a result. **Save** it, set a reading status, add it to a new collection and write a note. Reload | Metadata and references come from the providers; your own entries survive a reload |
| 2:00 | Open **Citation Graph** for that paper and expand one node. Filter by year | Every edge is a stored reference or topic |
| 2:30 | Save two more papers, then open **Recommendations** | Each suggestion states the similarity, shared references and topics behind it. Dismiss one |
| 3:00 | Open **Ask** and put a question about the processed paper. Click a source number | The share of claims verified, the page and passage behind a claim, and any unverified sentence |
| 4:00 | Open **Reviews**, create a project with two or more saved papers, generate an overview, open the matrix and export Markdown | "Abstracts only" where no full text was processed; "Not available in source" in the matrix |
| 4:40 | Show [RESULTS_REGISTER.md](RESULTS_REGISTER.md) | Which strategy did best on the public benchmark, and how long each took |

## Say this when asked

- "Verified" means the quoted words are in the cited passage and a checking model judged that
  the passage supports the sentence. It does not prove the sentence true.
- "Unverified" does not mean false. The checking model is strict and rejects many correct
  sentences.
- Benchmark numbers come from a public biomedical dataset, not from your library.
- The Evaluation Lab page lists experiments stored in the database the app is connected to.
  The public benchmark runs in a separate, empty database.
