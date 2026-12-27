import type { Metadata } from "next";
import { AdminPortal } from "@/components/release-admin";
import "../release-admin.css";
import "../release-admin-activity.css";
import "../release-admin-voice.css";

export const metadata: Metadata = {
  title: "لوحة الإدارة | SNICKZ",
  robots: { index: false, follow: false },
  manifest: null,
  appleWebApp: { capable: false },
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return <AdminPortal>{children}</AdminPortal>;
}
