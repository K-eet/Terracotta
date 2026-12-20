# Claret Capital Partners: outreach follow-up

This note is written for the Claret Capital Partners challenge at the Corgi
FDE Hackathon. It describes the submission and a proposed rollout, not a
record of a client engagement.

## What the brief and data show

The [hackathon challenge brief](../claret-outreach/02_Claret_Capital_Outreach_Agent.md)
describes a ten-person Claret team doing outreach in Outlook and tracking
prospects in a CRM.
After the first email there is no shared list of unanswered threads, no reminder
when a follow-up is due, and no reliable way to see who else is contacting the
same company. The brief estimates roughly half a day per person per week. That
is the brief's estimate, not time observed or saved by this prototype.

The [exports](../claret-outreach/README.md) are synthetic and use the fictional
firm Ashbrook Growth Capital. They contain 627 messages in 250 threads across
ten mailboxes, 300 CRM rows with 599 contacts, and 95 signals. Two examples show
why neither the CRM row nor the latest sender is enough on its own:

- In [the CRM](../claret-outreach/crm_export.json), Birchar Assure appears as
  C011 and C288 with the same domain. The default assessment finds outreach
  from U05 and U04, respectively; [`get_conflicts`](../api/main.py)
  groups them together. That is a synthetic example, not a Claret incident.
- Braeon's CRM owner is U08 but the thread is in U02's mailbox. Funding event
  S093 in [the signals export](../claret-outreach/signals.json) gives U02 a
  reason to re-engage. The demo leaves the thread marked `not_now` and changes
  its recommended action to `re_engage`; it does not infer a new reply.

## Scope

The local standalone app reads synthetic exports by default. It matches threads
to contacts and companies where it can and shows one of seven statuses plus evidence, a next
action, a due date, and a reason. The owner queue includes overdue work, the
team pipeline can be filtered by owner and status, and overlaps are grouped
by company domain. Timing rules are editable, and the synthetic date and
working-day calendar come from [the team export](../claret-outreach/team.json).
The agent extracts selected dates and referral details, and can surface a
later funding or finance-hire signal on a deferred thread.
See [assessment](../terracotta/agent/__init__.py), [the API](../api/main.py),
and [the workspace](../web/src/app).

Drafts are editable templates with the owner's signature. The provider
interface carries prior messages and asks for tone matching, but the bundled
provider does not learn the sender's voice. Approval records a local
simulation, not a real send. The brief rules out an Outlook add-in and does
not require a live integration. The repo now includes optional read-only
[Outlook (Microsoft Graph) and Gmail connectors](MAILBOX_CONNECTORS.md).
Both have tests with mocked responses; neither has been run against a real
mailbox. The API's connector configuration loads one mailbox per process,
not a shared team inbox or a recurring sync. There is no CRM write-back or
public deployment. Warm-intro routing and a weekly digest are brief stretch
goals, not current features. There is no production sign-in or tenant
isolation; the demo owner selector is not an access control. See
[drafting](../terracotta/drafting/__init__.py) and [Architecture](../ARCHITECTURE.md).

## Proposed rollout (not a record of client activity)

The brief and the fixture both have ten people. The fixture lists two Partners,
three Directors, three Associates, and two Analysts; it does not establish
Claret's actual role mix.

1. **Synthetic walkthrough.** Ask Claret to name a pilot lead and two
   volunteers. Use the local app to review an overdue follow-up, a duplicate
   company, a referral without an address, and a draft. Agree who resolves
   overlaps and how to treat an unanswered outbound after active dialogue.
   Check working days and touch limits before changing any defaults.
2. **Two-person read-only shadow pilot, after connector and access review.**
   Before using Claret data, agree least-privilege access and retention, and
   verify the Outlook connector on an approved test mailbox: check consent,
   Inbox and Sent Items coverage, pagination, and token refresh. Run the two
   owners in separate controlled local instances while the API is single-mailbox
   and lacks production sign-in. Keep sending and CRM updates in Outlook and the
   CRM. Have each owner label a sample from their own mailbox and record
   corrections to identity, status, due date, and draft content. Review
   disagreements and agree thresholds with Claret before widening access;
   do not treat the synthetic score as the gate.
3. **Widen to the other eight only after the gate.** Keep the read-only
   workflow. Before offering a shared pipeline, add multi-mailbox loading,
   sign-in bound to mailbox identity, and explicit access rules.
   Have each owner review their queue, and assign the pilot lead to triage
   overlaps and collect corrections. Track wrong-person matches, missed or
   mistimed actions, and how often drafts need edits. Pause and fall back to
   Outlook and the CRM if access or matching is unsafe. Treat write-back and
   real sending as separate decisions, not features enabled by rollout.

The [repo evaluation](../README.md#status-evaluation) reproduced 40/40 dev
status matches and 60/60 held-out status matches. The held-out score is
agreement with an AI labeller of the same general kind as the AI coding agent
used to build the rules, not a human or client benchmark. The splits share
synthetic email patterns. The result does not establish action safety,
draft quality, or live performance.

## Cost per thread

**Current runtime model cost: $0 per assessed thread and $0 per draft.**
Classification is local Python and the default draft provider is a local
template; there are no billable model calls. This does not make operation free.
There is no measured hosting bill or production usage in the repo.

**Illustrative incremental compute: about $0.000000013 per thread** for
one assessment plus one draft per thread. This uses an assumed conversion
of **$0.05 per CPU-hour** (a scenario input dated 2026-12-14, not a vendor
quote or an observed price). For assessment alone the same math gives about
**$0.0000000052 per thread**.

On 2026-12-14 at `92ce680`, CPython 3.14.11 on a Linux x86-64 Xeon runner
used a median 0.094362 CPU-seconds per 250-thread assessment and 0.131775
CPU-seconds per 250 contexts and template drafts (31 passes, one Python
process). Using the sum of those medians:
`(0.094362 + 0.131775) / 250 / 3600 × $0.05 ≈ $0.0000000126` per thread.
This is a batch CPU calculation, not per-request latency or a billable
cloud duration. It excludes startup and export loading, HTTP, SQLite,
hosting idle time, storage, connectors, paid providers, and human review.
One draft per thread is an illustrative workload, not an adoption forecast.

Reproduce the measurement from the repo root (no API keys):

```sh
uv run --locked python - <<'PY'
from statistics import median
from time import process_time
from api.main import _build_context, get_dataset
from terracotta.agent import assess
from terracotta.contracts import Rules
from terracotta.drafting import draft

data = get_dataset()
as_of = data.team.lender.today
rules = Rules(bank_holidays=data.team.lender.bank_holidays)
owners = {owner.user_id: owner for owner in data.team.users}
assessment, drafting = [], []
for _ in range(31):
    start = process_time()
    rows = assess(data, as_of=as_of, rules=rules)
    assessed = process_time()
    for row in rows:
        draft(row, _build_context(row, as_of=as_of), owners[row.owner_id])
    assessment.append(assessed - start)
    drafting.append(process_time() - assessed)
print(len(rows), median(assessment), median(drafting))
PY
```

If a paid provider is added later, measure input/output tokens and calls
including retries, then multiply each token total by its price per million
and divide by one million and the number of assessed threads. There is no
token-based estimate for an unchosen provider here.
