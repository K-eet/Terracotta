# Outreach follow-up agent

**Partner:** Claret Capital Partners
**Track:** client challenge

## About the partner

Claret Capital Partners is a European venture debt lender that has provided over €1.3B to more than 210 companies. Its 10-person team emails VC-backed, Series A+ companies from Outlook and tracks them in a CRM.

## The problem

Nothing tracks what happens after the first email. There is no flag when a follow-up is due, no list of unanswered threads, and no shared team view of who is talking to whom.

## What it costs

Roughly half a day per person per week, plus missed follow-ups and the same company being contacted by more than one person.

## The challenge

Build an agent that reads outreach email, works out the state of every thread, and tells each person what to do next. The steps below are a suggested approach, not a fixed spec.

1. **Ingest:** load the mailbox and CRM export, and match each thread to a company and contact.
2. **Classify:** give each thread a status (see the table).
3. **Next action:** an action, a due date and a reason for each thread. Timing rules are configurable.
4. **Dashboard:** a standalone web app, not an Outlook add-in, with three views: my actions today; team pipeline by status and owner; conflicts (a company contacted by more than one person).
5. **Draft follow-ups:** one click writes a follow-up in the sender's tone that references the earlier thread.

| Status | Detected when | Default next action |
| --- | --- | --- |
| Awaiting reply | Our message is the last one | Follow up after 7 working days, max 3 touches |
| Live | They replied | Owner replies within 2 working days |
| Meeting booked | Time agreed or invite sent | Update CRM stage |
| Not now | They defer ("after our next round") | Park; revisit on that date or on a funding signal |
| Referred | They point to someone else | Add contact, start a thread |
| Declined | Clear no | Close; suppress for 12 months |
| Bounced / OOO | Delivery failure or auto-reply | Fix the address or retry after their return date |

The defaults are starting points; make them editable.

**Stretch goals, in order of value:** funding signals that reactivate "Not now" threads · pulling dates and names out of replies · warm-intro routing through VC partners · a weekly digest · metrics.

## Data

Synthetic. The lender in the data is a fictional firm, Ashbrook Growth Capital, and "today" is 13 December 2026.

Download: [claret-outreach-data.zip](https://www.algosoup.ai/hackathon/data/claret-outreach-data.zip). The README inside explains the formats and the default next-action rules.

| File | Contents |
| --- | --- |
| `team.json` | The lender's team |
| `crm_export.json` | 300 companies |
| `mailbox.json` | 627 messages, Microsoft Graph format |
| `signals.json` | 95 funding and news events |
| `labels_dev.json` | 40 labelled threads |
| `score.py` | Scoring script |

A rule that only checks who sent the last message scores about 60%. Design for read-only Graph access and a CRM API write-back; a live integration is not needed.

## What good looks like

Each person opens the dashboard and sees today's follow-ups, each with a reason and a ready-to-send draft in their own tone, and the team can see the whole pipeline and any overlaps at a glance.

## Judging

| Criterion | Weight |
| --- | --- |
| Fits Claret's workflow | 30% |
| Status accuracy | 20% |
| Next actions and drafts | 20% |
| Team dashboard | 15% |
| Path to production | 15% |

The best builds are shared with Claret afterwards.

## Out of scope and rules

- No Outlook add-in; build a standalone web app.
- No live mailbox or CRM connection needed.
