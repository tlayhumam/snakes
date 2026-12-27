"use client";

/* Administration uses native navigation with the live renderer. */

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { Activity, ArrowUpRight, House, LayoutDashboard, ListChecks, LockKeyhole, LogOut, Mic, ShieldCheck, Users } from "lucide-react";
import { adminRequest, RequestError, requestMessage, type Account, type BalanceMode } from "@/lib/release-api";

const AdminModeContext = createContext<BalanceMode>("demo");

export function useAdminMode() { return useContext(AdminModeContext); }

const sections = [
  { href: "/admin", label: "نظرة عامة", icon: LayoutDashboard },
  { href: "/admin/users", label: "المستخدمون", icon: Users },
  { href: "/admin/transactions", label: "المعاملات", icon: ListChecks },
  { href: "/admin/voice", label: "الصوت", icon: Mic },
];

export function AdminPortal({ children }: { children: ReactNode }) {
  const pathname = usePathname() ?? "/admin";
  const [account, setAccount] = useState<Account | null | undefined>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState("");

  const logout = async () => {
    if (signingOut) return;
    setSigningOut(true);
    setLogoutError("");
    try {
      await adminRequest("/api/admin-auth/logout", { method: "POST" });
      window.location.replace("/admin-login");
    } catch (error) {
      setLogoutError(requestMessage(error));
      setSigningOut(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    adminRequest<Account>("/api/admin-auth/me", { signal: controller.signal }).then(current => {
      if (!controller.signal.aborted) setAccount(current);
    }).catch(error => {
      if (controller.signal.aborted) return;
      if (error instanceof RequestError && error.status === 401) setAccount(null);
      else setError(requestMessage(error));
    });
    return () => controller.abort();
  }, [retry]);

  if (account?.role !== "admin") return <main className="adm-shell adm-gate" dir="rtl">
    <section className="adm-card">
      <LockKeyhole aria-hidden="true" />
      <h1>لوحة الإدارة</h1>
      {error ? <>
        <p role="alert">{error}</p>
        <button type="button" className="adm-button adm-primary" onClick={() => { setError(""); setRetry(value => value + 1); }}>إعادة المحاولة</button>
      </> : account === undefined ? <p role="status">جارٍ التحقق من الحساب…</p>
        : account === null ? <>
          <p>سجّل الدخول باستخدام حساب الإدارة.</p>
          <a className="adm-button adm-primary" href={"/admin-login?" + new URLSearchParams({ next: pathname })}>تسجيل الدخول</a>
        </> : <>
          <p>هذه الصفحة متاحة لحسابات الإدارة.</p>
          <a className="adm-button" href="https://snakesgo.com">العودة إلى اللعبة</a>
        </>}
    </section>
  </main>;

  return <AdminModeContext value={account.mode ?? "demo"}><div className="adm-shell" dir="rtl">
    <aside className="adm-rail">
      <a href="/admin" className="adm-brand" aria-label="سنيكز، نظرة عامة">
        <span><Activity aria-hidden="true" /></span>
        <div><strong dir="ltr">SNICKZ</strong><small>لوحة الإدارة</small></div>
      </a>
      <nav className="adm-nav" aria-label="أقسام الإدارة">
        {sections.map(({ href, label, icon: Icon }) => <a key={href} href={href} aria-current={pathname === href ? "page" : undefined}>
          <Icon aria-hidden="true" /><span>{label}</span>
        </a>)}
      </nav>
      <a className="adm-return" href="https://snakesgo.com"><House aria-hidden="true" /><span>العودة إلى اللعبة</span><ArrowUpRight aria-hidden="true" /></a>
    </aside>
    <div className="adm-main">
      <header className="adm-top">
        <div className="adm-environment" title={account.mode === "live" ? "المحافظ والمعاملات الفعلية" : "رصيد اللعب والسحب تجريبيان"}>
          <span aria-hidden="true" />{account.mode === "live" ? "الوضع الفعلي" : "رصيد اللعب تجريبي"}
        </div>
        <div className="adm-session-actions">
          <div className="adm-identity" title={account.email ?? account.display_name}><ShieldCheck aria-hidden="true" /><bdi>{account.display_name}</bdi></div>
          <button type="button" className="adm-button" onClick={() => void logout()} disabled={signingOut}><LogOut aria-hidden="true" />{signingOut ? "جارٍ الخروج…" : "تسجيل الخروج"}</button>
        </div>
      </header>
      <main className="adm-content">{logoutError && <p className="adm-login-error" role="alert">{logoutError}</p>}{children}</main>
    </div>
  </div></AdminModeContext>;
}
