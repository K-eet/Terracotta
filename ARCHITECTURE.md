# Terracotta foundation

The bundled Graph, CRM, team and signal exports feed a deterministic Python agent.
The FastAPI review layer serves the assessment, rules and draft state. Next.js
renders the owner queue, team pipeline, overlaps and evidence/draft review.
Approval records a decision; there is no email send or CRM write-back endpoint.

## Run locally

Requires Python 3.11+, uv and Node.js 22+. Run `make install` once to install the
locked dependencies; then `make test`, `make lint` and `make dev` need no
credentials. Open http://127.0.0.1:3000 (UI stubs) and
http://127.0.0.1:8000/openapi.json (API contracts). Product routes intentionally return
501. `make eval` invokes the agent, exports both formats and calls the supplied
scorer; it stops at the explicit agent stub until agent and export are implemented.

## Parallel workstreams

| Workstream | Owns | Interface | Tests |
| --- | --- | --- | --- |
| Agent | `terracotta/agent/` | `assess(dataset, as_of=..., rules=...)` produces one `ThreadAssessment` per Graph conversation; `add_working_days(date, days, rules=...)` handles holiday dates | `tests/test_agent_tdd.py` |
| API and local storage | `api/`, `supabase/` | FastAPI `/api` routes below; `Repository` persists rules and owner-scoped drafts. SQLite is the default; Supabase is a stub. Test overrides inject the assessment and draft sources to avoid gating this work on other implementations. | `tests/test_api_tdd.py`, `tests/test_repository.py` |
| Drafting | `terracotta/drafting/` | `draft(thread, owner, provider=...)` returns a pending `Draft`; `DraftProvider.complete(prompt=...)` is the boundary for Claude and defaults to a deterministic offline fake. Thread evidence is part of the input. | `tests/test_drafting_tdd.py` |
| Web | `web/src/app/`, `web/src/test/` | Routes `/`, `/team`, `/conflicts`, `/threads/[threadId]`; use the generated types and mock fetch until backend routes are implemented. | `web/src/test/dashboard.test.tsx`, `web/src/test/thread-review.test.tsx` |
| Evaluation | `scripts/export_predictions.py` | `export_predictions(assessments, json_path=..., csv_path=...)`; both formats include status, due date and action for all 250 IDs. Never use labels as agent inputs. | `tests/test_eval_tdd.py` |

Shared baseline: `terracotta/contracts.py`, `terracotta/dataset.py`,
`scripts/generate_types.py`, `web/src/contracts.generated.ts` and
`tests/test_contracts.py`. Coordinate changes to those files across
workstreams; run `make types` after touching public Pydantic models. CI
checks the generated file against Pydantic JSON Schema. Remove only the
strict xfail/`it.fails` markers for the behavior you implement.

## HTTP contracts

| Method and path | Contract |
| --- | --- |
| GET `/api/health` | Liveness (implemented) |
| GET `/api/demo` | Loaded synthetic dataset summary (implemented) |
| GET `/api/owners` | Team owner IDs, names and emails |
| GET `/api/queue/{owner_id}` | Owner actions due on or before the demo date, earliest due first |
| GET `/api/threads` | Team pipeline; optional `owner_id` and `status` filters |
| GET `/api/threads/{thread_id}` | Assessment with message/signal evidence; 404 if unknown |
| GET `/api/conflicts` | Company domains with more than one distinct mailbox owner |
| GET, PUT `/api/rules` | Load or replace the rule set |
| POST `/api/threads/{thread_id}/draft?owner_id=…` | Generate a pending draft |
| PATCH `/api/threads/{thread_id}/draft` | `DraftReview` payload to edit, approve or dismiss; 403 for another owner |

The local owner ID is for synthetic demo scoping, not authentication. Before
connecting a real mailbox or deploying with real data, bind owner IDs to
authenticated sessions, configure row-level security, and vet the provider's
handling of email content. This foundation does not configure a live Vercel or
Supabase deployment.
