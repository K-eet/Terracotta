import { afterEach, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setTheme } from "@devin/ds-kit";
import type { ReactNode } from "react";
import { reloadPage } from "../app/browser-navigation";
import Shell from "../app/shell";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
vi.mock("../app/browser-navigation", () => ({ reloadPage: vi.fn() }));
vi.mock("../app/demo-summary", () => ({
  default: () => null,
  DemoSummaryProvider: ({ children }: { children: ReactNode }) => children,
  useDemoSummary: () => ({ data: undefined }),
}));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  delete document.documentElement.dataset.presentation;
});

it("keeps workspace controls light when the design kit selects dark mode", () => {
  setTheme("dark");
  render(
    <Shell>
      <input aria-label="Search companies" />
    </Shell>,
  );
  expect(document.documentElement).toHaveClass("light");
  expect(document.body).toHaveClass("light");
  expect(document.documentElement.style.colorScheme).toBe("light");

  act(() => setTheme("dark"));
  expect(document.documentElement).toHaveClass("light");
  expect(document.body).not.toHaveClass("dark");
});

it("keeps the live workspace and TV toggle usable when browser storage is blocked", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  render(
    <Shell>
      <h1>My working queue</h1>
    </Shell>,
  );
  expect(screen.getByText("My working queue")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "TV mode off" }));
  expect(screen.getByRole("button", { name: "TV mode on" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(document.documentElement).toHaveAttribute("data-presentation", "true");
});

it("clears simulated sends along with other demo state on reset", async () => {
  vi.stubEnv("NEXT_PUBLIC_TERRACOTTA_DEMO", "1");
  const keys = [
    "terracotta-demo-drafts",
    "terracotta-demo-rules",
    "terracotta-demo-sends",
  ];
  for (const key of keys) localStorage.setItem(key, "{}");
  render(<Shell>Demo workspace</Shell>);
  await userEvent.click(screen.getByRole("button", { name: "Reset demo" }));
  for (const key of keys) expect(localStorage.getItem(key)).toBeNull();
  expect(reloadPage).toHaveBeenCalledOnce();
});
