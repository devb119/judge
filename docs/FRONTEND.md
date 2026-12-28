# Frontend: the courtroom research workspace

The React application in `frontend/` is the research workspace for JUDGE. Researchers create fictional cases, edit dossiers through immutable revisions, configure and start workflow runs, watch the six agents work in real time, inspect submissions, evidence and legislation, and read, export and compare the stored reports. It is a research prototype for human review. It never records a decision, scores a party or estimates an outcome.

![Courtroom view of a completed Judge-centric run in Demo Mode](screenshots/courtroom.png)

## Data modes

The application has two data modes. The header badge and the **Settings and status** page always show the active mode.

| | Connected Mode | Demo Mode |
| --- | --- | --- |
| Data source | The Phase 7 API at `/api/v1`, backed by PostgreSQL | A deterministic in-browser adapter over fixtures recorded from the real backend |
| Workflow outputs | Produced by the backend worker with the configured provider | Recorded outputs of the offline mock provider, replayed with simulated timing |
| Writes | Persisted in PostgreSQL | Kept in browser memory and discarded on reload or reset |
| When the API is unavailable | Explicit unavailable and error states | Not applicable: nothing is sent to the backend |

Connected Mode is the default. Choose Demo Mode in **Settings and status**, or start the development server with `npm run dev:demo`. The application never switches from Connected Mode to Demo Mode by itself. Demo Mode shows a banner on every page saying that the outputs are recorded from the offline mock provider and are not a live model.

Demo fixtures come from the real backend. `backend/scripts/capture_demo_fixtures.py` runs fictional dossiers through `PostgresStore` and the mock provider, then writes `frontend/src/mocks/fixtures/*.json`. The demo adapter (`src/mocks/demoBackend.ts`) serves the same routes, status codes, error bodies and SSE framing as the API. It applies the same revision rules as the server: optimistic concurrency, `created: false` for identical content and carried evidence metadata. New demo runs replay a recorded run that matches the requested profile and mode, or one chosen under **Recorded run to replay**. They never invent agent output or legal citations.

## Running the application

Run these commands from the repository root. Use `npm.cmd` in PowerShell if the `npm` shim is restricted.

| Task | Command |
| --- | --- |
| Install dependencies | `npm --prefix frontend ci` |
| Connected development server (needs the backend on `127.0.0.1:8000`) | `npm --prefix frontend run dev` |
| Demo development server (no backend) | `npm --prefix frontend run dev:demo` |
| Production build | `npm --prefix frontend run build` |
| Demo build and preview | `npm --prefix frontend run build:demo` then `npm --prefix frontend run preview:demo` |
| Unit and component tests (Vitest) | `npm --prefix frontend run test` |
| Type check, lint and formatting | `npm --prefix frontend run typecheck`, `npm --prefix frontend run lint`, `npm --prefix frontend run format:check` |
| Browser journeys in Demo Mode (Playwright) | `npm --prefix frontend run test:e2e` |
| Browser run against the real backend | `npm --prefix frontend run test:e2e:connected` |
| Regenerate API types from the OpenAPI schema | `python -m judge_api.openapi --output frontend/src/api/generated/openapi.json` then `npm --prefix frontend run api:types`. Add `--check` to fail when the committed schema is out of date |
| Refresh the demo fixtures (needs PostgreSQL and the ingested corpus) | `python backend/scripts/capture_demo_fixtures.py` |

The development server binds to `127.0.0.1:5173` and proxies `/api` to `JUDGE_DEV_API_TARGET`. To use another interface, set `JUDGE_DEV_HOST`. Exposing the server beyond your machine also exposes the local-only API through the proxy, so do not do that without real authentication in front of it.

Playwright uses the installed Google Chrome by default. Set `JUDGE_E2E_CHANNEL=msedge` to use Edge, or run `npx playwright install chromium` and set `JUDGE_E2E_CHANNEL=chromium`. The demo project builds the demo bundle and serves it on port 4174. The connected project starts `npm run dev` and expects the backend to be running already:

```sh
python -m uvicorn judge_api.main:create_app --factory --host 127.0.0.1 --port 8000
npm --prefix frontend run test:e2e:connected
```

The connected test creates a fictional case and a mock-provider run in the configured database. Use a development database.

## Routes

