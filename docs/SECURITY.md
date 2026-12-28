# Security

JUDGE is a single-user, local research prototype. It has **no user authentication or authorisation model**. Do not deploy it on a network you do not control, and do not describe it as secure for multi-user review.

## Threat model in scope

| Asset | Protection |
| --- | --- |
| Provider credentials | Only in `.env` or environment variables. Never in tracked files, `VITE_` variables, run configuration snapshots, exports, events, logs or validation errors (`hide_input_in_errors`). The doctor reports `set` or `unset` only. |
| Case material | Stored in local PostgreSQL. Real cases are limited to single-agent assistance with the mock provider. Remote generation and remote embedding need separate server switches, separate consent, a research classification, and the execution token. |
| Research records | Revisions, evidence, executions, submissions, events, reports, run authorities, experiments, observations and score sets are immutable, with database triggers as the final guard. Exclusions are recorded with a reason, never by deletion. |
| The API | Bound to 127.0.0.1 by default. Case, run and evaluation endpoints (reads and writes) admit only clients in `execution_allowed_networks` (loopback by default) or callers with the execution token, which is compared in constant time (`hmac.compare_digest`). Proxy headers can narrow access but never widen it. A Host allowlist blocks DNS rebinding, and state changes from a foreign `Origin` are refused. CORS uses an explicit origin list with `allow_credentials=False`. |
| The browser | The execution token lives in memory and in its request header only, never in URLs or storage. Agent output is rendered as text, never HTML. Only backend-supplied source URLs are linked. |
| Paid calls | No automatic retries. Paid experiment execution needs the token plus the exact specification SHA-256. Budgets are reserved before parallel launches. |

## Out of scope (not implemented)

User accounts, roles and review permissions; TLS termination; rate limiting; multi-instance deployment; uploads; audit logging of who did what. These are roadmap work.

## Phase 10 review

Static review only. No repository data was sent to an external scanning service.

- **Secrets in tracked files:** none found (searched for `.env`, key files and common API-key patterns).
- **HTML injection:** no `dangerouslySetInnerHTML` or `innerHTML` in application code.
- **CORS and token handling:** as described above.
- **Evaluation API:** every route sits behind `require_access`. Demo Mode answers every evaluation write with 403.
- **Fixed:** settings validation errors echoed secret values ([audit A-03](SYSTEM_AUDIT.md#a-03-p2-security-settings-validation-errors-echoed-secret-values)).
- **Containers:** ports bound to 127.0.0.1, database password required, `.env*` excluded from build contexts. Images run as root (A-16).
- **Dependency vulnerabilities:** `npm audit` and `pip-audit` **were not run**, because they send the dependency list to external services and that needs the owner's authorisation. Run them before any shared deployment.

## Reporting

This is a private research repository. Report a suspected vulnerability to the repository owner directly, not in a public issue.
