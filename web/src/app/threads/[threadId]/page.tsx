"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type {
  Draft,
  DraftReview,
  Owner,
  ThreadAssessment,
} from "../../../contracts.generated";
import {
  actionLabels,
  ApiError,
  ErrorState,
  Loading,
  meetingDispositionLabels,
  PageTitle,
  prettyDate,
  request,
  StatusPill,
  useResource,
} from "../../ui";

function threadApiUrl(
  threadId: string,
  resource: "" | "/draft" = "",
  ownerId?: string,
) {
  const query = new URLSearchParams();
  const useQuery = threadId.includes("/");
  const path = useQuery
    ? "/api/thread"
    : "/api/threads/" + encodeURIComponent(threadId);
  if (useQuery) query.set("thread_id", threadId);
  if (ownerId !== undefined) query.set("owner_id", ownerId);
  const qs = query.toString();
  return path + resource + (qs ? "?" + qs : "");
}

function DraftEditor({
  thread,
  onApproved,
}: {
  thread: ThreadAssessment;
  onApproved: () => void;
}) {
  const path = threadApiUrl(thread.thread_id, "/draft", thread.owner_id);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [body, setBody] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    request<Draft | null>(path, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) {
          setDraft(value);
          setBody(value?.body || "");
          setLoadError("");
        }
      })
      .catch((e: Error) => {
        if (
          !controller.signal.aborted &&
          !(e instanceof ApiError && e.status === 404)
        )
          setLoadError(e.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [path, thread.owner_id, version]);

  async function generate() {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const value = await request<Draft>(path, { method: "POST" });
      setDraft(value);
      setBody(value.body);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not generate draft.");
    } finally {
      setBusy(false);
    }
  }
  async function review(state: DraftReview["state"]) {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const value = await request<Draft>(
        threadApiUrl(thread.thread_id, "/draft"),
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            owner_id: thread.owner_id,
            state,
            body: state === "dismissed" && !body.trim() ? undefined : body,
          } satisfies DraftReview),
        },
      );
      setDraft(value);
      setBody(value.body);
      setSaved(state === "pending");
      if (state === "approved") onApproved();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save draft.");
    } finally {
      setBusy(false);
    }
  }
  const pending = !draft?.state || draft.state === "pending";
  const isNote = draft?.kind === "note";
  const isIntro = draft?.kind === "new_intro";
  const missingRecipient = isIntro && !draft?.to_email;
  return (
    <section className="panel draft-panel">
      <div className="panel-heading">
        <h2>Draft Review</h2>
      </div>
      <div className="draft-content">
        <p className="draft-intro">
          {isNote
            ? "Approval records your decision without sending an email."
            : "Email approvals record a simulated send, never a real email."}
        </p>
        {loading ? (
          <Loading />
        ) : loadError ? (
          <ErrorState
            error={loadError}
            retry={() => {
              setLoading(true);
              setVersion((n) => n + 1);
            }}
          />
        ) : draft ? (
          <>
            <div className="draft-envelope">
              {!isNote && (
                <>
                  <span>To</span>
                  <strong>
                    {isIntro
                      ? draft.to_email || "Referred contact email not matched"
                      : draft.to_email ||
                        thread.contact_email ||
                        "Contact not matched"}
                  </strong>
                </>
              )}
              <span>Subject</span>
              <strong>{draft.subject}</strong>
            </div>
            <label className="draft-body-label">
              <span>Draft body</span>
              <textarea
                aria-label="Draft body"
                value={body}
                readOnly={!pending}
                disabled={busy}
                onChange={(e) => {
                  setBody(e.target.value);
                  setSaved(false);
                }}
                rows={13}
              />
            </label>
            <div className="draft-state" role="status">
              {pending
                ? saved
                  ? "Edits saved"
                  : body !== draft.body
                    ? "Unsaved changes"
                    : "Pending your review"
                : draft.state === "approved"
                  ? isNote
                    ? "Approved · no email sent"
                    : "Approved · simulated send"
                  : "Dismissed"}
            </div>
            {pending ? (
              <div className="draft-actions">
                <button
                  type="button"
                  className="action-button primary-button"
                  disabled={busy || !body.trim() || missingRecipient}
                  onClick={() => void review("approved")}
                >
                  {busy
                    ? "Saving…"
                    : isNote
                      ? "Approve without sending"
                      : "Approve & simulate send"}
                </button>
                <button
                  type="button"
                  className="action-button"
                  disabled={busy || body === draft.body || !body.trim()}
                  onClick={() => void review("pending")}
                >
                  Save edits
                </button>
                <button
                  type="button"
                  className="action-button ghost-button"
                  disabled={busy}
                  onClick={() => void generate()}
                >
                  Regenerate draft
                </button>
                <button
                  type="button"
                  className="action-button ghost-button"
                  disabled={busy}
                  onClick={() => void review("dismissed")}
                >
                  Dismiss
                </button>
              </div>
            ) : (
              <p className="decision-note">
                {draft.state === "approved"
                  ? isNote
                    ? "Approval recorded. No email was sent."
                    : "Simulated send recorded. No real email was sent."
                  : "Dismissal recorded. No email was sent."}
                {draft.state === "approved" && isIntro && (
                  <>
                    {" "}
                    <Link
                      href={
                        "/threads/" +
                        encodeURIComponent("intro:" + thread.thread_id)
                      }
                    >
                      View new intro thread
                    </Link>
                  </>
                )}
              </p>
            )}
          </>
        ) : (
          <div className="generate-state">
            <span aria-hidden="true">✎</span>
            <h3>A thoughtful follow-up starts here.</h3>
            <p>
              Create a draft from the thread’s context, then edit and review it
              before recording your decision.
            </p>
            <button
              type="button"
              className="action-button primary-button"
              disabled={busy}
              onClick={() => void generate()}
            >
              {busy ? "Preparing draft…" : "Generate draft"}
            </button>
          </div>
        )}
        {error && (
          <p className="inline-error" role="alert">
            {error} Your changes are still here. Please try again.
          </p>
        )}
      </div>
      <div className="panel-footer">
        <span>Simulation only. No real email or CRM write-back.</span>
      </div>
    </section>
  );
}

