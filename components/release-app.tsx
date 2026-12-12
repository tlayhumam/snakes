"use client";

import { useCallback, useEffect, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import dynamic from "next/dynamic";
import NextImage from "next/image";
import { useRouter } from "next/navigation";
import { ArrowRight, Bell, Crown, Gem, Gift, Globe, Maximize, RotateCw, Settings, Shield, Skull, Star, Store, Trophy, UserRound, Users, Vibrate, Volume2, Music2 } from "lucide-react";
import { dollars, money, releaseRequest, releaseTiers, RequestError, requestMessage, type Account } from "@/lib/release-api";
import { arenaSound, readAudioPreferences, saveAudioPreferences, setArenaMusic, unlockArenaAudio } from "@/lib/release-audio";
import { ReleaseExtra, type ExtraView } from "./release-extras";
import { isCrashVibrationEnabled, saveCrashVibration } from "@/lib/crash-vibration";

const Arena = dynamic(() => import("./release-arena").then(module => module.ReleaseArena), { loading: () => <Status>جارٍ تجهيز الساحة…</Status> });
const ReleaseWallet = dynamic(() => import("./release-funds").then(module => module.ReleaseWallet), { loading: () => <Status>جارٍ تحميل المحفظة…</Status> });
const ReleaseAdmin = dynamic(() => import("./release-funds").then(module => module.ReleaseAdmin), { loading: () => <Status>جارٍ تحميل لوحة الإدارة…</Status> });
const extras = new Set(["/leaderboard", "/referrals", "/store", "/roulette", "/snake", "/vs-plus"]);
function isExtraView(view: View): view is ExtraView { return Object.hasOwn(extraTitles, view); }
const validDestinations = new Set(["/", "/profile", "/settings", "/wallet", "/game", "/admin", ...extras]);
const demoNotice = "رصيد تجريبي — بلا قيمة نقدية";
type View = "lobby" | "profile" | "settings" | "wallet" | "game" | "admin" | "register" | "login" | "leaderboard" | ExtraView;
type TierStatus = { cents: number; enabled: boolean; eligible: boolean };

const extraTitles: Record<ExtraView, string> = { store: "متجر المزايا", roulette: "عجلة المكافآت", referrals: "الإحالات", snake: "تصميم الثعبان", "vs-plus": "تحديات +VS" };

function subscribeToLocation(callback: () => void) {
  window.addEventListener("popstate", callback);
  return () => window.removeEventListener("popstate", callback);
}

function safeNext(value: string | null) {
  if (!value || !value.startsWith("/") || value.startsWith("//")) return "/";
  try {
    const url = new URL(value, window.location.origin);
    return url.origin === window.location.origin && validDestinations.has(url.pathname) ? url.pathname + url.search : "/";
  } catch { return "/"; }
}

function Status({ children }: { children: ReactNode }) {
  return <div className="release-status" role="status">{children}</div>;
}

function StudioIntro({ onDone }: { onDone: () => void }) {
  const [phase, setPhase] = useState<"studio" | "loading">("studio");
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    try { if (sessionStorage.getItem("snickz-intro-v1")) { onDone(); return; } } catch {}
    let active = true;
    let animation = 0;
    const preload = (src: string) => {
      const image = new Image();
      image.src = src;
      return image.decode();
    };
    const studioReady = preload("/sukkara-studio.webp").catch(() => undefined);
    const assets = Promise.allSettled([preload("/snickz-hero.webp"), preload("/snickz-stadium.webp"), import("./release-arena")]);
    let assetsReady = false;
    void assets.then(() => { assetsReady = true; });
    let started: number | undefined;
    let logoVisibleAt: number | undefined;
    let loadingAt: number | undefined;
    let logoReady = false;
    void studioReady.then(() => { logoReady = true; });
    const tick = (time: number) => {
      started ??= time;
      if (logoReady) logoVisibleAt ??= time;
      if (loadingAt === undefined && ((logoVisibleAt !== undefined && time - logoVisibleAt >= 2000) || time - started >= 6000)) {
        loadingAt = time;
        setPhase("loading");
      }
      if (loadingAt !== undefined) {
        const elapsed = time - loadingAt;
        const done = elapsed >= 1000 && (assetsReady || elapsed >= 8000);
        setProgress(done ? 100 : Math.min(94, elapsed / 10));
        if (done) {
          try { sessionStorage.setItem("snickz-intro-v1", "1"); } catch {}
          if (active) onDone();
          return;
        }
      }
      if (active) animation = requestAnimationFrame(tick);
    };
    animation = requestAnimationFrame(tick);
    return () => { active = false; cancelAnimationFrame(animation); };
  }, [onDone]);
  return phase === "studio"
    ? <div className="release-studio"><NextImage src="/sukkara-studio.webp" width={1000} height={669} alt="Sukkara Studio" fetchPriority="high" unoptimized /></div>
    : <div className="release-loading">
      <Brand />
      <div className="release-loading-meter">
        <p>جارٍ تحميل اللعبة…</p>
        <div className="release-progress" role="progressbar" aria-label="تحميل اللعبة" aria-valuenow={Math.floor(progress)}><span style={{ width: progress + "%" }} /></div>
      </div>
    </div>;
}

