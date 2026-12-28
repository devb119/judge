# Phase 4 retrieval evaluation

The benchmark uses 28 queries against three Acts and four versions of the preserved Phase 3 corpus. It covers exact references, definitions, paraphrases, schedule ambiguity, historical requests, and questions outside the corpus. Expected results are pinned by official Act ID, native source anchor, and source-stated validity start. The CLI refuses to score a corpus that lacks those benchmark references. [Benchmark cases](../backend/judge_api/rag/benchmark.json) · [Official corpus and version record](../data/README.md)

The Criminal Code benchmark distinguishes the enclosing and Schedule 1 sections numbered 1. It also checks the two separately numbered punishment clauses whose QuILLS records have section-shaped anchors. The retrieval API preserves the stored path and uses the official grouping when it labels or matches those clauses. [Official Criminal Code reprint](https://www.legislation.qld.gov.au/view/whole/html/inforce/2026-12-14/act-1899-009)

## Method

Each mode gets the same queries, a top-10 result limit, and 60 ranking candidates. All modes share the exact-reference path. Recall@5 and Recall@10 average per-query recall across the 23 queries with expected provisions. MRR@10 uses the first expected hit and assigns zero when there is none. The ranked-only subset excludes the nine exact-reference cases. The five no-coverage cases are reported separately. Citation checks compare each returned citation and represented path with the stored official ID, version metadata, anchor, and URL. They measure source traceability. Latency measures the local retrieval service with context expansion disabled. It excludes browser, HTTP, and internet transit times.

## Reproduce

Import the current three Acts and the Evidence Act reprint selected for 15 August 2026. Confirm that their version dates match the ones in the Phase 3 verification record. Apply Alembic migrations and activate the backend virtual environment before running the commands.

```sh
python -m judge_api.rag.cli build-chunks
python -m judge_api.rag.cli index --provider mock
python -m judge_api.rag.cli evaluate --provider mock
```

To evaluate lexical retrieval and exercise fallback without embeddings, use `evaluate --provider none`. For an authorised live OpenAI comparison, first index the OpenAI space, then run `evaluate --provider openai --confirm-paid`. [OpenAI embeddings guide](https://developers.openai.com/api/docs/guides/embeddings)

## Results on 27 December 2026

The native PostgreSQL 17.12 instance with pgvector 0.8.2 retained all 16,799 source provision records. Strategy `quills-structure-v2` built 5,742 chunks, including 380 non-operative lexical records, across the four versions. The mock provider indexed 5,362 chunks at 256 dimensions. The repeat build reported four unchanged versions, and the repeat index generated zero embeddings. All 23 distinct expected citations were also checked against the archived official XML anchors.

| Requested mode | Recall@5 | Recall@10 | MRR@10 | Citations correct | Wrong-version hits | p50 / p95 latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 0.8478 | 0.9130 | 0.6961 | 161/161 | 0 | 26.19 / 89.12 ms |
| Cosine with mock vectors | 0.6522 | 0.6957 | 0.5913 | 161/161 | 0 | 25.69 / 93.82 ms |
| Hybrid with mock vectors | 0.8261 | 0.8478 | 0.7243 | 161/161 | 0 | 61.15 / 147.10 ms |

| Ranked-only subset (14 queries) | Recall@5 | Recall@10 | MRR@10 |
| --- | ---: | ---: | ---: |
| Lexical | 0.7500 | 0.8571 | 0.5008 |
| Cosine with mock vectors | 0.4286 | 0.5000 | 0.3286 |
| Hybrid with mock vectors | 0.7143 | 0.7500 | 0.5470 |

All modes preserved the expected ambiguities. The historical-gap, unknown-end-date, unsupported jurisdiction, and explicitly absent Act queries returned no passages with coverage warnings. The unscoped retail-lease question returned unrelated passages in every mode. Lexical search missed the expected Evidence Act definition of *document* and the Justices Act definition of *audio link facilities* in its top 10. This benchmark measures retrieval and citation traceability. The mock results exercise the vector and fusion pipelines. Live semantic quality remains unmeasured.

The OpenAI dry run reported 5,362 pending embeddings and 533,973 estimated input tokens. The SDK adapter was tested with a stubbed response. No authorised API key was available, so actual OpenAI usage and charges were zero.

## Phase 5 regression results

The same four imported versions were used to rebuild 5,742 chunks with strategy `quills-structure-v3` and index 5,362 mock embeddings. The 28-query benchmark now classifies exact references, lexical execution and fallback, and provider-specific vector execution. Four fallbacks per vector run occurred on historical or legislation coverage gaps. Fallback-only results are excluded from the requested vector scores. The ranked-only table also excludes exact lookups.

| Requested mode | Exact | Ranked in requested mode | Lexical fallback | Scored cases | Recall@5 | Recall@10 | MRR@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 9 | 19 | 0 | 23 | 0.8478 | 0.9130 | 0.6961 |
| Semantic with mock vectors | 9 | 15 | 4 | 23 | 0.6522 | 0.6957 | 0.5913 |
| Hybrid with mock vectors | 9 | 15 | 4 | 23 | 0.8261 | 0.8478 | 0.7232 |

| Ranked-only subset (14 scored queries) | Recall@5 | Recall@10 | MRR@10 |
| --- | ---: | ---: | ---: |
| Lexical | 0.7500 | 0.8571 | 0.5008 |
| Semantic with mock vectors | 0.4286 | 0.5000 | 0.3286 |
| Hybrid with mock vectors | 0.7143 | 0.7500 | 0.5452 |

Each mode matched all 161 checked citations and returned zero wrong-version hits. The report checks the source identity of citations. It leaves substantive applicability to human review. The two historical gaps and two legislation gaps returned zero hits with typed notices. The unscoped retail-lease query returned ten ranked candidates per mode, flagged `relevance_unconfirmed`. Without a validated relevance classifier, agents treat such passages as candidates and abstain on unsupported legal questions.

The no-vector run recorded nine exact lookups and 19 lexical fallbacks for each requested vector mode. The ranked-only vector scores were null.

Live OpenAI embedding and generative verification remain pending explicit authorisation. The Phase 5 dry run still estimated 533,973 input tokens across 5,362 pending OpenAI embeddings. The Phase 5 checks used no paid API requests, consumed zero live tokens, and incurred zero provider charges.

## Phase 6 status

Phase 6 made agent retrieval configurable (lexical, semantic or hybrid, with explicit lexical fallback) and added separate consent for remote embeddings. The benchmark was not re-run in Phase 6. The development environment had no PostgreSQL server and no authorised OpenAI credentials, so no embedding indexing, live semantic evaluation or paid request took place. The Phase 5 results above remain the latest measured figures.

## Phase 9 and 10 regression and metrics v2 (28 December 2026)

The benchmark was run again on a temporary copy of the local research database (PostgreSQL 16.15, pgvector 0.8.6). The official Evidence Act reprint selected for 15 August 2026 (version `574fc985-0525-424e-bede-53a5ce32c53d`, effective 2026-07-01) was ingested into the copy only. The main research database, which holds only the three current versions, was not changed. Strategy `quills-structure-v3` built 5,742 chunks and the mock provider indexed them at 256 dimensions. No live API calls were made. Full results are in `data/benchmarks/retrieval-results/`.

Version 1 results reproduce the Phase 5 figures exactly. Each mode matched all 161 checked citations with zero wrong-version hits.

| Requested mode | Recall@5 | Recall@10 | MRR@10 | nDCG@10 (95% bootstrap) | Success@1 | Precision@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 0.8478 | 0.9130 | 0.6961 | 0.7493 (0.6100–0.8807) | 0.6087 | 0.1913 |
| Semantic with mock vectors | 0.6522 | 0.6957 | 0.5913 | 0.6166 (0.4380–0.7917) | 0.5217 | 0.1478 |
| Hybrid with mock vectors | 0.8261 | 0.8478 | 0.7232 | 0.7533 (0.5934–0.9032) | 0.6522 | 0.1826 |

- **Coverage behaviour (v2).** All five queries without expected provisions were declined or carried a coverage notice in every mode.
- **Ambiguity.** The two ambiguous queries were flagged in every mode, with no false flags.
- **Paired nDCG@10 differences (23 queries).** Hybrid minus semantic +0.137 (permutation p = 0.024). Lexical minus semantic +0.133 (p = 0.144). Hybrid minus lexical +0.004 (p = 0.988).

These query-level tests are exploratory and concern mock vectors only. They say nothing about commercial embedding quality.

With no embedding provider (`--provider none`), semantic and hybrid requests fell back to lexical search for every ranked query. Only the 9 exact-reference queries were scored in those modes, as the method requires.

