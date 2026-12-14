# Claret Capital track: outreach data

Synthetic data for the outreach follow-up agent. The lender is a fictional firm, **Ashbrook Growth Capital** (`@ashbrookgc.com`). **Today is Sunday 13 December 2026.** Every company, person and VC firm is invented.

| File | Contents |
| --- | --- |
| `team.json` | 10 users (sectors, office, signature, the VC partners each knows) and 16 VC firms with their partners |
| `crm_export.json` | 300 companies with 599 contacts, owner, CRM stage, last contact date, investors, last round |
| `mailbox.json` | 627 messages across 10 mailboxes, in Microsoft Graph message format |
| `signals.json` | 95 dated events: funding rounds, finance hires, headcount changes, other lenders' facilities, other news |
| `labels_dev.json` | Correct status and default next action for 40 threads |
| `score.py` | Scores your status predictions |

## The mailbox

`mailbox.json` has one entry per user. Each `value` array is what `GET /users/{id}/messages` returns across Inbox and Sent Items, newest first. Use `mailFolders` to tell the two folders apart.

- **A thread is a `conversationId`.** There are 250 threads, and every message lives in the mailbox of the teammate who owns the thread.
- Bodies are HTML. Replies quote the previous message under a `From: / Sent: / To: / Subject:` block, so strip it before you classify.
- Calendar traffic is `#microsoft.graph.eventMessage` with `meetingMessageType` (`meetingRequest`, `meetingAccepted`) and `startDateTime`.
- Auto-replies and delivery failures arrive like any other inbound message. Read them; don't just check the sender.

## Things that are deliberately messy

- The CRM is stale. `last_contact_date` is often wrong or missing, `crm_stage` lags the mailbox, and the CRM owner is not always the person who emailed.
- Some prospects reply from a personal address, or sign with only a first name.
- Some referred people are not in the CRM yet.
- A few companies appear twice in the CRM under slightly different names but the same domain.
- Some companies are emailed by more than one teammate. Those are your conflicts.
- Signal company names don't always match the CRM exactly (" Ltd", " GmbH"), and some have no domain.

## Statuses

`awaiting_reply`, `live`, `meeting_booked`, `not_now`, `referred`, `declined`, `bounced_ooo`. The definitions are in the brief. Each thread's status is its state **as of today**.

## Default next actions used in the labels

The labels use the brief's default rules. Working days are Monday to Friday, excluding England and Wales bank holidays (25 and 28 December 2026, 1 January 2027).

| Status | `action` | `due_date` |
| --- | --- | --- |
| Awaiting reply, fewer than 3 touches | `follow_up` | last outbound message + 7 working days |
| Awaiting reply, 3 unanswered touches | `close_or_try_other_contact` | today |
| Live | `reply` | their last reply + 2 working days |
| Meeting booked | `update_crm_stage` | today |
| Not now | `park_until` | the date they gave, or the deferral + 90 days if they gave none |
| Not now, with a later funding round or finance hire in `signals.json` | `re_engage` | today |
| Referred | `add_contact_and_start_thread` | today |
| Declined | `close_and_suppress` | the decline + 12 months |
| Bounced | `fix_address` | today |
| Out of office | `retry_after_return` | the return date + 1 working day (today at the earliest) |

Dates in the past mean the action is overdue. The labels also hold an `extracted` object with the revisit date, the referred contact, the return date or the meeting time, where one applies.

## Scoring

Run `make eval` from the repository root to generate actual agent predictions and
score both the dev set and the [AI-annotated held-out sample](HOLDOUT.md). It uses
temporary JSON and CSV files and removes them before exiting; it does not leave
a `predictions.json` for the standalone scorer.

To export and score directly, run this from the repository root after `make install`:

```bash
(
  set -e
  output_dir="$(mktemp -d)"
  trap 'rm -r "$output_dir"' EXIT
  uv run --locked python -m scripts.export_predictions \
    --json "$output_dir/predictions.json" --csv "$output_dir/predictions.csv"
  uv run --locked python claret-outreach/score.py --require-complete \
    "$output_dir/predictions.json"
  uv run --locked python claret-outreach/score.py --require-complete \
    "$output_dir/predictions.json" claret-outreach/labels_heldout.json
)
```

The example also cleans up its outputs. To keep the export, pass your own JSON
and CSV paths and skip the temporary directory and cleanup.

Write predictions keyed by `conversationId`:

```json
{"AAQkAGI2...": {"status": "live", "due_date": "2026-12-15"}}
```

A list of `{"thread_id", "status", "due_date"}` objects or a CSV also works. Without a second argument it scores against `labels_dev.json`. The original brief anticipated judge-supplied labels for all 210 other threads; this repository's held-out sample covers 60 of them. **Predict every thread**: a missing labelled thread counts as wrong. Use `--require-complete` to reject an incomplete mailbox export.

The default export uses the fixture date and covers all 250 threads. An export
with an earlier `--as-of` can exclude threads that had not started yet. The
scorer still uses the full fixture for `--require-complete` and the full chosen
label set for accuracy, so an earlier snapshot is not comparable to `make eval`.

The score measures status agreement on the synthetic fixture, not action
safety or draft quality. Due-date agreement is informational; the held-out
labels do not include due dates. A baseline that uses only last-message
direction scores:

| Split | Last-message direction baseline |
| --- | --- |
| Development | 19/40 = 47.5% |
| Held-out | 37/60 = 61.7% |
