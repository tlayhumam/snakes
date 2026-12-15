"use client";

/* Administration uses native navigation with the live renderer. */

import { ArrowUpRight, LockKeyhole, LogIn, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { safeAdminNext } from "@/lib/admin-navigation";
import { adminRequest, RequestError, requestMessage, type Account } from "@/lib/release-api";

type AdminIdentity = Pick<Account, "id" | "display_name" | "email" | "role">;

export function AdminLogin() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [checking, setChecking] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const destination = useRef("/admin");
  const submitting = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    destination.current = safeAdminNext(new URLSearchParams(window.location.search).get("next"));
    adminRequest<AdminIdentity>("/api/admin-auth/me", { signal: controller.signal }).then(account => {
      if (controller.signal.aborted) return;
      if (account.role === "admin") window.location.replace(destination.current);
      else setError("هذا الحساب لا يملك صلاحية الإدارة.");
    }).catch(error => {
      if (!controller.signal.aborted && !(error instanceof RequestError && error.status === 401)) {
        setError(requestMessage(error));
      }
    }).finally(() => { if (!controller.signal.aborted) setChecking(false); });
    return () => controller.abort();
  }, []);

  const login = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (checking || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      const account = await adminRequest<AdminIdentity>("/api/admin-auth/login", {
        method: "POST", body: JSON.stringify({ email: email.trim(), password }),
      });
      if (account.role !== "admin") {
        await adminRequest("/api/admin-auth/logout", { method: "POST" }).catch(() => undefined);
        setError("هذا الحساب لا يملك صلاحية الإدارة.");
        return;
      }
      const session = await adminRequest<AdminIdentity>("/api/admin-auth/me");
      if (session.role !== "admin") throw new RequestError(403, "تعذّر تأكيد صلاحية الإدارة.");
      window.location.replace(destination.current);
    } catch (error) {
      setError(requestMessage(error));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };

  return <main className="adm-shell adm-gate adm-login" dir="rtl">
    <section className="adm-card" aria-labelledby="admin-login-title">
      <div className="adm-login-mark" aria-hidden="true"><ShieldCheck /></div>
      <div className="adm-login-heading"><span dir="ltr">SNICKZ ADMIN</span><h1 id="admin-login-title">تسجيل دخول الإدارة</h1><p>أدخل بيانات حساب الإدارة للوصول إلى لوحة التحكم.</p></div>
      <form className="adm-login-form" onSubmit={login} aria-busy={checking || busy}>
        <label className="adm-login-field" htmlFor="admin-email">البريد الإلكتروني
          <input id="admin-email" name="email" type="email" inputMode="email" dir="ltr" autoComplete="username" maxLength={254}
            required value={email} onChange={event => setEmail(event.target.value)} disabled={checking || busy} />
        </label>
        <label className="adm-login-field" htmlFor="admin-password">كلمة المرور
          <input id="admin-password" name="password" type="password" dir="ltr" autoComplete="current-password" maxLength={128}
            required value={password} onChange={event => setPassword(event.target.value)} disabled={checking || busy} />
        </label>
        {error && <p className="adm-login-error" role="alert">{error}</p>}
        <button type="submit" className="adm-button adm-primary" disabled={checking || busy}>
          <LogIn aria-hidden="true" />{checking ? "جارٍ التحقق من الجلسة…" : busy ? "جارٍ تسجيل الدخول…" : "تسجيل الدخول"}
        </button>
      </form>
      <div className="adm-login-footer"><span><LockKeyhole aria-hidden="true" />حسابات الإدارة فقط</span><a href="https://snakesgo.com">فتح اللعبة<ArrowUpRight aria-hidden="true" /></a></div>
    </section>
  </main>;
}
