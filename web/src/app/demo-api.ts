import type {
  Draft,
  DraftReview,
  Owner,
  Rules,
  ThreadAssessment,
} from "../contracts.generated";
import { ApiError } from "./api-error";

// Deliberately illustrative, not classifier output. Enabled only with the public demo flag.
const owners: Owner[] = [
  {
    user_id: "U01",
    name: "Eleanor Whitcombe",
    email: "eleanor.whitcombe@ashbrookgc.com",
  },
  {
    user_id: "U02",
    name: "Marcus Adeyemi",
    email: "marcus.adeyemi@ashbrookgc.com",
  },
  {
    user_id: "U03",
    name: "Sofia Lindqvist",
    email: "sofia.lindqvist@ashbrookgc.com",
  },
];
const scenarios: [
  string,
  string,
  string,
  string,
  ThreadAssessment["status"],
  ThreadAssessment["next_action"]["action"],
  string,
  string,
][] = [
  [
    "Novia Pay",
    "noviapay.com",
    "Rosa Haddad",
    "rhaddad@noviapay.com",
    "not_now",
    "re_engage",
    "2026-12-13",
    "A fresh equity round creates a timely reason to reopen this conversation.",
  ],
  [
    "Birch Risk",
    "birchrisk.com",
    "Henrik Duarte",
    "henrik.duarte@birchrisk.com",
    "awaiting_reply",
    "follow_up",
    "2026-12-09",
    "Seven working days since your last outreach. A thoughtful nudge is due.",
  ],
  [
    "Vernio",
    "vernio.io",
    "Emeka Novak",
    "emeka@vernio.io",
    "live",
    "reply",
    "2026-12-10",
    "Emeka asked about flexible growth facilities. Keep the momentum going.",
  ],
  [
    "Rooken",
    "rooken.tech",
    "Finance team",
    "finance@rooken.tech",
    "referred",
    "add_contact_and_start_thread",
    "2026-12-13",
    "You were introduced to the finance lead. Start a new conversation.",
  ],
  [
    "Novia Pay",
    "noviapay.com",
    "Rosa Haddad",
    "rhaddad@noviapay.com",
    "meeting_booked",
    "update_crm_stage",
    "2026-12-13",
    "A meeting is confirmed. Coordinate with Eleanor before further outreach.",
  ],
  [
    "Birch Risk",
    "birchrisk.com",
    "Henrik Duarte",
    "henrik.duarte@birchrisk.com",
    "not_now",
    "park_until",
    "2027-02-15",
    "Henrik asked to reconnect in February. Give the conversation room.",
  ],
];
const threads: ThreadAssessment[] = scenarios.map(
  (
    [
      company_name,
      company_domain,
      contact,
      contact_email,
      status,
      action,
      due_date,
      reason,
    ],
    i,
  ) => ({
    thread_id: "sample-" + (i + 1),
    owner_id: i < 4 ? "U01" : i === 4 ? "U02" : "U03",
    company_id: "sample-company-" + company_domain,
    company_name,
    company_domain,
    contact_email,
    status,
    meeting_disposition: status === "meeting_booked" ? "upcoming" : null,
    next_action: { action, due_date, reason },
    confidence: i === 3 ? "low" : "high",
    extracted: {
      meeting: i === 4 ? "2026-12-15T10:00:00Z" : null,
      revisit_date: i === 5 ? "2027-02-15" : null,
      return_date: null,
      referred_contact:
        i === 3
          ? {
              name: "Alex Morgan",
              email: "alex@rooken.tech",
              title: "Finance lead",
            }
          : null,
      reactivation_signal:
        i === 0 ? "Illustrative funding signal · new equity round" : null,
    },
    evidence: [
      {
        kind: "message",
        source_id: "sample-message-" + (i + 1),
        excerpt:
          i === 0
            ? "Thanks Eleanor. The timing isn’t quite right while we work through our next equity raise. Happy to reconnect once that is behind us. — Rosa"
            : i === 2
              ? "Thanks for reaching out. Could you share how you structure a growth facility alongside an equity round? — " +
                contact
              : "Illustrative message from " + contact + ": " + reason,
      },
      ...(i === 0
        ? [
            {
              kind: "signal" as const,
              source_id: "sample-signal-1",
              excerpt:
                "Illustrative signal: Novia Pay completes a new equity round, following the original deferral.",
            },
          ]
        : []),
    ],
  }),
);
const defaults: Rules = {
  follow_up_working_days: 7,
  max_unanswered_touches: 3,
  reply_working_days: 2,
  park_days: 90,
  suppress_months: 12,
  ooo_retry_working_days: 1,
  bank_holidays: ["2026-12-25", "2026-12-28", "2027-01-01"],
};
function read<T>(key: string, fallback: T): T {
  try {
    return JSON.parse(localStorage.getItem(key) || "null") ?? fallback;
  } catch {
    return fallback;
  }
}
function followUpDate(rules: Rules) {
  const date = new Date("2026-12-13T12:00:00Z");
  let remaining = rules.follow_up_working_days;
  while (remaining > 0) {
    date.setUTCDate(date.getUTCDate() + 1);
    if (
      date.getUTCDay() !== 0 &&
      date.getUTCDay() !== 6 &&
      !rules.bank_holidays.includes(date.toISOString().slice(0, 10))
    )
      remaining--;
  }
  return date.toISOString().slice(0, 10);
}

