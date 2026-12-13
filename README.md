# Terracotta
AI follow-up agent for outreach teams. Reads outreach email, tracks the status of every thread, sets the next action and drafts follow-ups for human approval, with a team view of pipeline and conflicts. Built at the Algosoup FDE Hackathon for Claret Capital Partners.

## Quickstart

With Python 3.11+, uv and Node.js 22.12+ (LTS), run `make install` once, then `make dev`.
Open [the local demo](http://127.0.0.1:3000) or
[the OpenAPI schema](http://127.0.0.1:8000/openapi.json). The app reads the bundled synthetic
dataset with no credentials. The demo shell shows live dataset counts; the
review and pipeline features are currently TDD stubs.

Run `make test` for the contract tests and workstream specs. See
[Architecture](ARCHITECTURE.md) for API contracts and parallel ownership.