function Review({ threadId }: { threadId: string }) {
  const thread = useResource<ThreadAssessment>(threadApiUrl(threadId));
  const owners = useResource<Owner[]>("/api/owners");
  if (thread.error)
    return <ErrorState error={thread.error} retry={thread.retry} />;
  if (!thread.data) return <Loading />;
  const t = thread.data;
  const extracted = t.extracted;
  const owner = owners.data?.find((o) => o.user_id === t.owner_id);
  return (
    <>
      <Link
        className="back-link"
        href={"/?owner_id=" + encodeURIComponent(t.owner_id)}
      >
        ← Back to my actions
      </Link>
      <PageTitle
        eyebrow="CONVERSATION WORKSPACE"
        title={t.company_name || t.company_domain || "Thread review"}
        aside={<StatusPill status={t.status} />}
      >
        {t.contact_email || "Unmatched contact"} · Reviewing as{" "}
        {owner?.name || t.owner_id}
      </PageTitle>
      {t.confidence === "low" && (
        <div className="notice warning">
          <p>
            <strong>This assessment needs your judgment.</strong> Confidence is
            low. Check the source evidence before acting.
          </p>
        </div>
      )}
      <div className="review-grid">
        <div className="evidence-column">
          <section className="next-action-card">
            <p className="eyebrow">RECOMMENDED NEXT MOVE</p>
            <div className="next-action-title">
              <h2>{actionLabels[t.next_action.action]}</h2>
              <span>Due {prettyDate(t.next_action.due_date)}</span>
            </div>
            <p>{t.next_action.reason}</p>
            <div className="source-links">
              {(t.evidence || []).map((e, i) => (
                <a key={e.source_id + i} href={"#evidence-" + i}>
                  {e.kind === "signal" ? "Signal" : "Message"} {i + 1} ↙
                </a>
              ))}
            </div>
          </section>
          {(t.meeting_disposition ||
            Object.values(extracted).some(Boolean)) && (
            <section className="panel extracted">
              <h2>What we picked up</h2>
              <dl>
                {t.meeting_disposition && (
                  <>
                    <dt>Booking status</dt>
                    <dd>{meetingDispositionLabels[t.meeting_disposition]}</dd>
                  </>
                )}
                {extracted.meeting && (
                  <>
                    <dt>Meeting</dt>
                    <dd>
                      {prettyDate(extracted.meeting)} ·{" "}
                      {extracted.meeting.slice(11, 16)} UTC
                    </dd>
                  </>
                )}
                {extracted.revisit_date && (
                  <>
                    <dt>Revisit</dt>
                    <dd>{prettyDate(extracted.revisit_date)}</dd>
                  </>
                )}
                {extracted.return_date && (
                  <>
                    <dt>Back in office</dt>
                    <dd>{prettyDate(extracted.return_date)}</dd>
                  </>
                )}
                {extracted.referred_contact && (
                  <>
                    <dt>Referred contact</dt>
                    <dd>
                      {extracted.referred_contact.name}
                      {extracted.referred_contact.email && (
                        <span> · {extracted.referred_contact.email}</span>
                      )}
                    </dd>
                  </>
                )}
                {extracted.reactivation_signal && (
                  <>
                    <dt>Reactivation signal</dt>
                    <dd>{extracted.reactivation_signal}</dd>
                  </>
                )}
              </dl>
            </section>
          )}
          <section className="panel evidence-panel">
            <div className="panel-heading">
              <div>
                <h2>Evidence</h2>
              </div>
            </div>
            {t.evidence?.length ? (
              t.evidence.map((e, i) => (
                <article
                  className="evidence-item"
                  id={"evidence-" + i}
                  key={e.source_id + i}
                >
                  <div className="evidence-meta">
                    <span>
                      {e.kind === "signal" ? "Market signal" : "Email message"}
                    </span>
                    <code>{e.source_id}</code>
                  </div>
                  <blockquote>{e.excerpt}</blockquote>
                </article>
              ))
            ) : (
              <div className="evidence-item">
                No source excerpts are available. Review manually before acting.
              </div>
            )}
          </section>
        </div>
        {t.next_action.action !== "review_match" && (
          <DraftEditor thread={t} onApproved={thread.retry} />
        )}
      </div>
    </>
  );
}

export default function ThreadPage({
  params,
}: {
  params: Promise<{ threadId: string }>;
}) {
  const [threadId, setThreadId] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    void params.then(({ threadId }) => {
      if (!active) return;
      try {
        setThreadId(decodeURIComponent(threadId));
      } catch {
        setThreadId(threadId);
      }
    });
    return () => {
      active = false;
    };
  }, [params]);
  return threadId ? <Review key={threadId} threadId={threadId} /> : <Loading />;
}
