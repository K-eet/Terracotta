# Terracotta foundation

The bundled Graph, CRM, team and signal exports feed a deterministic Python agent.
The FastAPI review layer serves the assessment, rules and draft state. Next.js
renders the owner queue, team pipeline, overlaps and evidence/draft review.
Approval records a simulated outbound touch for reassessment. It does not send
email or write back to the CRM.

Local drafts use deterministic templates, not mailbox voice matching. The
classifier and draft context remove quoted history with the same preprocessing;
the draft context keeps line breaks.

## Run locally

Use GNU Make, uv, Python (`>=3.11`) and Node.js with npm. For Node, use 22 LTS
(22.12 or newer within 22) or 24 LTS; the package's exact engine range is
`^22.12.0 || ^24.0.0 || >=26.0.0`. CI uses Python 3.11 and Node 22.
The local checks for this guide used GNU Make 4.3, uv 0.13.15, Python 3.14.11
and Node 24.22.3. These are example versions, not exact pins.

From the parent directory of the checkout (adjust the directory name if needed):

```sh
cd Terracotta
make install
TERRACOTTA_MAILBOX_SOURCE=synthetic make dev
```

The first install downloads the locked dependencies; no mailbox credentials
are needed. Run all Make targets from the repository root. Open the dashboard
at http://127.0.0.1:3000 and API contracts at http://127.0.0.1:8000/openapi.json.
Free up both local ports before launching. The launcher checks API readiness
before starting the web app. An unavailable or invalid export yields a 503
naming the file, not its contents. Use `TERRACOTTA_DB_PATH` to override the
repo-local SQLite path.

`make test` runs the Python and web suites. `make lint` runs formatting,
lint and type checks. `make eval` exports predictions to a temporary directory
and scores both label sets alongside a last-message-direction baseline.

## Parallel workstreams

| Workstream | Owns | Interface | Tests |
| --- | --- | --- | --- |
| Agent | `terracotta/agent/` | `assess(dataset, as_of=..., rules=...)` produces one `ThreadAssessment` per mailbox and Graph conversation; `add_working_days(date, days, rules=...)` handles holiday dates | `tests/test_agent_tdd.py` |
| API and local storage | `api/`, `supabase/` | FastAPI `/api` routes below; `Repository` persists rules and owner-scoped drafts. SQLite is the default; Supabase is a stub. | `tests/test_api_tdd.py`, `tests/test_repository.py` |
| Drafting | `terracotta/drafting/` | `draft(thread, context, owner, provider=...)` returns a pending `Draft`. API assembles `ThreadContext` (original subject, contact name and plain-text messages in chronological order with quoted history removed). Use the deterministic fake when the provider is omitted. | `tests/test_drafting_tdd.py` |
| Web | `web/src/app/`, `web/src/test/` | Owner queue, team pipeline, conflicts, draft review, and timing rules. Uses generated API types; web tests can mock fetch. | `web/src/test/dashboard.test.tsx`, `web/src/test/thread-review.test.tsx`, `web/src/test/rules.test.tsx` |
| Evaluation | `scripts/export_predictions.py` | `export_predictions(assessments, json_path=..., csv_path=...)`; both formats include status, due date and action for all 250 IDs. Never use labels as agent inputs. | `tests/test_eval_tdd.py` |
| Connectors | `terracotta/connectors/` | Read-only `MailboxConnector` protocol for synthetic (default), Microsoft Graph (`conversationId`), and Gmail (`threadId`); see `docs/MAILBOX_CONNECTORS.md`. | `tests/test_connectors_base.py`, `tests/test_graph_connector.py`, `tests/test_gmail_connector.py`, `tests/test_connector_integration.py` |

Shared baseline: `terracotta/contracts.py`, `terracotta/dataset.py`,
`scripts/generate_types.py`, `web/src/contracts.generated.ts` and
`tests/test_contracts.py`. Coordinate changes to those files across
workstreams; run `make types` after touching public Pydantic models. CI
checks the generated file against Pydantic JSON Schema.

## HTTP contracts

Thread identity is the pair `(mailbox owner, provider thread ID)` — Microsoft
Graph `conversationId` for Outlook/synthetic data, or Gmail `threadId` mapped
into `conversationId` by the Gmail connector. Terracotta assumes a single
tenant and provider per deployment; neither tenant nor provider is part of the
key. The public ID is the bare `conversationId` unless it starts with the
reserved `~` prefix or appears in more than one mailbox. If a second mailbox
later shares a previously bare ID, the thread's URL changes to use the
mailbox-qualified `~` form. Drafts and simulated sends still use the owner and
original provider thread ID in storage.

