import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import RulesPage from "../app/rules/page";
import type { Rules } from "../contracts.generated";

const rules: Rules = {
  follow_up_working_days: 7,
  max_unanswered_touches: 3,
  reply_working_days: 2,
  park_days: 90,
  suppress_months: 12,
  ooo_retry_working_days: 1,
  bank_holidays: ["2026-12-25", "2026-12-28", "2027-01-01"],
};

afterEach(() => vi.unstubAllEnvs());

it("only offers the follow-up interval in the standalone sample", async () => {
  vi.stubEnv("NEXT_PUBLIC_TERRACOTTA_DEMO", "1");
  render(<RulesPage />);

  expect(
    await screen.findByText(/preset recommendations do not change/i),
  ).toHaveTextContent(/for simulated sends only/i);
  expect(screen.getAllByRole("spinbutton")).toEqual([
    screen.getByLabelText("Follow-up interval"),
  ]);
});

it("saves timing edits with the existing holiday calendar", async () => {
  const api = vi.fn(async (_url: string, init?: RequestInit) =>
    Response.json(
      init?.method === "PUT" ? JSON.parse(String(init.body)) : rules,
    ),
  );
  vi.stubGlobal("fetch", api);
  render(<RulesPage />);
  const user = userEvent.setup();
  const field = await screen.findByLabelText("Follow-up interval");
  await user.clear(field);
  await user.type(field, "40");
  await user.click(screen.getByRole("button", { name: "Save timing rules" }));
  expect(await screen.findByRole("status")).toHaveTextContent(
    "Timing rules saved",
  );
  const saved = api.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(JSON.parse(String(saved?.[1]?.body))).toEqual({
    ...rules,
    follow_up_working_days: 40,
  });
});
it("keeps entered rules and reports a failed save", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) =>
      init?.method === "PUT"
        ? Response.json({ detail: "Storage unavailable" }, { status: 503 })
        : Response.json(rules),
    ),
  );
  render(<RulesPage />);
  const user = userEvent.setup();
  const field = await screen.findByLabelText("Follow-up interval");
  await user.clear(field);
  await user.type(field, "4");
  await user.click(screen.getByRole("button", { name: "Save timing rules" }));
  await waitFor(() =>
    expect(screen.getByRole("alert")).toHaveTextContent("Storage unavailable"),
  );
  expect(field).toHaveValue(4);
});
