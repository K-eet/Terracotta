"use client";

import Link from "next/link";
import type { Conflict, Owner } from "../../contracts.generated";
import {
  Empty,
  ErrorState,
  initials,
  Loading,
  PageTitle,
  useResource,
} from "../ui";

export default function ConflictsPage() {
  const conflicts = useResource<Conflict[]>("/api/conflicts");
  const owners = useResource<Owner[]>("/api/owners");
  return (
    <>
      <PageTitle
        eyebrow="COORDINATE BEFORE YOU CONNECT"
        title="Outreach overlaps"
      >
        One company, more than one teammate. A little context prevents a crossed
        wire.
      </PageTitle>
      <div className="notice">
        <span aria-hidden="true">↔</span>
        <p>
          <strong>Better together, not twice.</strong> Review the conversations
          below and agree an owner before your next outreach. Nothing is
          reassigned automatically.
        </p>
      </div>
      {conflicts.error || owners.error ? (
        <ErrorState
          error={conflicts.error || owners.error || ""}
          retry={conflicts.error ? conflicts.retry : owners.retry}
        />
      ) : conflicts.loading || owners.loading ? (
        <Loading />
      ) : conflicts.data?.length ? (
        <>
          <div className="section-label">
            {conflicts.data.length} companies with overlapping outreach
          </div>
          <div className="conflict-grid">
            {conflicts.data.map((c) => (
              <article className="panel conflict-card" key={c.company_domain}>
                <div className="conflict-company">
                  <span className="company-monogram" aria-hidden="true">
                    {initials(c.company_name)}
                  </span>
                  <div>
                    <h2>{c.company_name}</h2>
                    <p>{c.company_domain}</p>
                  </div>
                  <span className="overlap-label">
                    {c.owner_ids.length} owners
                  </span>
                </div>
                <div className="conflict-owners">
                  {c.owner_ids.map((id) => (
                    <div className="owner-cell" key={id}>
                      <span className="avatar" aria-hidden="true">
                        {initials(
                          owners.data?.find((o) => o.user_id === id)?.name ||
                            id,
                        )}
                      </span>
                      <span>
                        {owners.data?.find((o) => o.user_id === id)?.name || id}
                      </span>
                    </div>
                  ))}
                </div>
                <div className="conflict-threads">
                  <h3>Compare the conversations</h3>
                  {c.thread_ids.map((id, i) => (
                    <Link key={id} href={"/threads/" + encodeURIComponent(id)}>
                      Review conversation {i + 1}
                      <span aria-hidden="true">↗</span>
                    </Link>
                  ))}
                </div>
              </article>
            ))}
          </div>
        </>
      ) : (
        <Empty title="No outreach overlaps">
          Each company is currently being contacted by one teammate.
        </Empty>
      )}
    </>
  );
}
