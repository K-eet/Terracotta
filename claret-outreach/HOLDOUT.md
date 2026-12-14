# Held-out sample protocol

Run from the repository root:

```sh
python3 claret-outreach/sample_heldout.py
```

The sampler excludes the 40 dev IDs from the 250 conversations and selects
60 of the remaining 210. It stratifies by mailbox owner and message count
(one message vs. two or more), giving 20 strata. It allocates seats
proportionally using largest remainders (ties by stratum key), then ranks
thread IDs within each stratum by SHA-256 of
`terracotta-holdout-v1:<thread_id>`. The seed is fixed. Message text, dev
statuses, and agent predictions play no part in sample selection.

An AI coding agent, not a human or the client, annotated the raw conversations
using the brief's status table as the rubric. The protocol also allowed the
dataset README and exports, `labels_dev.json` for dev IDs and the label schema,
and `score.py`. It did not hide the dev statuses, reasons, or next actions in
that file.

The annotator was instructed not to open `terracotta/`, `api/`, `scripts/`,
`tests/`, `web/`, or `ARCHITECTURE.md`, or run the agent or exporter before
freezing the labels. The annotator attests to following that protocol and not
calling an external LLM or using a script to infer statuses. The original
branch froze the labels at `9e3473e`; the same held-out label file landed on
main in squash commit `8f4a0d2`. The original commit is not a mainline ancestor.
Git cannot verify which files the annotator read or whether the agent had been
run, since the classifier already existed before the freeze.

The annotator is the same kind of AI coding agent as the one used to build
Terracotta's rule-based classifier. Both applied the “our message is last”
tie-break for ambiguous ordinary dialogue. Their errors are likely correlated,
so this second-opinion agreement is weaker evidence than agreement with an
independent human annotator; the labels are not ground truth.

The 60 held-out threads come from the same synthetic mailbox as dev and
include 15 one-message threads labelled `awaiting_reply`. The scorer measures
status agreement, not whether the follow-up action is safe or appropriate.
The held-out labels have no due dates and do not validate draft quality;
independent human adjudication and real-mailbox validation remain out of scope.

The table doesn't state how to resolve overlapping definitions. An
acknowledgement does not erase a deferral or a referral, and a substantive
reply supersedes an older auto-reply. A proposed time is not an agreed time.
When our latest message is a substantive answer or follow-up after ordinary
dialogue, the labels follow the literal “our message is the last one” test
and flag the competing “they replied” reading. The expired auto-reply followed
by unanswered outreach is likewise flagged. Ambiguous labels remain in the
scoring denominator.

| Ambiguous thread ID | Why it is labelled awaiting reply |
| --- | --- |
| `AAQkAGI2O6Epo_QOUJFbh0tymJ51IVCCef3WjTFhfBOie-7pDMWX_P-oweelcHc7=` | Simone promised to suggest times, but Tom's subsequent answer and bump are unanswered. |
| `AAQkAGI2vRyFT2TS9jq6fwiDqIJnY3Hg36xCiSkH_E4AeT0m-tSMNW32pbbl36ke=` | Beatriz promised times after speaking to the CFO, but Priya's two later messages have no reply. |
| `AAQkAGI227PJL-2Uj6aal4f2UkI9GCMtC9cU7UVaYHBmbcaig0NXCwiLP8nOfr8a=` | Hanna asked about pricing, but Priya's reply and offer to model it are the latest message. |
| `AAQkAGI2zNBZv7fENWQcBX-bLlG3_YBknfwR-ed2Xddb9tTek_0v2Jt-fKQpNcLp=` | Harriet asked about closing time; Daniel answered, with no reply yet. |
| `AAQkAGI2RHoN9QtzYGfGwPq5GDuzPN-XHrBGBTEeFyi9v5SSUNJb-D57cOo8U17F=` | Hannah followed up after Sebastian's OOO return date and has no further reply. |
| `AAQkAGI2pZCl4OL7BgjfoxmJn-4T-YYgBslGzzdI45CPPjFzDD_3KBbXsCLrPboP=` | Anna asked about pricing; James answered and offered a call, with no reply yet. |
| `AAQkAGI26xMlaGEetYPNXO4ApNcHgaOhJkWkRPRATwiMEGVBzhjMHhewCSIXc1hx=` | Harriet asked about closing time; James answered and offered a call, with no reply yet. |