Meeting status preserves the historical booking for evaluation. The pipeline
counts live conversations and bookings dated on or after the assessment date
as active. Past, cancelled and undated bookings are not active. A structured
cancellation applies to the current booking in its thread; when both start
times are available, they must agree. This does not reconcile a calendar feed
or infer a cancellation from email prose.
The message model does not link acceptances to individual invites. An undated
replacement stays undated if an acceptance only supplies a previously cancelled
start time. Conversely, a late acceptance meant for the cancelled invite can
pick up or confirm an explicitly re-invited time.
An intervening out-of-office message can prevent an undated acceptance from inheriting a known invite time.
Written confirmations can replace a live agenda request, including requests with
a deadline or combined with a move. A conflicting recap can replace reply
evidence even when the later acceptance itself is ignored. Written moves do not
retire or replace structured invites. After a written move with a conflicting
weekday, if the only pending invite is for the old time, a dated acceptance of
the new time leaves a live prospect reply open. Unrelated wording (such as “we
moved offices”) can make a prospect's date-conflicting recap look like a
reschedule.
Time zones in free-text confirmations are not parsed; a same-clock match can pair different instants.

| Method and path | Contract |
| --- | --- |
| GET `/api/health` | Ready after required exports validate and a SQLite write succeeds and is rolled back; 503 if storage is unavailable |
| GET `/api/demo` | Loaded synthetic dataset summary (implemented) |
| GET `/api/owners` | Team owner IDs, names and emails |
| GET `/api/queue/{owner_id}` | Owner actions due on or before the demo date, earliest due first |
| GET `/api/threads` | Team pipeline; optional `owner_id` and `status` filters |
| GET `/api/threads/{thread_id}` | Assessment with message/signal evidence; 404 if unknown |
| GET `/api/conflicts` | Company domains with more than one distinct mailbox owner |
| GET, PUT `/api/rules` | Load the rule set or update only the supplied fields |
| GET `/api/threads/{thread_id}/draft?owner_id=…` | Saved draft or `null` for the thread owner; 403 for another owner and 404 for unknown thread |
| POST `/api/threads/{thread_id}/draft?owner_id=…` | Generate and save a pending draft; 403 for another owner |
| PATCH `/api/threads/{thread_id}/draft` | Edit, approve or dismiss a pending draft; 403 for another owner, 409 for editing or changing a final decision |

Approved and dismissed drafts accept identical decision retries only. To make a
different decision after dismissal through the API, generate a new pending draft
with POST; there is no reopen button in the UI. Approval never sends real mail.
A simulated reply normally starts a new follow-up clock, while existing meetings
and declines can retain their status. A referral approval starts a separate
introduction and leaves the original thread referred. An internal note records
the decision without adding a simulated send. The demo summary counts source
threads, whereas the pipeline can also include simulated introductions.

To change just the calendar in the local API-backed workspace:

```sh
curl -fsS -X PUT http://127.0.0.1:8000/api/rules \
  -H 'Content-Type: application/json' \
  -d '{"bank_holidays":["2026-12-21"]}'
```

Omitted rules retain their saved values. An empty holiday array clears the
calendar, and an empty object leaves all rules unchanged. Timing values must
be positive integers; unknown fields and invalid calendar dates return 422.

The local owner ID is for synthetic demo scoping, not authentication. Before
connecting a real mailbox or deploying with real data, bind owner IDs to
authenticated sessions, configure row-level security, and vet the provider's
handling of email content. This foundation does not configure a live Vercel or
Supabase deployment.

## Repository map

- [Web workspace](web/src/app): start at My actions, open a conversation to
  inspect the evidence, then review the draft. Approval is simulated locally.
- [API](api/main.py) and [local repository](api/repository.py): serve the queue
  and save rules, drafts and simulated sends in SQLite.
- [Agent](terracotta/agent) and [drafting](terracotta/drafting): assess threads
  and turn the suggested action into a pending draft.
- [Fixture and scoring guide](claret-outreach/README.md): the bundled mail,
  CRM and team data are synthetic. Ashbrook Growth Capital and the people in
  the exports are fictional, not client mailbox data.
- [Archived challenge brief](claret-outreach/02_Claret_Capital_Outreach_Agent.md):
  the historical Claret-named specification, not a current product or
  integration contract.
- [Supabase placeholder](supabase/README.md): unsupported; no deployment
  or credentials are needed for the local workflow.
