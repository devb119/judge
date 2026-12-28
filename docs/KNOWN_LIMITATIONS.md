# Known limitations

This page brings together the limitations a user or researcher must know before relying on JUDGE. Each one links to its detailed discussion.

## Purpose and claims

- JUDGE is a research prototype for human review. It is **not** an autonomous judge or an approved judicial decision-support system. It makes no conviction, acquittal or sentencing recommendation for real cases.
- **No experiment has produced evidence about legal reasoning quality.** Every recorded experiment used the offline mock provider, whose outputs are deterministic fixtures. Mock scores validate the pipeline only ([reproducibility](REPRODUCIBILITY.md)).
- No claim that Judge-centric deliberation outperforms the baselines is supported. That would need live, controlled experiments with expert-reviewed labels ([protocol](EXPERIMENTAL_PROTOCOL.md)).
- **No human evaluation has taken place.** The annotation tooling is ready, but no real reviewers have participated ([human evaluation](HUMAN_EVALUATION.md)).
- Reference validation checks that a citation identifies a real provision. It does not check that the provision supports the claim.

## Data and corpus

- The corpus holds three Queensland Acts (current versions). There is no case law, no other legislation, and no sentencing material.
- The benchmark dataset (30 invented cases in 21 scenario families, 0 expert-reviewed) is small, written by the developer, carries draft labels, and is **not representative** of Queensland criminal cases ([benchmark dataset](BENCHMARK_DATASET.md)).
- Historical retrieval needs the historical version ingested. The main database has only current versions, and JUDGE refuses rather than substituting them ([audit A-15](SYSTEM_AUDIT.md)).

## Models and retrieval

- Commercial model outputs are not reproducible, even with identical configuration and seeds.
- Without an embedding provider, semantic and hybrid retrieval fall back to lexical, and the response says so. Mock embeddings are not evidence of commercial embedding quality.
- No live generation or embedding API was called in Phases 9–10.

## System

- Single process, single machine. No distributed execution and no multi-instance deployment.
- No user authentication or authorisation ([security](SECURITY.md)).
- Cancelling a run does not reverse charges already incurred.
- Token caps can be exceeded by one call, because reservations use pre-call estimates ([audit A-09](SYSTEM_AUDIT.md)).
- A halted experiment exits the CLI with code 0 ([audit A-10](SYSTEM_AUDIT.md)).
- Statistics: with fewer than 6 paired cases from at least 2 families, inferential statistics are not computed. Every current experiment is below the confirmatory requirements.

## Verification gaps

- PostgreSQL 17 is not verified locally. Every local database test ran on PostgreSQL 16.15 ([audit A-13](SYSTEM_AUDIT.md)).
- GitHub Actions CI has not run. Its steps were reproduced locally.
- Docker images were reviewed statically but not built or run.
- The developer scripts ran on Windows only. `scripts/dev.sh` ran under Git Bash, not on Linux or macOS.
- Dependency vulnerability audits were not run ([security](SECURITY.md)).
