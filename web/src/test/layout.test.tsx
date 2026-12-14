import { act } from "@testing-library/react";
import type { ReactNode } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { expect, it, vi } from "vitest";
import RootLayout from "../app/layout";

vi.mock("../app/shell", () => ({
  default: ({ children }: { children: ReactNode }) => children,
}));

it("hydrates the server-rendered light workspace without warnings", async () => {
  const app = <RootLayout>Workspace</RootLayout>;
  const page = new DOMParser().parseFromString(
    renderToString(app),
    "text/html",
  );
  expect(page.documentElement.style.colorScheme).toBe("light");
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  let root: ReturnType<typeof hydrateRoot> | undefined;
  try {
    await act(async () => {
      root = hydrateRoot(page, app);
    });
    expect(consoleError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root?.unmount());
    consoleError.mockRestore();
  }
});
