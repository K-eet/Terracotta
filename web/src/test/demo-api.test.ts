import { beforeEach, expect, it } from "vitest";
import { demoRequest } from "../app/demo-api";
import type { Draft, Rules, ThreadAssessment } from "../contracts.generated";

beforeEach(() => localStorage.clear());

it("preserves a slash-containing thread ID in query-based detail and draft requests", async () => {
  const thread = (await demoRequest(
    "/api/threads/sample-1",
  )) as ThreadAssessment;
  const id = "tenant:outlook:mailbox/AA+%2F=/draft";
  const key = new URLSearchParams({ thread_id: id });
  try {
    thread.thread_id = id;
    expect(await demoRequest("/api/thread?" + key)).toEqual(thread);
    key.set("owner_id", thread.owner_id);
    const url = "/api/thread/draft?" + key;
    const draft = await demoRequest(url, { method: "POST" });
    expect(draft).toMatchObject({ thread_id: id, state: "pending" });
    expect(await demoRequest(url)).toEqual(draft);
  } finally {
    thread.thread_id = "sample-1";
  }
});

async function approveSample(id = "sample-1", ownerId = "U01") {
  await demoRequest("/api/threads/" + id + "/draft?owner_id=" + ownerId, {
    method: "POST",
  });
  return demoRequest("/api/threads/" + id + "/draft", {
    method: "PATCH",
    body: JSON.stringify({
      owner_id: ownerId,
      state: "approved",
      body: "Edited message for a simulated send.",
    }),
  }) as Promise<Draft>;
}

it("keeps a dismissed sample draft read-only without simulating a send", async () => {
  const threadPath = "/api/threads/sample-1";
  const draftPath = threadPath + "/draft";
  const originalThread = await demoRequest(threadPath);
  await demoRequest(draftPath + "?owner_id=U01", { method: "POST" });
  const review = (state: Draft["state"], body?: string) =>
    demoRequest(draftPath, {
      method: "PATCH",
      body: JSON.stringify({ owner_id: "U01", state, body }),
    });
  const dismissed = await review("dismissed");
  expect(await review("dismissed")).toEqual(dismissed);
  await expect(review("approved")).rejects.toMatchObject({ status: 409 });
  await expect(review("pending")).rejects.toMatchObject({ status: 409 });
  await expect(review("dismissed", "Edited")).rejects.toMatchObject({
    status: 409,
  });
  expect(await demoRequest(draftPath)).toEqual(dismissed);
  expect(await demoRequest(threadPath)).toEqual(originalThread);
});

it("simulates approval, persists the outbound evidence, and removes it from today's queue", async () => {
  expect((await approveSample()).state).toBe("approved");
  const thread = (await demoRequest(
    "/api/threads/sample-1",
  )) as ThreadAssessment;
  expect(thread.status).toBe("awaiting_reply");
  expect(thread.next_action).toMatchObject({
    action: "follow_up",
    due_date: "2026-12-22",
  });
  expect(thread.next_action.reason).toMatch(/simulat/i);
  expect(
    thread.evidence.some((item) =>
      item.excerpt.includes("Edited message for a simulated send."),
    ),
  ).toBe(true);
  const queue = (await demoRequest("/api/queue/U01")) as ThreadAssessment[];
  expect(queue.some((item) => item.thread_id === "sample-1")).toBe(false);
  const pipeline = (await demoRequest(
    "/api/threads?status=awaiting_reply",
  )) as ThreadAssessment[];
  expect(pipeline.some((item) => item.thread_id === "sample-1")).toBe(true);
});

it("logs the simulated touch without replacing a confirmed meeting or CRM task", async () => {
  const before = (await demoRequest(
    "/api/threads/sample-5",
  )) as ThreadAssessment;
  await approveSample("sample-5", "U02");
  const after = (await demoRequest(
    "/api/threads/sample-5",
  )) as ThreadAssessment;
  expect(after.status).toBe("meeting_booked");
  expect(after.extracted.meeting).toBe(before.extracted.meeting);
  expect(after.next_action).toEqual(before.next_action);
  expect(after.evidence).toHaveLength(before.evidence.length + 1);
  const queue = (await demoRequest("/api/queue/U02")) as ThreadAssessment[];
  expect(queue.some((item) => item.thread_id === "sample-5")).toBe(true);
});

it("uses the current rules and skips bank holidays for simulated follow-ups", async () => {
  const rules = (await demoRequest("/api/rules")) as Rules;
  await demoRequest("/api/rules", {
    method: "PUT",
    body: JSON.stringify({ ...rules, follow_up_working_days: 10 }),
  });
  await approveSample();
  const thread = (await demoRequest(
    "/api/threads/sample-1",
  )) as ThreadAssessment;
  expect(thread.next_action.due_date).toBe("2026-12-29");
});

it("keeps a parked thread unchanged when its draft is approved", async () => {
  const path = "/api/threads/sample-6";
  const before = await demoRequest(path);
  expect((await approveSample("sample-6", "U03")).state).toBe("approved");
  expect(await demoRequest(path)).toEqual(before);
});