| Route | Page |
| --- | --- |
| `/` | Dashboard: counts from `/overview`, recent runs and system status |
| `/cases` | Case list with search, status and classification filters |
| `/cases/new` | New case from a form, a fictional sample or an imported dossier JSON file |
| `/cases/:caseId` | Case workspace: overview, evidence, dossier editor, revision history and runs |
| `/cases/:caseId/revisions/:revisionId` | A historical revision, read-only |
| `/cases/:caseId/runs/new` | Run configuration |
| `/runs` | Run history with filters, cancel, rerun and comparison selection |
| `/runs/compare?runs=a,b` | Side-by-side comparison of up to four runs |
| `/runs/:runId` | Live courtroom: stages, agents, submissions, deliberation, verification, authorities, executions and events |
| `/runs/:runId/report` | The stored report, with exports |
| `/legislation` | Legal library: browse, search and look up provisions |
| `/evaluation` | Evaluation overview (Phase 9) |
| `/evaluation/datasets`, `/evaluation/datasets/:datasetId` | Benchmark datasets and case inputs (no labels) |
| `/evaluation/experiments`, `/evaluation/experiments/new` | Experiments; mock-only planning with a dry run |
| `/evaluation/experiments/:experimentId` | Experiment status, usage, observations, start, cancel, score, export, exclusions |
| `/evaluation/experiments/:experimentId/results` | Evidence level, accounting, range charts, paired comparisons, manipulation checks |
| `/evaluation/annotations` | Human annotation workflow and agreement |
| `/settings` | Data mode, system status, execution token, server policy and providers |

## Structure

| Path | Purpose |
| --- | --- |
| `src/api/` | Typed client (`client.ts`, `endpoints.ts`), error normalisation (`errors.ts`), the fetch-based SSE parser and stream (`sse.ts`, `streaming.ts`) and generated OpenAPI types (`generated/`) |
| `src/app/` | Mode provider, router, shell, breadcrumbs and route errors |
| `src/components/` | Accessible UI primitives, status badges and legal reference components |
| `src/features/` | Pages and feature components: `cases`, `runs`, `courtroom`, `legislation`, `dashboard`, `settings` |
| `src/mocks/` | Demo Mode adapter and recorded fixtures |
| `e2e/` | Playwright specs: `demo.*.spec.ts` and `connected.*.spec.ts` |

The stack is React 19, React Router, TanStack Query for server state, React Hook Form with Zod for forms, Tailwind CSS 4 and Lucide icons. `@hookform/resolvers` connects the Zod schemas to React Hook Form, so the form limits that mirror the backend's dossier limits are declared once.

## Live runs and the event stream

The browser reads `GET /runs/{id}/stream` with `fetch`, not `EventSource`, so it can send headers and cancel cleanly:

- It sends `Last-Event-ID` on reconnection and honours the server's `retry` value. Backoff between attempts is bounded.
- It handles unnamed messages (the sequence number is the event ID), the named `end` and `error` events, and heartbeat comments.
- Delivery is at least once. The client discards events it has already seen by sequence number.
- It detects gaps in the sequence and fills them from `GET /runs/{id}/events`, so a reconnect never loses an event.
- An `AbortController` closes the stream when the page unmounts. One shared subscription per run serves every component on the page.
- When a run is already finished, the page rebuilds it from persisted events and labels it **Complete history**.

If the stream cannot reconnect, the page says so and offers a **Reconnect** button. While it is disconnected, the page polls the run record. It never treats a run as cancelled until the backend reports the resulting state.

The courtroom shows stage progress as named stages without percentages, because a run's length depends on the dossier and on clarification. The six agent cards keep the Judge central and give Prosecution and Defence the same layout. Selecting a cited evidence item opens it from the exact revision the run used. Selecting an authority opens the backend-supplied citation and official source URL.

## Safeguards in the interface

- **No outcome scoring.** There is no winner, confidence score or probability. Deliberation shows each party's rebuttals, agreements and disagreements in symmetric columns.
- **Verification wording.** Structural verification is labelled **Structure checked (not legal correctness)**, never with a generic "Verified" badge. A resolved citation is labelled **Reference resolved**, which concerns identity only.
- **Simulated findings.** These appear only for authorised research runs on fictional or benchmark material. While gating conditions remain, the finding is shown as withheld with the reasons. Assistance reports state that no simulated finding is produced.
- **Real cases.** Configuration limits real cases to single-agent assistance with the mock provider and explains why. The server enforces the same rule.
- **Remote processing.** Remote generation and remote embedding need separate consent checkboxes, and the server's own permissions still apply. The interface cannot override a server policy.
- **Safe rendering.** Agent output renders as text through a structured renderer. The application never injects provider HTML, and external links open only `http` or `https` URLs supplied by the backend, in a new tab with `noopener`.
- **Reports.** Exports download the stored records unchanged. The report is never regenerated in the browser or by a model.
- **Comparison.** Comparing runs places their recorded attributes side by side. A longer or more expensive run is not presented as more accurate.

