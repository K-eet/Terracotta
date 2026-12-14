"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { DemoSummary as Summary } from "../contracts.generated";
import { useResource } from "./ui";

export const mailboxSourceLabels: Record<Summary["source"], string> = {
  synthetic: "Synthetic mailbox",
  graph: "Microsoft Graph mailbox (read-only)",
  gmail: "Gmail mailbox (read-only)",
  sample: "Illustrative sample",
};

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
  if (loading) return <p>Loading mailbox summary…</p>;
  if (!summary) return <p>Mailbox summary unavailable.</p>;
  const { source, thread_count, owner_count, as_of } = summary;
  return (
    <p>
      {mailboxSourceLabels[source]}: {thread_count}{" "}
      {thread_count === 1 ? "thread" : "threads"} across {owner_count}{" "}
      {owner_count === 1 ? "owner" : "owners"} · as of {as_of}
    </p>
  );
}
