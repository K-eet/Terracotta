import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Shell from "../app/shell";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
vi.mock("../app/demo-summary", () => ({ default: () => null }));

afterEach(() => {
  vi.restoreAllMocks();
  delete document.documentElement.dataset.presentation;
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
