"use client";

import { useEffect, useSyncExternalStore, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { setTheme, TooltipProvider, useTheme } from "@devin/ds-kit";
import { reloadPage } from "./browser-navigation";
import DemoSummary, {
  DemoSummaryProvider,
  mailboxSourceLabels,
  useDemoSummary,
} from "./demo-summary";

const links = [
  { href: "/", label: "My actions", icon: "↗" },
  { href: "/team", label: "Team pipeline", icon: "▦" },
  { href: "/conflicts", label: "Outreach overlaps", icon: "⇄" },
  { href: "/rules", label: "Timing rules", icon: "◷" },
];
const presentationEvent = "terracotta-presentation-change";
function subscribePresentation(callback: () => void) {
  window.addEventListener(presentationEvent, callback);
  return () => {
    window.removeEventListener(presentationEvent, callback);
  };
}
function readPresentation() {
  return document.documentElement.dataset.presentation === "true";
}
function savePresentation(enabled: boolean) {
  document.documentElement.dataset.presentation = String(enabled);
  try {
    localStorage.setItem("terracotta-presentation", enabled ? "1" : "0");
  } catch {
    // Presentation still works for this page when browser storage is blocked.
  }
  window.dispatchEvent(new Event(presentationEvent));
}
function Workspace({ children }: { children: ReactNode }) {
  const source = useDemoSummary().data?.source;
  const isDemo = source === "synthetic" || source === "sample";
  const theme = useTheme();
  useEffect(() => {
    if (theme !== "light") setTheme("light");
  }, [theme]);
  const path = usePathname();
  const presentation = useSyncExternalStore(
    subscribePresentation,
    readPresentation,
    () => false,
  );
  useEffect(() => {
    let enabled =
      new URLSearchParams(window.location.search).get("present") === "1";
    try {
      enabled ||= localStorage.getItem("terracotta-presentation") === "1";
    } catch {
      // Ignore unavailable persistence rather than breaking the workspace.
    }
    savePresentation(enabled);
  }, []);
  function togglePresentation() {
    savePresentation(!presentation);
  }
  return (
    <TooltipProvider>
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <aside className="sidebar">
        <Link href="/" className="brand">
          <span className="brand-mark" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          Terracotta<span className="brand-period">.</span>
        </Link>
        <div className="workspace-label">ORIGINATION WORKSPACE</div>
        <nav aria-label="Outreach views">
          {links.map((link) => (
            <Link
              href={link.href}
              key={link.href}
              aria-current={path === link.href ? "page" : undefined}
            >
              <span aria-hidden="true">{link.icon}</span>
              {link.label}
            </Link>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="workspace-owner">
            <span className="workspace-avatar">{isDemo ? "A" : "T"}</span>
            <div>
              <strong>
                {isDemo ? "Ashbrook Growth Capital" : "Terracotta"}
              </strong>
              <small>{isDemo ? "Origination team" : "Mailbox workspace"}</small>
            </div>
          </div>
        </div>
      </aside>
      <div className="app-content">
        <header className="topbar">
          <div>
            <span className="workspace-breadcrumb">Workspace</span>
            <span className="breadcrumb-slash">/</span>
            <strong>
              {links.find((l) => l.href === path)?.label ||
                "Conversation review"}
            </strong>
          </div>
          <div className="topbar-actions">
            <span className="demo-indicator">
              <span />
              {source && mailboxSourceLabels[source] + " · "}
              No email sending
            </span>
            <button
              type="button"
              className="presentation-toggle"
              aria-pressed={presentation}
              onClick={togglePresentation}
            >
              TV mode {presentation ? "on" : "off"}
            </button>
          </div>
        </header>
        <div className="dataset-bar">
          <DemoSummary />
        </div>
        {process.env.NEXT_PUBLIC_TERRACOTTA_DEMO === "1" && (
          <div className="sample-banner">
            <strong>Interactive sample</strong>
            <span>
              Illustrative scenarios · decisions saved in this browser only
            </span>
            <button
              type="button"
              onClick={() => {
                localStorage.removeItem("terracotta-demo-drafts");
                localStorage.removeItem("terracotta-demo-rules");
                localStorage.removeItem("terracotta-demo-sends");
                reloadPage();
              }}
            >
              Reset demo
            </button>
          </div>
        )}
        <main id="main-content" tabIndex={-1}>
          {children}
        </main>
        <footer className="app-footer">
          <span>Terracotta · Thoughtful outreach. Clear next steps.</span>
          <span>Made for the human behind the pipeline.</span>
        </footer>
      </div>
    </TooltipProvider>
  );
}

export default function Shell({ children }: { children: ReactNode }) {
  return (
    <DemoSummaryProvider>
      <Workspace>{children}</Workspace>
    </DemoSummaryProvider>
  );
}
