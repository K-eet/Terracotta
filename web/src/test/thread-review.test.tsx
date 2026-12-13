import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import ThreadPage from "../app/threads/[threadId]/page";
import type { Draft } from "../contracts.generated";
import { makeThread } from "./fixtures";
import { expectPageSpec } from "./tdd";

const placeholder = "Thread evidence and draft review are not implemented yet.";
const signal = "Acme announces a fresh equity round";
const thread = makeThread({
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
      excerpt: signal,
    },
  ],
});
const draft: Draft = {
  thread_id: thread.thread_id,
  owner_id: thread.owner_id,
  subject: "Following up",
  body: "Congratulations on the new round.",
  state: "pending",
};

it.fails.for(["approve", "dismiss"] as const)(
  "supports evidence and explicit draft %s",
  async (action, context) => {
    const state = action === "approve" ? "approved" : "dismissed";
    const requests = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        return Response.json(draft);
      }
      if (init?.method === "PATCH") {
        return Response.json({ ...draft, body: "Edited follow-up", state });
      }
      if (url.includes("/draft?")) return Response.json(null);
      return Response.json(thread);
    });
    vi.stubGlobal("fetch", requests);
    await expectPageSpec(
      context,
      <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
      placeholder,
      async () => {
        const user = userEvent.setup();
        expect(await screen.findByText(signal)).toBeVisible();
        await user.click(
          screen.getByRole("button", { name: /generate draft/i }),
        );
        const body = await screen.findByRole("textbox", {
          name: /draft body/i,
        });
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
  },
);

it.fails("loads the owner's saved draft on thread open", async (context) => {
  const draftUrl = "/api/threads/thread-1/draft?owner_id=owner-1";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url === draftUrl
          ? { ...draft, body: "Previously edited", state: "approved" }
          : thread,
      ),
    ),
  );
  await expectPageSpec(
    context,
    <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
    placeholder,
    async () => {
      expect(await screen.findByText(/approved/i)).toBeVisible();
      expect(
        await screen.findByDisplayValue("Previously edited"),
      ).toBeVisible();
    },
  );
});
