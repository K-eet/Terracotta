import type { ReactNode } from "react";
import type { Metadata } from "next";
import Shell from "./shell";
import "./styles.css";

export const metadata: Metadata = {
  title: "Terracotta · Outreach intelligence",
  description: "A clearer next move for every outreach conversation.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" style={{ colorScheme: "light" }}>
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