## Access boundary and the execution token

The case and run endpoints are local-only by default. The browser reaches them through the Vite proxy, which forwards from `127.0.0.1`. The backend checks every client in the forwarded chain, the `Host` header (`JUDGE_EXECUTION_ALLOWED_HOSTS`) and, for state-changing requests, the `Origin` header against `JUDGE_CORS_ORIGINS`. CORS lists explicit origins only and does not allow credentials.

If the server requires `JUDGE_EXECUTION_TOKEN`, for example for remote-provider runs, enter it in **Settings and status**. The application keeps it in memory, sends it only in the `X-Judge-Execution-Token` header, and forgets it when the page reloads. It is never placed in a URL, `localStorage`, `sessionStorage` or the bundle. Never put a token or provider key in a `VITE_` variable: Vite embeds those in the browser bundle.

This boundary suits a single researcher's machine. A shared or networked deployment needs real user authentication and review permissions, which are roadmap work.

## Tests

- **Vitest** (`npm run test`) covers the SSE parser, reconnection and gap recovery, error normalisation, the API client, form schemas, workflow state derivation and the demo adapter. Component tests render whole pages against the demo adapter. They cover the real-case restriction, idempotency key reuse on retry, the stale-revision dialog, identical-content saves, the unsaved-changes guard, symmetric agent cards, the absence of winner and probability language, withheld simulated findings and evidence opened from the run's revision.
- **Playwright in Demo Mode** (`npm run test:e2e`) visits every route without console errors, then runs journeys 1–13: create a case, add evidence, review revisions, configure a mock run, start it, observe live events, inspect submissions, inspect authorities, review the report, export it, edit the dossier through a revision, rerun and compare. These tests exercise the interface with recorded data. They are not database integration tests.
- **Evaluation and replay provenance** (Phase 9). Vitest covers the evaluation pages over the recorded fixture: the evidence level and no ranking language, full observation accounting, read-only Demo Mode, no planning in Demo Mode, human and synthetic agreement separation, and dataset inputs. It also covers the comparability verdict in Connected Mode against a scripted backend. Demo replays are tested to keep recorded IDs and hashes, to flag a modified dossier or configuration, to label exported Markdown and event logs, and to be marked in run lists and comparisons.
- **Playwright in Connected Mode** (`npm run test:e2e:connected`) creates a fictional case and completes a mock-provider run through the real API, PostgreSQL and the background worker. It then reads and exports the report, failing on any browser console error. The Phase 10 connected audit (`connected.audit.spec.ts`) adds 25 steps: every route, single-agent and Judge-centric runs, every run tab, report export, run comparison with the comparability check, every evaluation page, a dry-run experiment plan (never created), and the not-found page. It fails on page errors, console errors, HTTP 5xx, the route error boundary, and forbidden badges (winner, best, verified, guilty) or numerical likelihoods. The Demo Mode route audit (`demo.audit.spec.ts`) applies the same checks to every route over recorded fixtures, and also checks the Demo Mode label and the absence of evaluation write controls. Set `JUDGE_E2E_SCREENSHOTS=1` to save mode-labelled screenshots ([index](screenshots/README.md)).

## Screenshots

These were captured by Playwright from the Demo Mode build with fictional recorded data.

| | |
| --- | --- |
| ![Dashboard](screenshots/dashboard.png) | ![Evidence workspace](screenshots/case-evidence.png) |
| ![Run configuration](screenshots/run-configuration.png) | ![Submissions inspector](screenshots/submissions.png) |
| ![Verification](screenshots/verification.png) | ![Report](screenshots/report.png) |
| ![Legal library](screenshots/legal-library.png) | |

## Limitations

- There is no user authentication. The workspace is for one researcher on a local machine.
- Uploading evidence files is not supported. Evidence is entered as structured text.
- Demo Mode replays a small set of recorded runs. A new demo run reuses the recorded output that matches its profile and mode. The replay keeps the source run's identifiers and hashes, flags any dossier or configuration difference from the recording, resolves evidence against the recorded revision, and is labelled in lists, comparisons and exports. Replays are excluded from scientific evaluation.
- Demo Mode evaluation pages show a read-only recording of the offline pilot. The comparability check needs Connected Mode.
- The legal library covers the three ingested Queensland Acts only. There is no case law or precedent.
- The interface reports provider token usage as the backend records it. It does not price remote runs.