function Brand() {
  return <div className="release-brand" aria-label="SNICKZ"><Crown aria-hidden="true" /><strong dir="ltr">SNICKZ</strong></div>;
}

function PlayerAvatar({ name, large = false }: { name: string; large?: boolean }) {
  return <span aria-hidden="true" className={large ? "release-avatar release-avatar-large" : "release-avatar"}>
    <Shield /><span>{Array.from(name.trim())[0]?.toUpperCase() || <UserRound />}</span>
  </span>;
}

function Panel({ children, title, icon, onHome, action }: { children: ReactNode; title: string; icon: ReactNode; onHome: () => void; action?: ReactNode }) {
  return <section className="release-panel">
    <header className="release-panel-header">
      <button className="release-icon-button" aria-label="العودة إلى الرئيسية" onClick={onHome}><ArrowRight /></button>
      <h1>{icon}{title}</h1>
      {action ?? <span className="release-icon-spacer" />}
    </header>
    {children}
  </section>;
}

function Lobby({ account, onOpen }: { account: Account | null; onOpen: (href: string) => void }) {
  const [selection, setSelection] = useState(1);
  const [status, setStatus] = useState<TierStatus[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!account) return;
    const controller = new AbortController();
    releaseRequest<{ tiers: TierStatus[] }>("/api/lobby", { signal: controller.signal }).then(result => setStatus(result.tiers)).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [account]);
  const choose = (tier: number) => {
    if (!account) { onOpen("/game?tier=" + (tier / 100).toFixed(2)); return; }
    setSelection(tier);
    setNotice("");
    arenaSound("tap");
  };
  const play = () => {
    if (account) {
      const item = status?.find(tier => tier.cents === selection);
      if (failed || !status) { setNotice("تعذّر تحميل الفئات. حاول تحديث الصفحة."); return; }
      if (!item?.enabled) { setNotice("هذه الفئة غير متاحة حالياً."); return; }
      if (!item.eligible) { setNotice("تحتاج إلى شحن الرصيد التجريبي لفتح هذه الفئة."); return; }
    }
    onOpen("/game?tier=" + (selection / 100).toFixed(2));
  };
  return <section className="release-lobby" aria-label="الرئيسية">
    <header className="release-lobby-header" dir="ltr">
      <button className="release-player-chip" onClick={() => onOpen("/profile")} aria-label="الملف الشخصي">
        <PlayerAvatar name={account?.display_name || ""} />
        <span dir="auto"><b>{account?.display_name || "الملف الشخصي"}</b><small>{account?.snk_id || "إنشاء حساب"}</small></span>
      </button>
      <div className="release-balances">
        <button title="المحفظة" className="release-balance-chip" onClick={() => onOpen("/wallet")}><span className="release-coin" aria-hidden="true">$</span><strong>{account ? money(account.wallet.balance_micros) : "—"}</strong><b>+</b></button>
        <button title="رصيد SNK" className="release-balance-chip release-gem-chip" onClick={() => onOpen("/wallet")}><Gem /><strong>{account ? (account.wallet.snk_coin_micros / 1e6).toFixed(2) : "—"}</strong><b>+</b></button>
      </div>
      <div className="release-header-actions">
        <button className="release-icon-button" aria-label="المكافآت" onClick={() => onOpen("/roulette")}><Gift /></button>
        <button className="release-icon-button" aria-label="الإحالات" onClick={() => onOpen("/referrals")}><Users /></button>
        <button className="release-icon-button" aria-label="الإعدادات" onClick={() => onOpen("/settings")}><Settings /></button>
      </div>
    </header>
    <div className="release-lobby-logo"><Brand /></div>
    <div className="release-lobby-body" dir="ltr">
      <nav className="release-lobby-nav" aria-label="أقسام اللعبة">
        <button onClick={() => onOpen("/leaderboard")}><Trophy />المتصدرون</button>
        <button onClick={() => onOpen("/profile")}><Star />الإنجازات</button>
        <button onClick={() => onOpen("/store")}><Store />المتجر</button>
      </nav>
      <div className="release-tier-area" dir="rtl">
        <div className="release-tiers" dir="ltr" role="group" aria-label="فئات الجولات">
          {releaseTiers.map(tier => <button key={tier.cents} aria-pressed={selection === tier.cents} className="release-tier" onClick={() => choose(tier.cents)}>
            <Crown aria-hidden="true" />
            <strong>{dollars(tier.cents)}</strong><small>{tier.title}</small>
            <span className="release-coin-stack" aria-hidden="true"><i /><i /><i /></span>
          </button>)}
        </div>
        <button className="release-gold-button release-play" onClick={play}>دخول الجولة <span aria-hidden="true">❯❯</span></button>
        <p className="release-lobby-note" role="status">{notice || demoNotice}</p>
      </div>
    </div>
  </section>;
}

