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

For lexical evaluation without embeddings, use `evaluate --provider none`. For an authorised live OpenAI comparison, first index the OpenAI space, then run `evaluate --provider openai --confirm-paid`. [OpenAI embeddings guide](https://developers.openai.com/api/docs/guides/embeddings)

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

The OpenAI dry run reported 5,362 pending embeddings and 533,973 estimated input tokens. The SDK adapter was tested with a stubbed response. No authorised API key was available, so actual OpenAI usage and charges were zero. For Phase 5, keep retrieval results and warnings visible in agent context, verify the live embedding configuration, and repeat the benchmark before relying on semantic ranking.
