import type { Metadata } from "next";
import { AdminLogin } from "@/components/release-admin-login";
import "../release-admin.css";

export const metadata: Metadata = {
  title: "تسجيل دخول الإدارة | SNICKZ",
  description: "تسجيل دخول لوحة إدارة سنيكز.",
  robots: { index: false, follow: false },
  manifest: null,
  appleWebApp: { capable: false },
};

export default function Page() { return <AdminLogin />; }
