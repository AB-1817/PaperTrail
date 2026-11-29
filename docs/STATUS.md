# Status against the specification

Each row is an acceptance criterion from [PAPERTRAIL.md](../PAPERTRAIL.md). **Met** means the
linked test or recorded run shows it. Anything else says **Not done**, with what is missing.

The phase numbers here are those of the roadmap in PAPERTRAIL.md (Part 16).
[CHANGES.md](../CHANGES.md) numbers its entries by a separate work plan, which groups the work
differently: literature reviews, for example, are roadmap Phase 7 and work-plan Phase 6.

Test names refer to [backend/tests](../backend/tests/); "browser N" is workflow N in
[workflows.spec.ts](../frontend/e2e/workflows.spec.ts); runs are recorded in
[CHANGES.md](../CHANGES.md) and [RESULTS_REGISTER.md](RESULTS_REGISTER.md).

| Roadmap phase | Met | Not done |
| --- | --- | --- |
| [0: design review](#phase-0-design-review) | 4 | 2 |
| [1: foundation](#phase-1-foundation) | 5 | 1 |
| [2: ingestion](#phase-2-ingestion) | 5 | 1 |
| [3: search](#phase-3-search) | 6 | 1 |
| [4: workspace](#phase-4-workspace) | 5 | 1 |
| [5: recommendations](#phase-5-recommendations) | 5 | 0 |
| [6: documents and questions](#phase-6-documents-and-questions) | 6 | 1 |
| [7: literature reviews](#phase-7-literature-reviews) | 6 | 0 |
| [8: citation graph](#phase-8-citation-graph) | 4 | 0 |
| [9: evaluation](#phase-9-evaluation) | 4 | 3 |
| [10: release](#phase-10-release) | 2 | 3 |
| **Total** | **52** | **13** |

### Phase 0: design review

| Criterion | Status | Evidence |
| --- | --- | --- |
| Provider rate limits verified or marked unverified | Met | [INGESTION_PROVIDERS.md](INGESTION_PROVIDERS.md) |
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
| All four strategies work and differ | Met | [Benchmark run](RESULTS_REGISTER.md), `test_search.py` |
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
| An arXiv PDF is downloaded, parsed, split and indexed | Met | Recorded run with GROBID and local Supabase Storage (CHANGES.md, live checks) |
| A private network address is rejected | Met | `test_fetcher.py`, `test_security.py` |
| An answer about a paper carries a citation, from a real model | Met | Recorded run with `openai/gpt-oss-20b` (CHANGES.md, live checks) |
| Each citation passes the structural check | Met | `test_validators.py`, `test_a_supported_claim_is_grounded_and_recorded`. In the live answer all 5 passed |
| An unsupported claim is marked | Met | `test_uncited_and_unsupported_claims_lower_the_fraction` |
| Under 60% verified is marked insufficient | Met | same test; the live answer, at 40%, was marked insufficient |
| A Celery worker retries three times | Not done | Processing runs inside the API process; its retries are tested by `test_transient_failures_are_retried` |

### Phase 7: literature reviews

| Criterion | Status | Evidence |
| --- | --- | --- |
| Three papers generate all nine sections | Met | `test_all_nine_section_types_generate_for_three_papers`, stand-in model. With a real model, three sections have been generated for two papers |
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
| The four strategies give different scores | Met | [Benchmark run](RESULTS_REGISTER.md) |
| Metric calculations tested against known values | Met | `test_metrics.py` |
| An experiment without results shows as pending | Met | browser 9 |
| No hardcoded metric values | Not done | No automated check |
| Re-running an experiment reproduces its scores | Met | `test_the_run_scores_every_strategy_and_records_how` |
| 50 annotated benchmark queries | Not done | A public benchmark is used instead |
| Ragas scores | Not done | Not integrated |

### Phase 10: release

| Criterion | Status | Evidence |
| --- | --- | --- |
| All browser tests pass | Met | Recorded run (CHANGES.md, Phase 10), before the answer-checking fixes of 29 November |
| No high-severity dependency vulnerabilities | Met | `pip-audit` and `npm audit` (CHANGES.md, Phase 9) |
| Readiness returns 200 in production | Not done | Not deployed |
| Documentation complete and accurate | Not done | No automated check |
| CI passes on a clean checkout | Not done | The same checks passed on a fresh copy on one laptop (CHANGES.md, Phase 10); the GitHub workflows have never run |
