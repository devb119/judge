# Screenshots

Every screenshot here was captured by Playwright from the real application. None is a mock-up.

| Files | Mode | Captured |
| --- | --- | --- |
| `demo-*.png` | **Demo Mode**: recorded fixtures in the browser, no backend | Phase 10 Demo route audit (`e2e/demo.audit.spec.ts`), 28 December 2026 |
| `connected-*.png` | **Connected Mode**: local FastAPI backend, PostgreSQL 16.15, offline mock provider | Phase 10 connected audit (`e2e/connected.audit.spec.ts`), 28 December 2026 |
| `courtroom.png`, `dashboard.png`, `case-evidence.png`, `run-configuration.png`, `submissions.png`, `verification.png`, `report.png`, `legal-library.png` | **Demo Mode** | Phase 8 ([frontend guide](../FRONTEND.md)) |

To regenerate them, set `JUDGE_E2E_SCREENSHOTS=1` and run `npm --prefix frontend run test:e2e` (Demo), or `test:e2e:connected` with the backend running (Connected). Mock-provider content shows pipeline behaviour, not legal analysis.