function draftEnvelope(
  thread: ThreadAssessment,
): Pick<Draft, "kind" | "to_email" | "subject"> {
  const action = thread.next_action.action;
  if (action === "add_contact_and_start_thread")
    return {
      kind: "new_intro",
      to_email: thread.extracted.referred_contact?.email ?? null,
      subject: "Introduction: growth financing",
    };
  if (
    [
      "park_until",
      "close_and_suppress",
      "fix_address",
      "close_or_try_other_contact",
      "review_cancellation",
    ].includes(action)
  )
    return { kind: "note", to_email: null, subject: "Review note" };
  return {
    kind: "reply",
    to_email: thread.contact_email ?? null,
    subject: "Re: Exploring the next stage of growth",
  };
}

function applySend(
  thread: ThreadAssessment,
  sent: Draft,
  rules: Rules,
): ThreadAssessment {
  const keepStatus = thread.status === "meeting_booked";
  return {
    ...thread,
    status: keepStatus ? thread.status : "awaiting_reply",
    next_action: keepStatus
      ? thread.next_action
      : {
          action: "follow_up",
          due_date: followUpDate(rules),
          reason:
            "Simulated send recorded on 13 Dec. Follow up if no reply arrives.",
        },
    evidence: [
      ...thread.evidence,
      {
        kind: "message",
        source_id: "sample-simulated-send-" + sent.thread_id,
        excerpt: "SIMULATED OUTBOUND · No real email was sent.\n\n" + sent.body,
      },
    ],
  };
}

