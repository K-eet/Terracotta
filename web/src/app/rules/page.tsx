"use client";
import { useState } from "react";
import { Button } from "@devin/ds-kit";
import type { Rules } from "../../contracts.generated";
import { ErrorState, Loading, PageTitle, request, useResource } from "../ui";

const fields = [
  [
    "follow_up_working_days",
    "Follow-up interval",
    "Working days before following up on an unanswered message.",
    1,
    30,
  ],
  [
    "max_unanswered_touches",
    "Unanswered touch limit",
    "After this many touches, review another contact or close.",
    1,
    10,
  ],
  [
    "reply_working_days",
    "Reply window",
    "Working days to respond to a live conversation.",
    1,
    10,
  ],
  [
    "park_days",
    "Default revisit window",
    "Calendar days to park a prospect who says not now.",
    1,
    365,
  ],
  [
    "suppress_months",
    "Decline suppression",
    "Months to suppress outreach after a clear decline.",
    1,
    60,
  ],
  [
    "ooo_retry_working_days",
    "Out-of-office buffer",
    "Working days after their return before trying again.",
    1,
    10,
  ],
] as const;

function RuleEditor({ initial }: { initial: Rules }) {
  const [rules, setRules] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  return (
    <form
      className="panel rules-form"
      onSubmit={async (event) => {
        event.preventDefault();
        setBusy(true);
        setSaved(false);
        setError("");
        try {
          setRules(
            await request<Rules>("/api/rules", {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(rules),
            }),
          );
          setSaved(true);
        } catch (error) {
          setError((error as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="panel-heading">
        <div>
          <h2>Give every conversation room.</h2>
          <p>
            Set the cadence for your team. Recommendations remain yours to
            review.
          </p>
        </div>
      </div>
      <div className="rules-grid">
        {fields.map(([key, label, hint, min, max]) => (
          <div className="rule-field" key={key}>
            <label htmlFor={key}>{label}</label>
            <p id={key + "-hint"}>{hint}</p>
            <input
              id={key}
              aria-describedby={key + "-hint"}
              type="number"
              min={min}
              max={max}
              step="1"
              required
              disabled={busy}
              value={Number.isNaN(rules[key]) ? "" : rules[key]}
              onChange={(event) => {
                setSaved(false);
                setRules({ ...rules, [key]: event.target.valueAsNumber });
              }}
            />
          </div>
        ))}
      </div>
      <div className="calendar-note">
        <strong>Working-day calendar</strong>
        <p>
          Weekends and these bank holidays are excluded:{" "}
          {rules.bank_holidays?.join(", ") || "no additional holidays"}.
        </p>
        <small>
          Changes affect recommendations after the next assessment run.
        </small>
      </div>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {saved && (
        <p role="status" className="decision-note">
          Timing rules saved.
        </p>
      )}
      <div className="rules-footer">
        <p>No outreach is sent or scheduled automatically.</p>
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Saving…" : "Save timing rules"}
        </Button>
      </div>
    </form>
  );
}

export default function RulesPage() {
  const resource = useResource<Rules>("/api/rules");
  return (
    <>
      <PageTitle eyebrow="TEAM PREFERENCES" title="A thoughtful cadence.">
        Consistent timing, without losing the human touch.
      </PageTitle>
      {resource.error ? (
        <ErrorState error={resource.error} retry={resource.retry} />
      ) : resource.data ? (
        <RuleEditor initial={resource.data} />
      ) : (
        <Loading />
      )}
    </>
  );
}
