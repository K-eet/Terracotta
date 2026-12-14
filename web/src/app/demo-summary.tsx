"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { DemoSummary as Summary } from "../contracts.generated";
import { useResource } from "./ui";

const DemoSummaryContext = createContext<{
  data?: Summary;
  loading: boolean;
}>({ loading: true });

export function DemoSummaryProvider({ children }: { children: ReactNode }) {
  const summary = useResource<Summary>("/api/demo");
  return (
    <DemoSummaryContext.Provider value={summary}>
      {children}
    </DemoSummaryContext.Provider>
  );
}

export function useDemoSummary() {
  return useContext(DemoSummaryContext);
}

export default function DemoSummary() {
  const { data: summary, loading } = useDemoSummary();
  if (loading) return <p>Loading synthetic demo data…</p>;
  if (!summary) return <p>Synthetic demo data unavailable.</p>;
  return (
    <p>
      Synthetic mailbox: {summary.thread_count} threads across{" "}
      {summary.owner_count} owners · as of {summary.as_of}
    </p>
  );
}
