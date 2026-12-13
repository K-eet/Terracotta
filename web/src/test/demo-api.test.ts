import { beforeEach, expect, it } from "vitest";
import { demoRequest } from "../app/demo-api";
import type { Draft, Rules, ThreadAssessment } from "../contracts.generated";

beforeEach(() => localStorage.clear());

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
