# Terracotta
AI follow-up agent for outreach teams. Reads outreach email, tracks the status of every thread, sets the next action and drafts follow-ups for human approval, with a team view of pipeline and conflicts. Built at the Algosoup FDE Hackathon for Claret Capital Partners.

## Quickstart

With Python 3.11+, uv and Node.js 22.12+ (LTS), run `make install` once, then `make dev`.
Open [the local demo](http://127.0.0.1:3000) or
[the OpenAPI schema](http://127.0.0.1:8000/openapi.json). The app reads the bundled synthetic
dataset with no credentials. The workspace includes an owner queue, a searchable team
pipeline, outreach overlaps, evidence-led draft approval, and editable timing rules.
Approving a draft simulates an outbound message: the thread becomes Awaiting reply
and its follow-up is due after the configured working-day interval (7 by default).
Confirmed meetings and declined threads retain their status and existing action.
No real email is sent and no CRM is modified.

### Standalone interactive sample

Use **TV mode** in the top bar for larger, higher-contrast presentation text.
It persists across navigation; append `?present=1` to enable it from a link.

For a frontend-only walkthrough without the API, run:

```sh
NEXT_PUBLIC_TERRACOTTA_DEMO=1 npm --prefix web run dev
```

Open http://localhost:3000. The sample banner identifies six illustrative scenarios,
not classifier output. Draft edits, approval decisions, and timing rules persist in
this browser only; **Reset demo** clears them. Unset the flag and restart to use the
live API. For a production build the flag must be set at build time.

Run `make test` for the contract tests and workstream specs. See
[Architecture](ARCHITECTURE.md) for API contracts and parallel ownership.

## Status evaluation

From the repo root, with Python 3.11+ and uv, run `make eval`. No Node setup,
credentials, or prebuilt predictions are needed. The command runs the real
agent with default rules as of **13 December 2026**, checks all **250/250**
synthetic threads were exported, and prints both scores, confusion matrices
and any misclassified IDs. CI runs the same command.

| Set | Agent accuracy | Agent macro-F1 | Naive accuracy | Naive macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| Public dev (used during development and in tests) | 40/40 (100.0%) | 1.000 | 19/40 (47.5%) | 0.182 |
| Blind held-out sample (60 of the other 210) | 60/60 (100.0%) | 1.000 | 37/60 (61.7%) | 0.209 |

The naive baseline uses only the latest message's direction: outbound →
`awaiting_reply`, inbound → `live`. It needs no training or content
and cannot detect the five more specific statuses. Macro-F1 gives each
of the seven represented statuses equal weight. Dev due dates match 40/40
with 40/40 date coverage; the held-out labels annotate status only.

**Agent confusion matrix.** Rows are labels; columns are predictions. Each
cell is **dev / held-out**.

| Label ↓ / prediction → | Awaiting reply | Live | Meeting booked | Not now | Referred | Declined | Bounced / OOO |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Awaiting reply | 12 / 26 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Live | 0 / 0 | 7 / 11 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Meeting booked | 0 / 0 | 0 / 0 | 5 / 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Not now | 0 / 0 | 0 / 0 | 0 / 0 | 6 / 7 | 0 / 0 | 0 / 0 | 0 / 0 |
| Referred | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 3 / 5 | 0 / 0 | 0 / 0 |
| Declined | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 3 / 3 | 0 / 0 |
| Bounced / OOO | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 4 / 5 |

**Miss analysis.** There were no agent/label disagreements on either set, so
there are no status misses to adjudicate. The baseline missed every instance
of the five statuses it cannot predict: 21 dev and 23 held-out. For example,
it calls an outbound Pinear Motion calendar invite `awaiting_reply` even
though both sides agreed a time. Seven [flagged held-out threads](claret-outreach/HOLDOUT.md)
remain in the score: six have an unanswered outbound message after active
dialogue, and one has an unanswered follow-up after an OOO return date.
The agent and annotator both called these `awaiting_reply`; the agreement
doesn't resolve how the business should treat those cases.

The held-out labels are a [frozen, blind second opinion](claret-outreach/HOLDOUT.md)
from an AI coding agent, not human or client ground truth. Both splits share the
same synthetic mailbox and recurring email templates. Even the three held-out
bookings are for times before the evaluation date; the score only checks that
a booking was recorded, not that it is still upcoming. These results do not
measure live-inbox performance, action safety, or draft quality.

## License

MIT — see [LICENSE](LICENSE).
