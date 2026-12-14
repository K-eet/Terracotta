"use client";

import { useState } from "react";
import { Input } from "@devin/ds-kit";
import type { Owner, ThreadAssessment } from "../../contracts.generated";
import { useDemoSummary } from "../demo-summary";
import {
  Empty,
  ErrorState,
  Loading,
  OwnerSelect,
  PageTitle,
  statusLabels,
  ThreadTable,
  useResource,
} from "../ui";

export default function TeamPage() {
  const asOf = useDemoSummary().data?.as_of;
  const owners = useResource<Owner[]>("/api/owners");
  const [owner, setOwner] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const query = new URLSearchParams();
  if (owner) query.set("owner_id", owner);
  if (status) query.set("status", status);
  const threads = useResource<ThreadAssessment[]>(
    "/api/threads" + (query.size ? "?" + query : ""),
  );
  const filtered = (threads.data || []).filter((t) =>
    [t.company_name, t.contact_email, t.company_domain]
      .join(" ")
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  return (
    <>
      <PageTitle eyebrow="ONE TEAM. ONE CLEAR PICTURE." title="Team pipeline">
        Every conversation in context. Find momentum, spot gaps, and coordinate
        your next move.
      </PageTitle>
      <div className="pipeline-summary">
        <div>
          <strong>{threads.data ? filtered.length : "—"}</strong>
          <span>conversations in view</span>
        </div>
        <div>
          <strong>
            {threads.data
              ? filtered.filter(
                  (t) =>
                    t.status === "live" || t.meeting_disposition === "upcoming",
                ).length
              : "—"}
          </strong>
          <span>active opportunities</span>
        </div>
        <div>
          <strong>
            {threads.data
              ? filtered.filter((t) => t.next_action.action === "re_engage")
                  .length
              : "—"}
          </strong>
          <span>re-engagement signals</span>
        </div>
      </div>
      <section className="panel">
        <div className="panel-heading">
          <div>
            <h2>All conversations</h2>
            <p>Mailbox evidence, not stale CRM stages.</p>
          </div>
          <label className="search-field">
            <span className="sr-only">Search pipeline</span>
            <Input
              value={search}
              onValueChange={setSearch}
              placeholder="Search the pipeline…"
            />
          </label>
        </div>
        <div className="filter-bar">
          <OwnerSelect
            all
            owners={owners.data || []}
            value={owner}
            onChange={setOwner}
          />
          <label className="field">
            <span>Status</span>
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses</option>
              {Object.entries(statusLabels).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <span className="filter-count">{filtered.length} conversations</span>
        </div>
        {owners.error || threads.error ? (
          <ErrorState
            error={owners.error || threads.error || ""}
            retry={owners.error ? owners.retry : threads.retry}
          />
        ) : owners.loading || threads.loading ? (
          <Loading />
        ) : filtered.length ? (
          <ThreadTable
            threads={filtered}
            owners={owners.data || []}
            asOf={asOf}
          />
        ) : (
          <Empty title="No matching conversations">
            Try another teammate, status or search.
          </Empty>
        )}
        <div className="panel-footer">
          <span>Company identities matched across mailbox and CRM</span>
          <span>Read-only pipeline</span>
        </div>
      </section>
    </>
  );
}
