"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Input } from "@devin/ds-kit";
import type { Owner, ThreadAssessment } from "../contracts.generated";
import { useDemoSummary } from "./demo-summary";
import {
  Empty,
  ErrorState,
  Loading,
  OwnerSelect,
  ThreadTable,
  useResource,
} from "./ui";

function Queue() {
  const query = useSearchParams();
  const router = useRouter();
  const asOf = useDemoSummary().data?.as_of;
  const owners = useResource<Owner[]>("/api/owners");
  const ownerId = query?.get("owner_id") || owners.data?.[0]?.user_id || "";
  const queue = useResource<ThreadAssessment[]>(
    ownerId ? "/api/queue/" + encodeURIComponent(ownerId) : null,
  );
  const [search, setSearch] = useState("");
  const [view, setView] = useState("all");
  const threads = queue.data || [];
  const visible = threads
    .filter(
      (t) =>
        [t.company_name, t.contact_email, t.company_domain]
          .join(" ")
          .toLowerCase()
          .includes(search.toLowerCase()) &&
        (view === "all" ||
          (view === "signals"
            ? t.next_action.action === "re_engage"
            : t.confidence === "low")),
    )
    .sort((a, b) =>
      a.next_action.due_date.localeCompare(b.next_action.due_date),
    );
  const error = owners.error || queue.error;
  return (
    <>
      <div className="metrics" aria-label="Queue overview">
        <div className="metric">
          <span>Actions due</span>
          <strong>{queue.data ? threads.length : "—"}</strong>
          <small>Ready for your attention</small>
        </div>
        <div className="metric">
          <span>Past due</span>
          <strong>
            {queue.data && asOf
              ? threads.filter((t) => t.next_action.due_date < asOf).length
              : "—"}
          </strong>
          <small>Oldest actions first</small>
        </div>
        <div className="metric signal-metric">
          <span>Reasons to reconnect</span>
          <strong>
            {queue.data
              ? threads.filter((t) => t.next_action.action === "re_engage")
                  .length
              : "—"}
          </strong>
          <small>A new funding or finance signal</small>
        </div>
        <div className="metric">
          <span>Human checks</span>
          <strong>
            {queue.data
              ? threads.filter((t) => t.confidence === "low").length
              : "—"}
          </strong>
          <small>Low-confidence assessments</small>
        </div>
      </div>
      <section className="panel">
        <div className="panel-heading queue-heading">
          <h1 className="queue-title">Action Queue</h1>
          {owners.data && (
            <OwnerSelect
              owners={owners.data}
              value={ownerId}
              onChange={(id) =>
                router.replace("/?owner_id=" + encodeURIComponent(id), {
                  scroll: false,
                })
              }
            />
          )}
          <label className="search-field">
            <span className="sr-only">Search companies or contacts</span>
            <Input
              value={search}
              onValueChange={setSearch}
              placeholder="Search companies or contacts…"
            />
          </label>
        </div>
        <div className="tab-bar" role="group" aria-label="Queue focus">
          {[
            ["all", "All actions"],
            ["signals", "Re-engage"],
            ["review", "Needs review"],
          ].map(([id, label]) => (
            <button
              type="button"
              key={id}
              aria-pressed={view === id}
              onClick={() => setView(id)}
            >
              {label}
            </button>
          ))}
        </div>
        {error ? (
          <ErrorState
            error={error}
            retry={owners.error ? owners.retry : queue.retry}
          />
        ) : owners.loading || queue.loading ? (
          <Loading />
        ) : visible.length ? (
          <ThreadTable
            threads={visible}
            owners={owners.data || []}
            asOf={asOf}
          />
        ) : (
          <Empty
            title={threads.length ? "No matching actions" : "No actions due"}
          >
            {threads.length
              ? "Try a different search or focus."
              : "You’re up to date. Explore the team pipeline for upcoming conversations."}
          </Empty>
        )}
        <div className="panel-footer">
          <span>{visible.length} actions in this view</span>
          <span>Simulation only. No real email is sent.</span>
        </div>
      </section>
    </>
  );
}

export default function QueuePage() {
  return (
    <Suspense fallback={<Loading />}>
      <Queue />
    </Suspense>
  );
}