function Auth({ register, next, gated, referral, onOpen }: { register: boolean; next: string; gated: boolean; referral: string | null; onOpen: (path: string) => void }) {
  const [contact, setContact] = useState<"email" | "phone">("email");
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const identity = String(data.get("identity") || "").trim();
    const displayName = String(data.get("display_name") || "").trim();
    if (register && displayName.length < 2) { setNotice("أدخل اسمك الكامل."); return; }
    setPending(true);
    setNotice("");
    try {
      await releaseRequest(register ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify(register
          ? { display_name: displayName, [contact]: identity, password: data.get("password"), referral_code: referral || undefined }
          : { identifier: identity, password: data.get("password") }),
      });
      window.location.replace(next);
    } catch (error) {
      setNotice(requestMessage(error));
      setPending(false);
    }
  };
  return <Panel title={register ? "إنشاء حساب" : "تسجيل الدخول"} icon={<UserRound />} onHome={() => onOpen("/")}>
    <div className="release-auth-body">
      {gated && <p className="release-inline-notice">أنشئ حساباً أو سجّل الدخول للمتابعة.</p>}
      <form className="release-auth-form" onSubmit={submit}>
        {register && <label>الاسم الكامل<input name="display_name" autoComplete="name" minLength={2} maxLength={60} required /></label>}
        {register && <div className="release-contact-select" role="group" aria-label="طريقة إنشاء الحساب">
          <button type="button" aria-pressed={contact === "email"} onClick={() => setContact("email")}>البريد الإلكتروني</button>
          <button type="button" aria-pressed={contact === "phone"} onClick={() => setContact("phone")}>رقم الهاتف</button>
        </div>}
        <label>{register ? contact === "email" ? "البريد الإلكتروني" : "رقم الهاتف مع رمز الدولة" : "البريد الإلكتروني أو رقم الهاتف"}
          <input key={contact} name="identity" type={register ? contact === "email" ? "email" : "tel" : "text"} dir="ltr" autoComplete={register ? contact === "email" ? "email" : "tel" : "username"} maxLength={254} required />
        </label>
        <label>كلمة المرور<input name="password" dir="ltr" type="password" autoComplete={register ? "new-password" : "current-password"} minLength={register ? 8 : 1} maxLength={128} required /></label>
        {notice && <p role="alert" className="release-inline-notice">{notice}</p>}
        <button className="release-gold-button" disabled={pending}>{pending ? "جارٍ الإرسال…" : register ? "إنشاء الحساب" : "دخول"}</button>
      </form>
      <button className="release-text-button" onClick={() => onOpen((register ? "/login" : "/register") + "?" + new URLSearchParams({ next, ...(gated ? { required: "1" } : {}), ...(referral ? { ref: referral } : {}) }))}>
        {register ? "لديّ حساب" : "إنشاء حساب جديد"}
      </button>
    </div>
  </Panel>;
}

type ProfileData = Account & { stats: { rounds_played: number; kills: number; earnings_micros: number } };

