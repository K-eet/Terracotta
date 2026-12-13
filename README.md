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
