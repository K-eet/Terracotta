import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import ThreadPage from "../app/threads/[threadId]/page";
import type { Draft, ThreadAssessment } from "../contracts.generated";
import { makeThread } from "./fixtures";
import { demoRequest } from "../app/demo-api";
import { ApiError } from "../app/api-error";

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
  kind: "reply",
  to_email: null,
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

it("shows a match review instead of a draft for an ambiguous contact", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url === "/api/owners"
          ? []
          : makeThread({
              confidence: "low",
              next_action: {
                action: "review_match",
                due_date: "2026-12-13",
                reason: "Confirm the contact.",
              },
            }),
      ),
    ),
  );
  render(
    <ThreadPage params={Promise.resolve({ threadId: thread.thread_id })} />,
  );
  expect(
    await screen.findByRole("heading", { name: "Review match" }),
  ).toBeVisible();
  expect(screen.getByText("Confirm the contact.")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: /generate draft/i }),
  ).not.toBeInTheDocument();
});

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

it.each([
  ["park_until", "not_now"],
  ["close_and_suppress", "declined"],
  ["fix_address", "bounced_ooo"],
  ["close_or_try_other_contact", "awaiting_reply"],
] as const)(
  "approves a %s note without recording a simulated send",
  async (action, status) => {
    localStorage.clear();
    const path = "/api/threads/sample-6";
    const fixture = (await demoRequest(path)) as ThreadAssessment;
    const original = {
      status: fixture.status,
      next_action: fixture.next_action,
    };
    try {
      fixture.status = status;
      fixture.next_action = { ...fixture.next_action, action };
      const before = { ...fixture };
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string, init?: RequestInit) =>
          Response.json(await demoRequest(url, init)),
        ),
      );
      render(
        <ThreadPage
          params={Promise.resolve({ threadId: fixture.thread_id })}
        />,
      );
      await userEvent.click(
        await screen.findByRole("button", { name: "Generate draft" }),
      );
      await userEvent.click(
        await screen.findByRole("button", { name: "Approve without sending" }),
      );
      expect(await screen.findByText("Approved · no email sent")).toBeVisible();
      expect(
        screen.queryByText(/simulated send recorded/i),
      ).not.toBeInTheDocument();
      expect(await demoRequest(path)).toEqual(before);
      expect(
        JSON.parse(localStorage.getItem("terracotta-demo-sends") ?? "{}"),
      ).toEqual({});
    } finally {
      Object.assign(fixture, original);
    }
  },
);

it("links to the new conversation after referral approval", async () => {
  localStorage.clear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) =>
      Response.json(await demoRequest(url, init)),
    ),
  );
  render(<ThreadPage params={Promise.resolve({ threadId: "sample-4" })} />);
  await userEvent.click(
    await screen.findByRole("button", { name: /generate draft/i }),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: /approve.*simulate/i }),
  );
  expect(
    await screen.findByRole("link", { name: /view new intro thread/i }),
  ).toHaveAttribute("href", "/threads/intro%3Asample-4");
  expect(screen.getByText("Referred")).toBeVisible();
});

it.each([
  ["AAQk-thread=", "/api/threads/AAQk-thread%3D", ""],
  ["intro:thread=", "/api/threads/intro%3Athread%3D", ""],
  [
    "tenant:outlook:mailbox:AA+%2F=",
    "/api/threads/tenant%3Aoutlook%3Amailbox%3AAA%2B%252F%3D",
    "",
  ],
  [
    "tenant:outlook:mailbox/AA+%2F=/draft",
    "/api/thread",
    "thread_id=tenant%3Aoutlook%3Amailbox%2FAA%2B%252F%3D%2Fdraft",
  ],
] as const)(
  "opens and drafts against the exact ID %s without URLSearchParams.size",
  async (id, path, key) => {
    class SearchParamsWithoutSize extends URLSearchParams {}
    Object.defineProperty(SearchParamsWithoutSize.prototype, "size", {
      value: undefined,
    });
    vi.stubGlobal("URLSearchParams", SearchParamsWithoutSize);
    const detailUrl = path + (key ? "?" + key : "");
    const draftUrl =
      path + "/draft?" + (key ? key + "&" : "") + "owner_id=" + thread.owner_id;
    const fetchThread = vi.fn(async (url: string) => {
      if (url === detailUrl) return Response.json({ ...thread, thread_id: id });
      if (url === "/api/owners") return Response.json([]);
      if (url === draftUrl) return Response.json(null);
      return Response.json({ detail: "Thread not found" }, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchThread);
    render(
      <ThreadPage
        params={Promise.resolve({ threadId: encodeURIComponent(id) })}
      />,
    );
    expect(await screen.findByText("Not now")).toBeVisible();
    expect(
      await screen.findByRole("button", { name: "Generate draft" }),
    ).toBeVisible();
    expect(fetchThread).toHaveBeenCalledWith(draftUrl, expect.anything());
  },
);

it("lets a reviewer regenerate a stale draft before approving it", async () => {
  localStorage.clear();
  localStorage.setItem(
    "terracotta-demo-drafts",
    JSON.stringify({
      "sample-6": {
        thread_id: "sample-6",
        owner_id: "U03",
        state: "pending",
        subject: "Re: Earlier outreach",
        body: "Old follow-up",
      },
    }),
  );
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      try {
        return Response.json(await demoRequest(url, init));
      } catch (error) {
        if (!(error instanceof ApiError)) throw error;
        return Response.json(
          { detail: error.message },
          { status: error.status },
        );
      }
    }),
  );
  render(<ThreadPage params={Promise.resolve({ threadId: "sample-6" })} />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Approve & simulate send" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /regenerate before approving/i,
  );
  expect(screen.getByRole("textbox", { name: "Draft body" })).toHaveValue(
    "Old follow-up",
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Regenerate draft" }),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Approve without sending" }),
  );
  expect(await screen.findByText("Approved · no email sent")).toBeVisible();
});
