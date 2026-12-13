import type { ReactNode } from "react";
import Link from "next/link";
import DemoSummary from "./demo-summary";

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header>
          <strong>Terracotta</strong>
          <nav aria-label="Outreach views">
            <ul>
              <li>
                <Link href="/">My actions</Link>
              </li>
              <li>
                <Link href="/team">Team pipeline</Link>
              </li>
              <li>
                <Link href="/conflicts">Conflicts</Link>
              </li>
              <li>
                <Link href="/rules">Timing rules</Link>
              </li>
            </ul>
          </nav>
        </header>
        <DemoSummary />
        <main>{children}</main>
      </body>
    </html>
  );
}