function PlayerProfile({ account, onOpen }: { account: Account; onOpen: (href: string) => void }) {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<ProfileData>("/api/profile", { signal: controller.signal }).then(setProfile).catch(error => {
      if (!controller.signal.aborted) setError(requestMessage(error));
    });
    return () => controller.abort();
  }, []);
  return <Panel title="ملفي الشخصي" icon={<UserRound />} onHome={() => onOpen("/")} action={<button className="release-icon-button" aria-label="الإعدادات" onClick={() => onOpen("/settings")}><Settings /></button>}>
    <div className="release-profile-body">
      <div className="release-profile-id"><PlayerAvatar large name={account.display_name} /><div><h2>{account.display_name}</h2><code dir="ltr">{account.snk_id}</code><p dir="auto">{account.email || account.phone}</p></div></div>
      <div className="release-stat-strip">
        <div><Skull /><span>الإقصاءات</span><b>{profile?.stats.kills ?? "—"}</b></div>
        <div><Trophy /><span>أرباح الجولات التجريبية</span><b dir="ltr">{profile ? money(profile.stats.earnings_micros) : "—"}</b></div>
        <div><Star /><span>الجولات</span><b>{profile?.stats.rounds_played ?? "—"}</b></div>
      </div>
      {error && <p role="alert" className="release-inline-notice">{error}</p>}
      <div className="release-achievements"><h3>إنجازاتي</h3><span><Crown /><Shield /><Gem /><Star /></span><small>قريباً</small></div>
      <button className="release-text-button" onClick={() => onOpen("/snake")}>تصميم الثعبان</button>
      {account.role === "admin" && <button className="release-text-button" onClick={() => onOpen("/admin")}>لوحة الإدارة</button>}
    </div>
  </Panel>;
}

function Preferences({ onOpen }: { onOpen: (path: string) => void }) {
  const [preferences, setPreferences] = useState(readAudioPreferences);
  const [vibration, setVibration] = useState(isCrashVibrationEnabled);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const toggle = (key: keyof typeof preferences) => {
    const next = { ...preferences, [key]: !preferences[key] };
    setPreferences(next);
    saveAudioPreferences(next);
  };
  const logout = async () => {
    setPending(true);
    setError("");
    try {
      await releaseRequest("/api/auth/logout", { method: "POST" });
      window.location.replace("/");
    } catch (error) {
      setError(requestMessage(error));
      setPending(false);
    }
  };
  return <Panel title="الإعدادات" icon={<Settings />} onHome={() => onOpen("/")}>
    <div className="release-settings-body">
      {([{ key: "sound", title: "المؤثرات الصوتية", icon: <Volume2 /> }, { key: "music", title: "الموسيقى الخلفية", icon: <Music2 /> }, { key: "notifications", title: "إشعارات اللعبة", icon: <Bell /> }] as const).map(item =>
        <button key={item.key} className="release-toggle-row" role="switch" aria-checked={preferences[item.key]} onClick={() => toggle(item.key)}>{item.icon}<span>{item.title}</span><i /></button>
      )}
      <button className="release-toggle-row" role="switch" aria-checked={vibration} onClick={() => { saveCrashVibration(!vibration); setVibration(!vibration); }}><Vibrate /><span>الاهتزاز عند الاصطدام</span><i /></button>
      <div className="release-toggle-row"><Globe /><span>اللغة</span><b>العربية</b></div>
      {error && <p role="alert" className="release-inline-notice">{error}</p>}
      <button className="release-text-button" type="button" disabled={pending} onClick={() => void logout()}>تسجيل الخروج</button>
    </div>
  </Panel>;
}

function Leaderboard({ onHome }: { onHome: () => void }) {
  const [rows, setRows] = useState<{ snk_id: string; display_name: string; kills: number; earnings_micros: number }[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<{ rows: NonNullable<typeof rows> }>("/api/leaderboard", { signal: controller.signal }).then(data => setRows(data.rows)).catch(error => {
      if (!controller.signal.aborted) setError(requestMessage(error));
    });
    return () => controller.abort();
  }, []);
  return <Panel title="المتصدرون" icon={<Trophy />} onHome={onHome}>
    <div className="release-ranking">
      {error ? <p role="alert">{error}</p> : !rows ? <Status>جارٍ تحميل النتائج…</Status> : !rows.length ? <p>تظهر النتائج بعد انتهاء الجولات.</p> :
        <ol>{rows.map((row, i) => <li key={row.snk_id}><span>{i + 1}</span><PlayerAvatar name={row.display_name} /><strong>{row.display_name}</strong><span>{row.kills} إقصاء</span><b dir="ltr">{money(row.earnings_micros)}</b></li>)}</ol>}
      <p>{demoNotice}</p>
    </div>
  </Panel>;
}

