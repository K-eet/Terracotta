import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import ThreadPage from "../app/threads/[threadId]/page";
import type { Draft, ThreadAssessment } from "../contracts.generated";

const thread: ThreadAssessment = {
  thread_id: "thread-1",
  owner_id: "owner-1",
  status: "not_now",
  next_action: {
    action: "re_engage",
    due_date: "2026-12-13",
    reason: "New funding",
  },
  evidence: [
    {
      kind: "signal",
      source_id: "S001",
      excerpt: "Acme announces a fresh equity round",
    },
  ],
};
const draft: Draft = {
  thread_id: thread.thread_id,
  owner_id: thread.owner_id,
  subject: "Following up",
  body: "Congratulations on the new round.",
  state: "pending",
};

it.fails.each(["approve", "dismiss"] as const)(
  "supports evidence and explicit draft %s",
  async (action) => {
    const state = action === "approve" ? "approved" : "dismissed";
    const requests = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        return Response.json(draft);
      }
      if (init?.method === "PATCH") {
        return Response.json({ ...draft, body: "Edited follow-up", state });
      }
      return Response.json(thread);
    });
    vi.stubGlobal("fetch", requests);
    render(
      <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
    );
    const user = userEvent.setup();
    expect(await screen.findByText(thread.evidence![0].excerpt)).toBeVisible();
    await user.click(screen.getByRole("button", { name: /generate draft/i }));
    const body = await screen.findByRole("textbox", { name: /draft body/i });
    await user.clear(body);
    await user.type(body, "Edited follow-up");
    await user.click(
      screen.getByRole("button", { name: new RegExp(action, "i") }),
    );
    expect(await screen.findByText(new RegExp(state, "i"))).toBeVisible();
    expect(requests.mock.calls.some(([url]) => url.endsWith("/send"))).toBe(
      false,
    );
    const patch = requests.mock.calls.find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(patch?.[0]).toBe("/api/threads/thread-1/draft");
    expect(JSON.parse(String(patch?.[1]?.body))).toMatchObject({
      state,
      body: "Edited follow-up",
      owner_id: thread.owner_id,
    });
  },
);
