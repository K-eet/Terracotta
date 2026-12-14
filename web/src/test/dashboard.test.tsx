import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import QueuePage from "../app/page";
import TeamPage from "../app/team/page";
import ConflictsPage from "../app/conflicts/page";
import Shell from "../app/shell";
import type { Conflict, Owner } from "../contracts.generated";
import { makeThread } from "./fixtures";
const navigation = vi.hoisted(() => ({ owner: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useSearchParams: () =>
    new URLSearchParams(navigation.owner ? { owner_id: navigation.owner } : {}),
  useRouter: () => ({ replace: navigation.replace }),
}));
afterEach(() => {
  navigation.owner = "";
  navigation.replace.mockClear();
});

const owners: Owner[] = [
  {
    user_id: "owner-1",
    name: "Eleanor Whitcombe",
    email: "eleanor@example.test",
  },
  { user_id: "owner-2", name: "James Fairley", email: "james@example.test" },
];
const thread = makeThread({
  thread_id: "thread-1",
  owner_id: "owner-1",
  company_name: "Acme",
  status: "awaiting_reply",
  next_action: {
    action: "follow_up",
    due_date: "2026-12-10",
    reason: "No reply yet",
  },
});
const excluded = makeThread({
  thread_id: "thread-2",
  company_name: "Beacon",
  status: "declined",
});
const summary = {
  as_of: "2026-12-13",
  source: "synthetic",
  thread_count: 2,
  owner_count: 2,
};
const rewindSummary = { ...summary, as_of: "2026-12-10" };
const overdueThread = {
  ...excluded,
  next_action: { ...thread.next_action, due_date: "2026-12-09" },
};
const conflict: Conflict = {
  company_name: "Acme",
  company_domain: "acme.test",
  owner_ids: ["owner-1", "owner-2"],
  thread_ids: ["thread-1", "thread-2"],
};

function mockApi(responses: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Object.hasOwn(responses, url)
        ? Response.json(responses[url])
        : Response.json({ detail: "Unavailable" }, { status: 503 }),
    ),
  );
}

describe("owner queue", () => {
  it("reopens the reviewed owner's queue from the URL and updates its selection URL", async () => {
    navigation.owner = "owner-2";
    mockApi({
      "/api/owners": owners,
      "/api/queue/owner-2": [
        makeThread({ owner_id: "owner-2", company_name: "Beacon" }),
      ],
    });
    render(<QueuePage />);
    expect(await screen.findByText("Beacon")).toBeVisible();
    expect(screen.getByLabelText("Owner")).toHaveValue("owner-2");
    await userEvent
      .setup()
      .selectOptions(screen.getByLabelText("Owner"), "owner-1");
    expect(navigation.replace).toHaveBeenCalledWith("/?owner_id=owner-1", {
      scroll: false,
    });
  });
  it("shows the owner's overdue work with a reason and an evidence link", async () => {
    mockApi({
      "/api/demo": summary,
      "/api/owners": owners,
      "/api/queue/owner-1": [thread],
    });
    render(<QueuePage />, { wrapper: Shell });
    expect(await screen.findByText("No reply yet")).toBeVisible();
    expect(screen.getByText(/overdue/i)).toBeVisible();
    expect(screen.getByRole("link", { name: "Acme" })).toHaveAttribute(
      "href",
      "/threads/thread-1",
    );
  });

  it("counts only actions before the rewound demo date as past due", async () => {
    mockApi({
      "/api/demo": rewindSummary,
      "/api/owners": owners,
      "/api/queue/owner-1": [thread, overdueThread],
    });
    render(<QueuePage />, { wrapper: Shell });
    expect(await screen.findByText(/as of 2026-12-10/)).toBeVisible();
    expect(
      await within(screen.getByText("Past due").parentElement!).findByText("1"),
    ).toBeVisible();
    const table = within(screen.getByRole("table"));
    expect(table.getByText("Today · 10 Dec 2026")).toBeVisible();
    expect(table.getByText("Overdue · 9 Dec 2026")).toBeVisible();
  });

  it("shows an empty state instead of an error when nothing is due", async () => {
    mockApi({ "/api/owners": owners, "/api/queue/owner-1": [] });
    render(<QueuePage />);
    expect(await screen.findByText(/no actions due/i)).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows an accessible error when the queue fails to load", async () => {
    mockApi({ "/api/owners": owners });
    render(<QueuePage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /could not load/i,
    );
  });
});

