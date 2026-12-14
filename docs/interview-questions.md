# Interview questions

1. **What problem did you solve, and how did you discover it?**

   The [brief](../claret-outreach/02_Claret_Capital_Outreach_Agent.md) identifies
   missing follow-up tracking and team coordination after first contact.
   The [exports](../claret-outreach/README.md) show stale CRM data and
   duplicate domains. The app turns that into an owner queue and a team
   overlap view. I have no measured client savings to claim.
   [Code: `get_queue` and `get_conflicts`.](../api/main.py)

2. **What runs today, and what is deliberately out of scope?**

   The local app defaults to synthetic exports. Optional read-only
   [Outlook and Gmail connectors](MAILBOX_CONNECTORS.md) exist, but neither has
   been run against a real mailbox. There is no CRM write-back, public deployment,
   or Outlook add-in. The browser-only demo is illustrative.
   [Code: `load_dataset_from_env`](../terracotta/connectors/loader.py) and
   [`demoRequest`.](../web/src/app/demo-api.ts)

3. **Why use rules instead of an LLM classifier?**

   Graph folder and calendar metadata and explicit workflow rules were enough
   to build a reproducible, inspectable first pass. Message excerpts explain
   the output; unfamiliar phrasing can still break the rules.
   [Code: `read_intent`](../terracotta/agent/messages.py) and
   [`_ThreadState.consume`.](../terracotta/agent/__init__.py)

4. **How do you keep two mailboxes from sharing draft state?**

   The identity is mailbox owner plus provider thread ID. Gmail maps
   `threadId` into the same `conversationId` field Outlook uses. Public IDs
   are qualified for collisions; SQLite keys drafts by owner and original ID.
   The key does not include the provider or tenant and is not authentication.
   [Code: `Dataset.thread_ids_by_mailbox`](../terracotta/dataset.py),
   [Gmail mapping](../terracotta/connectors/gmail.py),
   [`_stored_thread_id`](../api/main.py) and
   [`SQLiteRepository`.](../api/repository.py)

5. **What happens when mailbox and CRM disagree?**

   The mailbox determines the work owner. An exact external contact address
   outranks a domain match; a CRM row owned by the mailbox owner can break
   row ties. Unresolved ties produce `review_match` and block drafting and
   approval. Domain-only matches have low confidence, not a probability.
   [Code: `_CRMIndex.match` and `assess`](../terracotta/agent/__init__.py)
   and [`_require_resolved_match`.](../api/main.py)

6. **How do you avoid treating a proposal or auto-reply as a positive reply?**

   The parser strips quoted text, distinguishes bounces and OOO, and looks
   for a structured Graph request/acceptance (when available) or a confirmed
   time rather than a proposal. Gmail does not supply those Graph meeting fields.
   A weekday/date mismatch can leave a text-only booking unconfirmed.
   [Code: `message_text`, `read_intent` and `_confirmed_meeting_time`.](../terracotta/agent/messages.py)

7. **How are follow-ups scheduled and changed?**

   Default unanswered follow-up is seven working days, with a three-touch
   limit; a live reply gets two working days. The date and holiday calendar
   are explicit inputs. The API persists timing changes and includes overdue
   items in the owner queue.
   [Code: `Rules`](../terracotta/contracts.py),
   [`_next_action` and `add_working_days`](../terracotta/agent/__init__.py),
   [`get_as_of`, `put_rules` and `get_queue`.](../api/main.py)

8. **What makes a deferred thread actionable again?**

   Use its stated revisit date, or the configured fallback, unless a newer
   matching funding round or finance hire is eligible. In that case attach
   the signal and recommend re-engaging; status remains `not_now`.
   [Code: `_reactivation` and `_next_action`.](../terracotta/agent/__init__.py)

9. **How do you stop two people contacting the same company?**

   The app flags overlaps by normalized company domain and distinct mailbox
   owners. It does not stop a send or assign a winner; the team coordinates.
   It can miss a company represented by different domains.
   [Code: `get_conflicts`.](../api/main.py)

10. **Does the draft sound like the sender, and what keeps it grounded?**

    Not reliably: the local provider uses templates, a contact greeting
    where known, and an owner signature. The interface passes cleaned thread
    context and requests grounded output, but a real model's factuality
    and tone would need separate checks. The app allows manual edits.
    [Code: `_build_context`](../api/main.py) and
    [`draft` and `FakeDraftProvider`.](../terracotta/drafting/__init__.py)

11. **What exactly does approval do?**

    It saves the reviewed draft and, for an email rather than a note, a
    simulated outbound event in SQLite. Reassessment replays that event;
    a referral introduction gets its own simulated thread. Identical
    approval retries do not add another event. There is no actual send.
    [Code: `review_draft`](../api/main.py),
    [`SQLiteRepository.save_review`](../api/repository.py) and
    [`assess`.](../terracotta/agent/__init__.py)

12. **What does 60/60 prove, and where is the weakest evidence?**

    It measures status agreement with an AI labeller of the same general
    kind as the AI coding agent used to build the classifier. The shared
    rubric and synthetic templates can produce correlated errors. The
    last-message direction baseline got 37/60 held out, versus 19/40 on the public
    dev set. Neither score assesses real mail, decisions to act, or drafts.
    [Code: evaluator](../claret-outreach/evaluate.py) and
    [holdout protocol.](../claret-outreach/HOLDOUT.md)

13. **What did AI do, and how did you check its work?**

    The repo records AI assistance with development and AI annotation of the
    held-out sample. The tests exercise edge cases; the evaluator checks
    export coverage and scores both the agent and the last-message direction
    baseline against the labels.
    [Code: agent tests](../tests/test_agent_tdd.py),
    [held-out checks](../tests/test_heldout_eval.py), and
    [AI-use note.](ai-use.md)

    **TODO (Keet):** Add only firsthand details you can verify about what you
    delegated to AI, what you personally reviewed or changed, and how you checked
    it. Co-author credits and tests do not establish those details.

14. **What does a thread cost?**

    $0 in model charges at runtime: both [assessment](../terracotta/agent/__init__.py)
    and [template drafting](../terracotta/drafting/__init__.py) are local.
    At an assumed $0.05 per CPU-hour, the measured synthetic batch implies
    about $0.000000013 per thread for assessment and one draft
    ($0.0000000052 for assessment alone), excluding hosting and review.
    It is not a production bill.
    [Measurement and formula.](claret-client-note.md#cost-per-thread)

15. **How would you put it in front of the ten-person team safely?**

    Start with synthetic examples, then verify the Outlook connector on an
    approved test mailbox before a two-owner shadow pilot in separate local
    instances. Compare against human judgments. A shared rollout to the other
    eight needs multi-mailbox loading and identity-based access on top of the
    current one-mailbox API setup. Keep sends and CRM updates manual.
    [Code: `load_dataset_from_env`](../terracotta/connectors/loader.py);
    [access gaps](../ARCHITECTURE.md) and
    [proposed rollout.](claret-client-note.md#proposed-rollout-not-a-record-of-client-activity)
