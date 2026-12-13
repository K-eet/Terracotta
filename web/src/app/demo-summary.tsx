"use client";

import { useEffect, useState } from "react";
import type { DemoSummary as Summary } from "../contracts.generated";
import { request } from "./ui";

export default function DemoSummary() {
  const [summary, setSummary] = useState<Summary | "unavailable" | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const data = await request<Summary>("/api/demo", {
          signal: controller.signal,
        });
        setSummary(data);
      } catch {
        if (!controller.signal.aborted) setSummary("unavailable");
      }
    }
    void load();
    return () => controller.abort();
  }, []);

  if (summary === null) return <p>Loading synthetic demo data…</p>;
  if (summary === "unavailable") return <p>Synthetic demo data unavailable.</p>;
  return (
    <p>
      Synthetic mailbox: {summary.thread_count} threads across{" "}
      {summary.owner_count} owners · as of {summary.as_of}
    </p>
  );
}
