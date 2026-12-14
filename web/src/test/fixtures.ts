import type { ThreadAssessment } from "../contracts.generated";

export function makeThread(
  overrides: Partial<ThreadAssessment>,
): ThreadAssessment {
  return {
    thread_id: "thread-1",
    owner_id: "owner-1",
    company_id: null,
    company_name: null,
    company_domain: null,
    contact_email: null,
    status: "awaiting_reply",
    meeting_disposition: null,
    next_action: {
      action: "follow_up",
      due_date: "2026-12-10",
      reason: "No reply yet",
    },
    evidence: [],
    extracted: {
      meeting: null,
      revisit_date: null,
      return_date: null,
      referred_contact: null,
      reactivation_signal: null,
    },
    confidence: "high",
    ...overrides,
  };
}