describe("team views", () => {
  it("uses the rewound demo date for pipeline due labels", async () => {
    mockApi({
      "/api/demo": rewindSummary,
      "/api/owners": owners,
      "/api/threads": [thread, overdueThread],
    });
    render(<TeamPage />, { wrapper: Shell });
    expect(await screen.findByText(/as of 2026-12-10/)).toBeVisible();
    const table = within(await screen.findByRole("table"));
    expect(table.getByText("Today · 10 Dec 2026")).toBeVisible();
    expect(table.getByText("Overdue · 9 Dec 2026")).toBeVisible();
  });

  it("counts only live conversations and upcoming bookings as active", async () => {
    mockApi({
      "/api/owners": owners,
      "/api/threads": [
        makeThread({ ...thread, status: "live" }),
        ...(["upcoming", "past", "cancelled", "unknown"] as const).map(
          (meeting_disposition) =>
            makeThread({
              thread_id: meeting_disposition,
              status: "meeting_booked",
              meeting_disposition,
            }),
        ),
      ],
    });
    render(<TeamPage />);
    const summary = within(
      screen.getByText("active opportunities").parentElement!,
    );
    expect(await summary.findByText("2")).toBeVisible();
    expect(screen.getByText("Upcoming meeting")).toBeVisible();
    expect(screen.getByText("Past meeting")).toBeVisible();
    expect(screen.getByText("Cancelled meeting")).toBeVisible();
    expect(screen.getByText("Meeting date unknown")).toBeVisible();
  });

  it("filters the pipeline by owner and status", async () => {
    mockApi({
      "/api/owners": owners,
      "/api/threads": [excluded],
      "/api/threads?owner_id=owner-1": [excluded],
      "/api/threads?owner_id=owner-1&status=awaiting_reply": [thread],
    });
    render(<TeamPage />);
    const user = userEvent.setup();
    expect(await screen.findByText("Beacon")).toBeVisible();
    await user.selectOptions(await screen.findByLabelText(/owner/i), "owner-1");
    await user.selectOptions(
      screen.getByLabelText(/status/i),
      "awaiting_reply",
    );
    expect(await screen.findByText("Acme")).toBeVisible();
    await waitFor(() =>
      expect(screen.queryByText("Beacon")).not.toBeInTheDocument(),
    );
    expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toContain(
      "/api/threads?owner_id=owner-1&status=awaiting_reply",
    );
  });

  it("counts only conversations matching pipeline text search", async () => {
    mockApi({
      "/api/owners": owners,
      "/api/threads": [
        makeThread({ thread_id: "acme", company_name: "Acme", status: "live" }),
        makeThread({
          thread_id: "acme-past",
          company_name: "Acme Past",
          status: "meeting_booked",
          meeting_disposition: "past",
        }),
        makeThread({
          thread_id: "beacon-upcoming",
          company_name: "Beacon Upcoming",
          status: "meeting_booked",
          meeting_disposition: "upcoming",
        }),
        makeThread({
          thread_id: "beacon",
          company_name: "Beacon",
          status: "not_now",
          next_action: { ...thread.next_action, action: "re_engage" },
        }),
      ],
    });
    render(<TeamPage />);
    const user = userEvent.setup();
    const search = screen.getByRole("textbox", { name: "Search pipeline" });
    await screen.findByText("Acme");

    function expectCounts(
      conversations: number,
      active: number,
      signals: number,
    ) {
      expect(
        screen.getByText("conversations in view").previousElementSibling,
      ).toHaveTextContent(new RegExp(`^${conversations}$`));
      expect(
        screen.getByText("active opportunities").previousElementSibling,
      ).toHaveTextContent(new RegExp(`^${active}$`));
      expect(
        screen.getByText("re-engagement signals").previousElementSibling,
      ).toHaveTextContent(new RegExp(`^${signals}$`));
    }

    expectCounts(4, 2, 1);
    await user.type(search, "acme");
    expect(screen.getByText("Acme")).toBeVisible();
    expect(screen.queryByText("Beacon")).not.toBeInTheDocument();
    expectCounts(2, 1, 0);
    await user.type(search, "-missing");
    expect(screen.getByText("No matching conversations")).toBeVisible();
    expectCounts(0, 0, 0);
  });

  it("shows the same company and both teammate names in the conflicts view", async () => {
    mockApi({ "/api/owners": owners, "/api/conflicts": [conflict] });
    render(<ConflictsPage />);
    expect(await screen.findByText("Acme")).toBeVisible();
    expect(screen.getByText("Eleanor Whitcombe")).toBeVisible();
    expect(screen.getByText("James Fairley")).toBeVisible();
  });
});
