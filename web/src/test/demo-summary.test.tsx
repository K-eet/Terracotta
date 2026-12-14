import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import DemoSummary, { DemoSummaryProvider } from "../app/demo-summary";
import Shell from "../app/shell";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

afterEach(() => vi.unstubAllEnvs());

it("shows the local dataset overview returned by the API", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        as_of: "2026-12-13",
        source: "synthetic",
        thread_count: 250,
        owner_count: 10,
      }),
    ),
  );
  render(
    <DemoSummaryProvider>
      <DemoSummary />
    </DemoSummaryProvider>,
  );
  expect(await screen.findByText(/250 threads across 10 owners/)).toBeVisible();
});

it.each([
  ["graph", "Microsoft Graph mailbox (read-only)"],
  ["gmail", "Gmail mailbox (read-only)"],
])("labels a configured %s mailbox in the workspace", async (source, label) => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        source,
        as_of: "2026-12-13",
        thread_count: 1,
        owner_count: 1,
      }),
    ),
  );
  render(<Shell>Workspace</Shell>);

  expect(await screen.findByText(label + " · No email sending")).toBeVisible();
  expect(
    screen.getByText(label + ": 1 thread across 1 owner · as of 2026-12-13"),
  ).toBeVisible();
  expect(screen.queryByText("Ashbrook Growth Capital")).not.toBeInTheDocument();
});

it("labels the standalone browser data as illustrative", async () => {
  vi.stubEnv("NEXT_PUBLIC_TERRACOTTA_DEMO", "1");
  render(<Shell>Workspace</Shell>);

  expect(
    await screen.findByText("Illustrative sample · No email sending"),
  ).toBeVisible();
});