export function ReleaseApp({ view }: { view: View }) {
  const router = useRouter();
  const [account, setAccount] = useState<Account | null | undefined>(undefined);
  const [sessionError, setSessionError] = useState("");
  const search = useSyncExternalStore(subscribeToLocation, () => window.location.search, () => null);
  const query = search === null ? null : new URLSearchParams(search);
  const [intro, setIntro] = useState(view === "lobby");
  const [attempt, setAttempt] = useState(0);
  const finishIntro = useCallback(() => setIntro(false), []);
  const authPage = view === "login" || view === "register";
  useEffect(() => {
    if (authPage) return;
    const controller = new AbortController();
    releaseRequest<Account>("/api/me", { signal: controller.signal }).then(result => {
      setSessionError("");
      setAccount(result);
    }).catch(error => {
      if (controller.signal.aborted) return;
      if (error instanceof RequestError && error.status === 401) {
        setAccount(null);
        setSessionError("");
        if (view !== "lobby") router.replace("/register?" + new URLSearchParams({ required: "1", next: window.location.pathname + window.location.search }));
      } else setSessionError(requestMessage(error));
    });
    return () => controller.abort();
  }, [view, authPage, attempt, router]);
  useEffect(() => {
    if (view !== "lobby" && !authPage) return;
    setArenaMusic(intro ? "loading" : "menu");
    return () => setArenaMusic(null);
  }, [view, intro, authPage]);
  const open = (path: string) => {
    void unlockArenaAudio();
    arenaSound("tap");
    if (authPage || path === "/" || account) { router.push(path); return; }
    if (account === null) {
      router.push("/register?" + new URLSearchParams({ required: "1", next: path, ...(query?.get("ref") ? { ref: query.get("ref")! } : {}) }));
    }
  };
  const goHome = () => open("/");
  const tier = Math.round(Number(query?.get("tier") || .01) * 100);
  const validTier = releaseTiers.some(item => item.cents === tier);
  let page: ReactNode;
  if (intro) page = <StudioIntro onDone={finishIntro} />;
  else if (sessionError) page = <Status>{sessionError}<button className="release-gold-button" onClick={() => { setSessionError(""); setAttempt(previous => previous + 1); }}>إعادة المحاولة</button></Status>;
  else if (authPage && query) page = <Auth key={view} register={view === "register"} next={safeNext(query.get("next"))} gated={query.get("required") === "1"} referral={query.get("ref")} onOpen={open} />;
  else if (view === "lobby" && account !== undefined) page = <Lobby account={account} onOpen={open} />;
  else if (!account || !query) page = <Status>جارٍ تحميل الحساب…</Status>;
  else if (view === "profile") page = <PlayerProfile account={account} onOpen={open} />;
  else if (view === "settings") page = <Preferences onOpen={open} />;
  else if (view === "wallet") page = <ReleaseWallet account={account} onHome={goHome} />;
  else if (view === "admin") page = account.role === "admin" ? <ReleaseAdmin account={account} onHome={goHome} /> : <Panel title="لوحة الإدارة" icon={<Shield />} onHome={goHome}><Status>هذه الصفحة متاحة للإدارة فقط.</Status></Panel>;
  else if (view === "leaderboard") page = <Leaderboard onHome={goHome} />;
  else if (isExtraView(view)) page = <Panel title={extraTitles[view]} icon={<Gift />} onHome={goHome}><ReleaseExtra view={view} account={account} onOpen={open} /></Panel>;
  else if (view === "game") page = validTier ? <Arena tier={tier} account={account} onHome={goHome} /> : <Panel title="الساحة" icon={<Trophy />} onHome={goHome}><Status>الفئة المطلوبة غير متاحة.</Status></Panel>;
  else page = <Status>جارٍ تجهيز الصفحة…</Status>;
  return <main className="release" data-release-view={view} onPointerDown={() => void unlockArenaAudio()}>
    <div className="release-stage">{page}</div>
    <div className="release-orientation"><RotateCw aria-hidden="true" /><strong>أدر هاتفك للعب أفقياً</strong><small>لملء الشاشة، افتح اللعبة من الشاشة الرئيسية.</small><button className="release-icon-button" aria-label="ملء الشاشة" onClick={() => {
      const orientation = screen.orientation as ScreenOrientation & { lock?: (value: "landscape") => Promise<void> };
      if (document.documentElement.requestFullscreen) void document.documentElement.requestFullscreen().then(() => orientation?.lock?.("landscape")).catch(() => undefined);
    }}><Maximize /></button></div>
  </main>;

}
