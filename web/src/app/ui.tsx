"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Button } from "@devin/ds-kit";
import type { Owner, ThreadAssessment } from "../contracts.generated";
import { ApiError } from "./api-error";
import { demoRequest } from "./demo-api";
export { ApiError } from "./api-error";

export const statusLabels: Record<ThreadAssessment["status"], string> = {
  awaiting_reply: "Awaiting reply",
  live: "Live conversation",
  meeting_booked: "Meeting booked",
  not_now: "Not now",
  referred: "Referred",
  declined: "Declined",
  bounced_ooo: "Bounced / OOO",
};
export const meetingDispositionLabels = {
  upcoming: "Upcoming meeting",
  past: "Past meeting",
  cancelled: "Cancelled meeting",
  unknown: "Meeting date unknown",
};
export const actionLabels: Record<
  ThreadAssessment["next_action"]["action"],
  string
> = {
  follow_up: "Follow up",
  close_or_try_other_contact: "Try another contact",
  reply: "Reply",
  update_crm_stage: "Update CRM stage",
  review_cancellation: "Review cancellation",
  park_until: "Revisit later",
  re_engage: "Re-engage",
  add_contact_and_start_thread: "Contact referral",
  close_and_suppress: "Close & suppress",
  fix_address: "Fix email address",
  retry_after_return: "Retry after return",
  review_match: "Review match",
};
export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  if (process.env.NEXT_PUBLIC_TERRACOTTA_DEMO === "1") {
    return demoRequest(url, init) as Promise<T>;
  }
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = "The service is unavailable. Please try again.";
    try {
      const data = await response.json();
      if (typeof data.detail === "string") detail = data.detail;
    } catch {}
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}
export function useResource<T>(url: string | null) {
  const [state, setState] = useState<{
    url: string | null;
    data?: T;
    error?: string;
  }>({ url: null });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    request<T>(url, { signal: controller.signal }).then(
      (data) => {
        if (!controller.signal.aborted) setState({ url, data });
      },
      (error: Error) => {
        if (!controller.signal.aborted) setState({ url, error: error.message });
      },
    );
    return () => controller.abort();
  }, [url, version]);
  return {
    data: state.url === url ? state.data : undefined,
    error: state.url === url ? state.error : undefined,
    loading: !!url && (state.url !== url || (!state.data && !state.error)),
    retry: () => {
      setState({ url: null });
      setVersion((n) => n + 1);
    },
  };
}
export function initials(name: string) {
  return name
    .split(/[\s@]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((s) => s[0])
    .join("")
    .toUpperCase();
}
export function prettyDate(value: string) {
  const date = new Date(value.slice(0, 10) + "T12:00:00Z");
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      }).format(date);
}
export function StatusPill({ status }: { status: ThreadAssessment["status"] }) {
  return (
    <span className={"status-pill status-" + status}>
      <span aria-hidden="true" />
      {statusLabels[status]}
    </span>
  );
}
export function PageTitle({
  eyebrow,
  title,
  children,
  aside,
}: {
  eyebrow?: string;
  title: string;
  children?: React.ReactNode;
  aside?: React.ReactNode;
}) {
  return (
    <div className="page-heading">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1>{title}</h1>
        {children && <p className="subtitle">{children}</p>}
      </div>
      {aside}
    </div>
  );
}
export function Empty({
  title,
  children,
}: {
  title: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="empty-symbol" aria-hidden="true">
        ✓
      </span>
      <h2>{title}</h2>
      <p>{children}</p>
    </div>
  );
}
export function Loading() {
  return (
    <div className="loading-state" role="status">
      <span className="loading-dot" />
      Loading your outreach workspace…
    </div>
  );
}
export function ErrorState({
  error,
  retry,
}: {
  error: string;
  retry?: () => void;
}) {
  return (
    <div className="error-state" role="alert">
      <div>
        <strong>Could not load this view.</strong>
        <p>{error}</p>
      </div>
      {retry && (
        <Button variant="secondary" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  );
}
export function OwnerSelect({
  owners,
  value,
  onChange,
  all = false,
}: {
  owners: Owner[];
  value: string;
  onChange: (value: string) => void;
  all?: boolean;
}) {
  return (
    <label className="field">
      <span>{all ? "Owner" : "Reviewing as"}</span>
      <select
        aria-label="Owner"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {all && <option value="">All teammates</option>}
        {owners.map((o) => (
          <option key={o.user_id} value={o.user_id}>
            {o.name}
          </option>
        ))}
      </select>
    </label>
  );
}
export function ThreadTable({
  threads,
  owners,
  asOf,
}: {
  threads: ThreadAssessment[];
  owners: Owner[];
  asOf: string | undefined;
}) {
  return (
    <div className="table-scroll">
      <table className="thread-table">
        <thead>
          <tr>
            <th scope="col">Company / contact</th>
            <th scope="col">Status</th>
            <th scope="col">Next action</th>
            <th scope="col">Owner</th>
            <th scope="col">Due date</th>
            <th scope="col">
              <span className="sr-only">Review</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {threads.map((t) => {
            const owner = owners.find((o) => o.user_id === t.owner_id);
            const name =
              t.company_name ||
              t.company_domain ||
              t.contact_email ||
              "Unmatched company";
            const overdue = asOf !== undefined && t.next_action.due_date < asOf;
            const href = "/threads/" + encodeURIComponent(t.thread_id);
            return (
              <tr key={t.thread_id}>
                <td>
                  <Link className="company-link" href={href}>
                    {name}
                  </Link>
                  <div className="cell-secondary">
                    {t.contact_email ||
                      t.company_domain ||
                      "Contact not matched"}
                  </div>
                </td>
                <td>
                  <StatusPill status={t.status} />
                  {t.meeting_disposition && (
                    <div className="cell-secondary">
                      {meetingDispositionLabels[t.meeting_disposition]}
                    </div>
                  )}
                  {t.confidence === "low" && (
                    <div className="review-flag">Needs a human check</div>
                  )}
                </td>
                <td>
                  <strong
                    className={
                      t.next_action.action === "re_engage" ? "signal-text" : ""
                    }
                  >
                    {actionLabels[t.next_action.action]}
                  </strong>
                  <div className="cell-secondary reason">
                    {t.next_action.reason}
                  </div>
                </td>
                <td>
                  <span className="owner-cell">
                    <span className="avatar" aria-hidden="true">
                      {initials(owner?.name || t.owner_id)}
                    </span>
                    <span>{owner?.name || t.owner_id}</span>
                  </span>
                </td>
                <td>
                  <span className={overdue ? "overdue" : "due-date"}>
                    {overdue
                      ? "Overdue · "
                      : t.next_action.due_date === asOf
                        ? "Today · "
                        : ""}
                    {prettyDate(t.next_action.due_date)}
                  </span>
                </td>
                <td>
                  <Link
                    className="review-link"
                    aria-label={"Review " + name}
                    href={href}
                  >
                    Review <span aria-hidden="true">↗</span>
                  </Link>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