export async function demoRequest(
  raw: string,
  init?: RequestInit,
): Promise<unknown> {
  const url = new URL(raw, "http://demo.local");
  const method = init?.method || "GET";
  const path = url.pathname;
  const drafts = read<Record<string, Draft>>("terracotta-demo-drafts", {});
  const sends = read<Record<string, Draft>>("terracotta-demo-sends", {});
  const rules = read<Rules>("terracotta-demo-rules", defaults);
  for (const thread of threads) {
    const id = thread.thread_id;
    const stored = drafts[id];
    if (!stored) continue;
    const draft: Draft = stored.kind
      ? stored
      : stored.state === "approved"
        ? { ...stored, ...draftEnvelope(thread) }
        : { ...stored, kind: "reply", to_email: null };
    drafts[id] = draft;
    if (
      draft.state === "approved" &&
      !sends[id] &&
      (draft.kind === "reply" || (draft.kind === "new_intro" && draft.to_email))
    )
      sends[id] = draft;
  }
  const assessments = threads.flatMap((thread) => {
    const sent = sends[thread.thread_id];
    if (sent?.kind === "new_intro" && sent.to_email) {
      const id = "intro:" + thread.thread_id;
      const intro = applySend(
        {
          ...thread,
          thread_id: id,
          contact_email: sent.to_email,
          meeting_disposition: null,
          confidence: "high",
          extracted: {
            meeting: null,
            revisit_date: null,
            return_date: null,
            referred_contact: null,
            reactivation_signal: null,
          },
          evidence: [],
        },
        sent,
        rules,
      );
      return [thread, sends[id] ? applySend(intro, sends[id], rules) : intro];
    }
    return [sent?.kind === "reply" ? applySend(thread, sent, rules) : thread];
  });
  if (path === "/api/demo")
    return {
      source: "sample",
      as_of: "2026-12-13",
      thread_count: threads.length,
      owner_count: owners.length,
    };
  if (path === "/api/owners") return owners;
  if (path === "/api/conflicts")
    return [
      {
        company_name: "Novia Pay",
        company_domain: "noviapay.com",
        owner_ids: ["U01", "U02"],
        thread_ids: ["sample-1", "sample-5"],
      },
      {
        company_name: "Birch Risk",
        company_domain: "birchrisk.com",
        owner_ids: ["U01", "U03"],
        thread_ids: ["sample-2", "sample-6"],
      },
    ];
  if (path === "/api/rules") {
    if (method === "PUT")
      localStorage.setItem("terracotta-demo-rules", String(init?.body));
    return read("terracotta-demo-rules", defaults);
  }
  if (path.startsWith("/api/queue/"))
    return assessments.filter(
      (t) =>
        t.owner_id === decodeURIComponent(path.split("/").at(-1)!) &&
        t.next_action.due_date <= "2026-12-13",
    );
  if (path === "/api/threads")
    return assessments.filter(
      (t) =>
        (!url.searchParams.get("owner_id") ||
          t.owner_id === url.searchParams.get("owner_id")) &&
        (!url.searchParams.get("status") ||
          t.status === url.searchParams.get("status")),
    );
  const id =
    path === "/api/thread" || path === "/api/thread/draft"
      ? (url.searchParams.get("thread_id") ?? "")
      : decodeURIComponent(path.split("/")[3] || "");
  const thread = assessments.find((t) => t.thread_id === id);
  if (!thread)
    throw new ApiError(404, "This sample conversation does not exist.");
  if (!path.endsWith("/draft")) return thread;
  if (method === "GET") return drafts[id] || null;
  if (method === "POST") {
    const envelope = draftEnvelope(thread);
    drafts[id] = {
      thread_id: id,
      owner_id: thread.owner_id,
      state: "pending",
      ...envelope,
      body:
        envelope.kind === "note"
          ? "No outbound follow-up proposed. " + thread.next_action.reason
          : "Hi " +
            (thread.next_action.action === "add_contact_and_start_thread"
              ? thread.extracted.referred_contact?.name || "there"
              : thread.contact_email?.startsWith("rhaddad")
                ? "Rosa"
                : "there") +
            ",\n\n" +
            (thread.next_action.action === "add_contact_and_start_thread"
              ? "Your finance team referred me to you as the right person to speak with about growth financing. I’m Eleanor at Ashbrook Growth Capital."
              : thread.next_action.action === "re_engage"
                ? "Congratulations on the new equity round. When we last spoke, you mentioned revisiting growth financing once the raise was complete."
                : "I wanted to pick up our conversation about growth financing.") +
            "\n\nWould it be useful to compare notes on how a growth facility could support your next phase of expansion alongside the equity? Happy to find a time that works for you.\n\nBest,\n" +
            owners.find((o) => o.user_id === thread.owner_id)?.name,
    };
  }
  if (method === "PATCH") {
    if (!drafts[id]) throw new ApiError(404, "Generate a draft first.");
    const review = JSON.parse(String(init?.body)) as DraftReview;
    const stored = drafts[id];
    const body = review.body ?? stored.body;
    if (stored.state !== "pending") {
      if (review.state === stored.state && body === stored.body) return stored;
      throw new ApiError(
        409,
        stored.state === "dismissed"
          ? "Draft already dismissed"
          : "Draft already sent",
      );
    }
    if (review.state === "approved") {
      const expected = draftEnvelope(thread);
      if (
        stored.kind !== expected.kind ||
        (expected.kind === "new_intro" && stored.to_email !== expected.to_email)
      )
        throw new ApiError(
          422,
          "Draft no longer matches current thread action; regenerate before approving",
        );
    }
    if ((review.body != null || review.state === "approved") && !body.trim())
      throw new ApiError(422, "Draft body must not be blank");
    const draft: Draft = {
      ...stored,
      state: review.state,
      body,
    };
    if (draft.state === "approved" && draft.kind !== "note") {
      if (draft.kind === "new_intro" && !draft.to_email)
        throw new ApiError(422, "Referred contact email not matched");
      const sent = sends[id];
      if (
        draft.kind === "new_intro" &&
        sent?.kind === "new_intro" &&
        draft.to_email?.toLowerCase() === sent.to_email?.toLowerCase()
      ) {
        if (draft.subject !== sent.subject || draft.body !== sent.body)
          throw new ApiError(409, "Draft already sent");
      } else {
        sends[id] = draft;
      }
    }
    drafts[id] = draft;
  }
  localStorage.setItem("terracotta-demo-sends", JSON.stringify(sends));
  localStorage.setItem("terracotta-demo-drafts", JSON.stringify(drafts));
  return drafts[id];
}
