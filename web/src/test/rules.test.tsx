import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import RulesPage from "../app/rules/page";
import type { Rules } from "../contracts.generated";
import { expectPageSpec } from "./tdd";

const rules: Rules = {
  follow_up_working_days: 7,
  max_unanswered_touches: 3,
  reply_working_days: 2,
  park_days: 90,
  suppress_months: 12,
  ooo_retry_working_days: 1,
  bank_holidays: ["2026-12-25", "2026-12-28", "2027-01-01"],
};

it.fails("loads and saves the configured timing rules", async (context) => {
  const requests = vi.fn(async (_url: string, init?: RequestInit) =>
    Response.json(
      init?.method === "PUT" ? { ...rules, follow_up_working_days: 5 } : rules,
    ),
  );
  vi.stubGlobal("fetch", requests);
  await expectPageSpec(
    context,
    <RulesPage />,
    "Timing rules editor is not implemented yet.",
    async () => {
      const input = await screen.findByRole("spinbutton", {
        name: /follow.up.*working days/i,
      });
      expect(input).toHaveValue(7);
      const user = userEvent.setup();
      await user.clear(input);
      await user.type(input, "5");
      await user.click(screen.getByRole("button", { name: /save/i }));
      expect(await screen.findByRole("status")).toHaveTextContent(/saved/i);
      const put = requests.mock.calls.find(
        ([, init]) => init?.method === "PUT",
      );
      expect(put?.[0]).toBe("/api/rules");
      expect(JSON.parse(String(put?.[1]?.body))).toEqual({
        ...rules,
        follow_up_working_days: 5,
      });
    },
  );
});
