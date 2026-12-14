# Blind held-out sample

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

An AI coding agent, not a human or the client, read the raw conversations in
`mailbox.json` and annotated them using only the status table in
`02_Claret_Capital_Outreach_Agent.md`. The annotator was blind to Terracotta's
agent code and outputs; it did not call an external LLM or use a script to
infer statuses. These are independent second-opinion labels, not ground truth.
The freeze is the first commit adding `claret-outreach/labels_heldout.json`
(`git log --diff-filter=A -- claret-outreach/labels_heldout.json`).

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
