import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import DemoSummary, { DemoSummaryProvider } from "../app/demo-summary";

it("shows the local dataset overview returned by the API", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        as_of: "2026-12-13",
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
