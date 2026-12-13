import { render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import type { TestContext } from "vitest";

class KnownStub extends Error {}

export async function expectPageSpec(
  { task }: TestContext,
  page: ReactElement,
  placeholder: string,
  spec: () => Promise<void>,
) {
  try {
    render(page);
    if (screen.queryByText(placeholder)) throw new KnownStub(placeholder);
    await spec();
  } catch (error) {
    if (!task.fails || error instanceof KnownStub) throw error;
    // A return becomes an unexpected pass under it.fails, keeping other errors red.
    console.error(error);
  }
}
