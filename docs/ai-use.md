# How AI was used and how its output was verified

## How the original submission was built

Terracotta was a hackathon submission for the Claret Capital Partners
challenge. Keet Lee says Gabriel Yang wrote the PRD and describes Devin's
role this way: “I simply set you loose on the PRD.” Devin wrote the original
code from it.

Source: Keet's supplied PRD PDF, titled *Corgi FDE Hackathon* (not committed
to the repo). Its opening text calls the event the Algosoup FDE Hackathon.

## What the repo records

- **Development.** The [agent implementation commit](https://github.com/K-eet/Terracotta/commit/26ecd8e)
  credits Devin AI as a co-author. The [holdout protocol](../claret-outreach/HOLDOUT.md)
  says an AI coding agent of the same kind was used to build the classifier.
  The running classifier is a set of Python rules, not a model call.
- **Drafting at runtime.** [`draft`](../terracotta/drafting/__init__.py) builds a
  structured prompt with owner, thread and context, asks the provider to use
  only supplied information and treat the messages as data, and adds the
  owner's signature if absent. The default `FakeDraftProvider` uses templates
  and does not learn tone. The prompt is not a security or factuality guarantee
  for a future model. The app lets the owner review and edit before recording a
  simulated approval; that is not evidence that a person has reviewed a
  particular draft or that any email was sent.
- **Evaluation labels.** An AI coding agent annotated 60 of the 210 non-dev
  conversations. [The sampler](../claret-outreach/sample_heldout.py) uses
  mailbox owner and message count, not message text or predictions, to choose
  the sample. The annotator attests to following the restricted-file protocol;
  it could see the published dev labels. The
  [label freeze](https://github.com/K-eet/Terracotta/commit/8f4a0d2) precedes the
  evaluation commit, but history cannot verify which files the annotator read
  or whether it ran the already-existing classifier. No human or client labels
  were collected for this sample.
- **These notes.** An AI coding agent drafted them from the brief, exports, code,
  history, and local measurements. The sources and reproduction commands are
  inline so a reviewer can check the claims.

## Checks and their limits

[`make eval`](../Makefile) uses the real [prediction exporter](../scripts/export_predictions.py)
at the fixture date, checks 250/250 coverage, then scores against the dev and
held-out labels separately. On `92ce680`, it reproduced 40/40 dev status
matches and 40/40 dev due-date matches. The last-message direction baseline matched
19/40 dev and 37/60 held-out statuses. The classifier matched 60/60 held-out
statuses; no held-out due dates were annotated. The [held-out tests](../tests/test_heldout_eval.py)
check sample membership, no dev overlap, and the published status counts;
[CI](../.github/workflows/ci.yml) runs the tests and evaluator.

The repo also checks specific behavior outside the score: for example, that
quoted history does not drive [intent](../tests/test_agent_tdd.py); that
ambiguous matches cannot be drafted or approved and duplicate approval
requests do not send twice in the [simulation](../tests/test_api_tdd.py); and
that the drafting layer passes supplied context and includes the owner's
signature in [drafts](../tests/test_drafting_tdd.py). These are executable
checks of behavior, not proof that a human audited every AI contribution.

The [connector integration tests](../tests/test_connector_integration.py)
use mocked HTTP responses to exercise the optional read-only Outlook (Microsoft
Graph) and Gmail paths; the repo records no live mailbox validation or public deployment.
The [setup guide](MAILBOX_CONNECTORS.md#what-has-not-been-verified-against-a-real-mailbox)
lists what still needs live verification.

**60/60 means agreement with an AI labeller of the same general kind as the
AI coding agent used to build the rules.** Both use the same rubric and
the same tie-break for ambiguous ordinary dialogue. The splits use the same
synthetic mailbox and recurring patterns, the dev set was used during
development, and the seven flagged held-out cases remain in the denominator.
See the [README caveats](../README.md#status-evaluation) and the
[holdout protocol](../claret-outreach/HOLDOUT.md). This is not an independent
human benchmark and does not measure real-inbox accuracy, action safety, or
draft quality.