it.each(["", " \n\t"])("rejects an empty review body (%j)", async (body) => {
  const path = "/api/threads/sample-1/draft";
  const pending = await demoRequest(path + "?owner_id=U01", { method: "POST" });
  await expect(
    demoRequest(path, {
      method: "PATCH",
      body: JSON.stringify({ owner_id: "U01", state: "approved", body }),
    }),
  ).rejects.toMatchObject({ status: 422 });
  expect(await demoRequest(path)).toEqual(pending);
});

it("keeps the referral and adds a separate awaiting-reply thread", async () => {
  const path = "/api/threads/sample-4";
  const before = await demoRequest(path);
  expect(await approveSample("sample-4")).toMatchObject({
    state: "approved",
    subject: expect.not.stringMatching(/^re:/i),
  });
  expect(await demoRequest(path)).toEqual(before);
  expect(await demoRequest("/api/threads/intro:sample-4")).toMatchObject({
    status: "awaiting_reply",
    contact_email: "alex@rooken.tech",
    evidence: [{ excerpt: expect.stringContaining("Edited message") }],
  });
});

it("preserves a referral send when a regenerated draft is approved again", async () => {
  const path = "/api/threads/sample-4";
  const draftPath = path + "/draft";
  const introPath = "/api/threads/intro:sample-4";
  const thread = (await demoRequest(path)) as ThreadAssessment;
  const contact = thread.extracted.referred_contact!;
  const email = contact.email!;
  const approve = (body: string) =>
    demoRequest(draftPath, {
      method: "PATCH",
      body: JSON.stringify({ owner_id: "U01", state: "approved", body }),
    });
  const sent = await approveSample("sample-4");
  const intro = await demoRequest(introPath);
  expect(intro).toMatchObject({
    contact_email: email,
    evidence: [{ excerpt: expect.stringContaining(sent.body) }],
  });
  const sends = localStorage.getItem("terracotta-demo-sends");
  try {
    contact.email = email.toUpperCase();
    const pending = await demoRequest(draftPath + "?owner_id=U01", {
      method: "POST",
    });
    await expect(approve("Different copy")).rejects.toMatchObject({
      status: 409,
      message: "Draft already sent",
    });
    expect(await demoRequest(draftPath)).toEqual(pending);
    expect(await demoRequest(introPath)).toEqual(intro);

    const approved = await approve(sent.body);
    expect(approved).toEqual({ ...sent, to_email: contact.email });
    expect(await approve(sent.body)).toEqual(approved);
    expect(localStorage.getItem("terracotta-demo-sends")).toBe(sends);
    expect(await demoRequest(introPath)).toEqual(intro);
  } finally {
    contact.email = email;
  }
});

it("rejects a referral draft when there is no recipient", async () => {
  const path = "/api/threads/sample-4";
  const thread = (await demoRequest(path)) as ThreadAssessment;
  const contact = thread.extracted.referred_contact!;
  const email = contact.email;
  try {
    contact.email = null;
    const pending = await demoRequest(path + "/draft?owner_id=U01", {
      method: "POST",
    });
    expect(pending).toMatchObject({ kind: "new_intro", to_email: null });

    await expect(
      demoRequest(path + "/draft", {
        method: "PATCH",
        body: JSON.stringify({ owner_id: "U01", state: "approved" }),
      }),
    ).rejects.toMatchObject({
      status: 422,
      message: "Referred contact email not matched",
    });
    expect(await demoRequest(path + "/draft")).toEqual(pending);
    expect(
      JSON.parse(localStorage.getItem("terracotta-demo-sends") ?? "{}"),
    ).toEqual({});
    await expect(
      demoRequest("/api/threads/intro:sample-4"),
    ).rejects.toMatchObject({
      status: 404,
    });
  } finally {
    contact.email = email;
  }
});

it.each([
  ["sample-1", "U01", "sample-1", "rhaddad@noviapay.com"],
  ["sample-4", "U01", "intro:sample-4", "alex@rooken.tech"],
])(
  "restores a legacy approval for %s even after generating another draft",
  async (id, ownerId, sentThread, recipient) => {
    const draftPath = "/api/threads/" + id + "/draft";
    const threadPath = "/api/threads/" + sentThread;
    localStorage.setItem(
      "terracotta-demo-drafts",
      JSON.stringify({
        [id]: {
          thread_id: id,
          owner_id: ownerId,
          state: "approved",
          subject: "Re: Earlier message",
          body: "Legacy approved body.",
        },
      }),
    );
    const assertRestored = async () => {
      const thread = (await demoRequest(threadPath)) as ThreadAssessment;
      expect(thread.status).toBe("awaiting_reply");
      expect(thread.contact_email).toBe(recipient);
      expect(thread.evidence.at(-1)?.excerpt).toContain(
        "Legacy approved body.",
      );
    };
    await assertRestored();
    await demoRequest(draftPath, { method: "POST" });
    await assertRestored();
  },
);

it("does not restore a simulated send from a legacy approval on a parked thread", async () => {
  const id = "sample-6";
  const path = "/api/threads/" + id;
  const parked = await demoRequest(path);
  localStorage.setItem(
    "terracotta-demo-drafts",
    JSON.stringify({
      [id]: {
        thread_id: id,
        owner_id: "U03",
        state: "approved",
        subject: "Re: Earlier message",
        body: "Legacy parked body.",
      },
    }),
  );
  expect(await demoRequest(path)).toEqual(parked);
  expect(await demoRequest(path + "/draft")).toMatchObject({ kind: "note" });
});
