import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "OpenFlow · Your AI Workspace",
  description: "Work with your models, set limits, and review your results.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
