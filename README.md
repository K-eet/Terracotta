# Terracotta
Terracotta reads outreach email, tracks thread status, sets next actions, and
drafts follow-ups for human review. It was a hackathon submission for the
[Claret Capital Partners challenge](claret-outreach/02_Claret_Capital_Outreach_Agent.md).
Keet's PRD PDF is titled *Corgi FDE Hackathon* and calls the event the
Algosoup FDE Hackathon in the text. See [how the submission was built](docs/ai-use.md#how-the-original-submission-was-built).

## Quickstart

With Python 3.11+, uv and Node.js 22.12+ (LTS), run `make install` once, then `make dev`.
Open [the local demo](http://127.0.0.1:3000) or
[the OpenAPI schema](http://127.0.0.1:8000/openapi.json). By default the app reads the
bundled synthetic dataset with no credentials. The workspace includes an owner queue,
a searchable team pipeline, outreach overlaps, evidence-led draft approval, and
editable timing rules.
Approving a draft simulates an outbound message: the thread becomes Awaiting reply
and its follow-up is due after the configured working-day interval (7 by default).
Confirmed meetings and declined threads retain their status and existing action.
No real email is sent and no CRM is modified.

In synthetic mode the API and evaluator use the demo date and bank holidays from
`claret-outreach/team.json`. Set `TERRACOTTA_AS_OF=YYYY-MM-DD` to override the
API date, and use `PUT /api/rules` to save a different bank-holiday calendar.
After rewinding, a draft created later cannot be approved; use **Regenerate draft**
while it is still pending to replace it for the current demo date.
For predictions at a different date or with a different calendar, run
`uv run python -m scripts.export_predictions --as-of YYYY-MM-DD --bank-holidays YYYY-MM-DD`.
The calendar argument accepts zero or more dates; omit it to use the dataset calendar.

### SiteSignal handoff

[SiteSignal](https://github.com/K-eet/SiteSignal) ranks prospects and exports
the shortlist with one unsent first-outreach draft per account in its
[version 1 handoff format](https://github.com/K-eet/SiteSignal/blob/main/terracotta-handoff.md).
From the Terracotta repo root, import the supplied file:

```sh
uv run --locked python -m scripts.import_sitesignal path/to/sitesignal-export.json
```

For a synthetic example, pass [`tests/sitesignal-handoff-v1.json`](tests/sitesignal-handoff-v1.json)
as the file. The command validates the entire file and records new entries in
the `accounts` and `outreach_drafts` tables of the local SQLite ledger
(`.data/sitesignal.sqlite3`, or the file specified with `--db`). Open the ledger
in a SQLite viewer to inspect the tracked accounts, source ranks and draft text.
Reimporting reports zero new records for IDs already present and does not
overwrite their data. Ranks are from the file that first added each account.
Replacing or swapping the ledger file while an import is running is unsupported.

The importer refuses SQLite databases in WAL mode, including existing SiteSignal
ledgers. To switch a **known SiteSignal ledger** back to rollback journal mode,
close any SQLite viewers and other connections, then run:

```sh
sqlite3 PATH 'PRAGMA journal_mode=DELETE;'
```

Replace `PATH` with the ledger path. If SQLite reports `delete`, retry the import.
Do not run this command on an unknown database; choose a separate ledger instead.

This is a hypothetical sales workflow, not evidence of real customers or sent
email. The import has no delivery or approval path and does not add mailbox
threads or change the public synthetic demo.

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
[Architecture](ARCHITECTURE.md) for API contracts and parallel ownership, and
[Mailbox Connectors](docs/MAILBOX_CONNECTORS.md) for optional read-only
Outlook (Microsoft Graph) and Gmail setup. Automated tests use mocked
provider responses; the repo records no live mailbox validation or public deployment.

## Status evaluation

From the repo root, with Python 3.11+ and uv, run `make eval`. No Node setup,
credentials, or prebuilt predictions are needed. The command runs the real
agent with default rules as of **13 December 2026**, checks all **250/250**
synthetic threads were exported, and prints both scores, confusion matrices
and any misclassified IDs. CI runs the same command and tests that the
published scores still match.

| Set | Agent agreement with labels | Agent macro-F1 | Last-message direction baseline accuracy | Last-message direction baseline macro-F1 |
| --- | ---: | ---: | ---: | ---: |
| Public dev (used during development and in tests) | 40/40 (100.0%) | 1.000 | 19/40 (47.5%) | 0.182 |
| Held-out sample (60 of the other 210; AI-annotated and frozen before evaluation) | 60/60 | 1.000 | 37/60 (61.7%) | 0.209 |

The last-message direction baseline uses only the latest message's direction: outbound →
`awaiting_reply`, inbound → `live`. It needs no training or content
and cannot detect the five more specific statuses. Macro-F1 gives each
of the seven represented statuses equal weight. Dev due dates match 40/40
with 40/40 date coverage; the held-out labels annotate status only.
The held-out set is easier for this baseline (61.7% vs. 47.5% on dev).
All 15 single-message held-out threads are labelled `awaiting_reply`.

The agent agreed with the AI annotator on **60/60** held-out threads. The
nominal two-sided exact 95% Clopper–Pearson binomial interval for that
agreement is **94.04%–100%**. With no disagreements, reproduce the lower
bound with `python3 -c 'print(f"{0.025 ** (1/60):.2%}")'`. This interval
assumes independent trials with a common match rate; it does not account for
stratification, recurring templates, or shared annotator and classifier errors.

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

The held-out labels are a [frozen second opinion](claret-outreach/HOLDOUT.md),
not human or client ground truth. The annotator attests to not inspecting the
classifier or its outputs before freezing the labels; Git records the freeze,
not what was read. The same kind of AI coding agent helped build the rule-based
classifier, so its errors and the annotator's are likely correlated. Both
splits share the same synthetic mailbox and recurring email templates. The
three held-out bookings are for times before the evaluation date; the score
only checks that a booking was recorded, not that it is still upcoming. These
results do not measure live-inbox performance, action safety, or draft quality.

## Engagement notes

- [Client note for Claret Capital](docs/claret-client-note.md): scope, a proposed ten-person rollout, and $0 runtime model charges per thread. Runtime CPU cost is not measured.
- [Decisions log](docs/decisions.md): implementation choices, alternatives, and trade-offs.
- [How AI was used and how its output was verified](docs/ai-use.md): what the repo records and what the checks establish.
- [Interview questions](docs/interview-questions.md): 15 short answers with pointers into the code.

## License

MIT — see [LICENSE](LICENSE).
