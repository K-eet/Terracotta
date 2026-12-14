import { act } from "@testing-library/react";
import type { ReactNode } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { expect, it, vi } from "vitest";
import RootLayout from "../app/layout";

vi.mock("../app/shell", () => ({
  default: ({ children }: { children: ReactNode }) => children,
}));

it.each(["light", "dark"])(
  "hydrates without warnings after the design kit initializes the %s theme",
  async (theme) => {
    const app = <RootLayout>Workspace</RootLayout>;
    const page = new DOMParser().parseFromString(
      renderToString(app),
      "text/html",
    );
    page.documentElement.className = theme;
    page.documentElement.style.colorScheme = theme;
    page.body.className = theme;
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => {});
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
  },
);
