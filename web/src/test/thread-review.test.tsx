import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import ThreadPage from "../app/threads/[threadId]/page";
import type { Draft } from "../contracts.generated";
import { makeThread } from "./fixtures";
import { demoRequest } from "../app/demo-api";

const thread = makeThread({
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
});
const draft: Draft = {
  thread_id: thread.thread_id,
  owner_id: thread.owner_id,
  subject: "Following up",
  body: "Congratulations on the new round.",
  state: "pending",
};

it.each(["approve", "dismiss"] as const)(
  "supports evidence and explicit draft %s",
  async (action) => {
    const state = action === "approve" ? "approved" : "dismissed";
    let savedDraft: Draft | null = null;
    const requests = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/owners") return Response.json([]);
      if (url.includes("/draft") && !init?.method) {
        return Response.json(savedDraft);
      }
      if (init?.method === "POST") {
        return Response.json(draft);
      }
      if (init?.method === "PATCH") {
        savedDraft = { ...draft, body: "Edited follow-up", state };
        return Response.json(savedDraft);
      }
      return Response.json(
        savedDraft?.state === "approved"
          ? {
              ...thread,
              status: "awaiting_reply",
              next_action: {
                action: "follow_up",
                due_date: "2026-12-22",
                reason: "Follow up after simulated send",
              },
            }
          : thread,
      );
    });
    vi.stubGlobal("fetch", requests);
    render(
      <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
    );
    const user = userEvent.setup();
    expect(await screen.findByText(thread.evidence![0].excerpt)).toBeVisible();
    await user.click(
      await screen.findByRole("button", { name: /generate draft/i }),
    );
    const body = await screen.findByRole("textbox", { name: /draft body/i });
    await user.clear(body);
    await user.type(body, "Edited follow-up");
    await user.click(
      screen.getByRole("button", { name: new RegExp(action, "i") }),
    );
    expect(await screen.findByText(new RegExp(state, "i"))).toBeVisible();
    if (action === "approve") {
      expect(await screen.findByText("Awaiting reply")).toBeVisible();
      expect(screen.getByText("Due 22 Dec 2026")).toBeVisible();
      expect(screen.getByText(/simulated send recorded/i)).toBeVisible();
    }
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

it("loads the owner's saved draft on thread open", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/owners") return Response.json([]);
      return Response.json(
        url.includes("/draft?")
          ? { ...draft, body: "Previously edited", state: "approved" }
          : thread,
      );
    }),
  );
  render(
    <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
  );
  expect(await screen.findByDisplayValue("Previously edited")).toBeVisible();
  expect(screen.getByText("Approved · simulated send")).toBeVisible();
  expect(
    screen.getByRole("link", { name: /back to my actions/i }),
  ).toHaveAttribute("href", "/?owner_id=owner-1");
  expect(
    screen.queryByRole("button", { name: /generate draft/i }),
  ).not.toBeInTheDocument();
});

it("addresses referral introductions to the referred contact", async () => {
  localStorage.clear();
  const referred = (await demoRequest(
    "/api/threads/sample-4",
  )) as typeof thread;
  const introduction = (await demoRequest(
    "/api/threads/sample-4/draft?owner_id=U01",
    { method: "POST" },
  )) as Draft;
  expect(introduction.body).toContain("Hi Alex Morgan");
  expect(introduction.subject).toMatch(/introduction/i);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url === "/api/owners"
          ? []
          : url.includes("/draft?")
            ? introduction
            : referred,
      ),
    ),
  );
  render(<ThreadPage params={Promise.resolve({ threadId: "sample-4" })} />);
  expect(
    await screen.findByRole("textbox", { name: /draft body/i }),
  ).toHaveValue(introduction.body);
  expect(screen.getByText("alex@rooken.tech")).toBeVisible();
});
