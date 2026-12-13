"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import dynamic from "next/dynamic";
import NextImage from "next/image";
import { useRouter } from "next/navigation";
import { ArrowRight, Bell, ChartNoAxesColumnIncreasing, ChevronsLeft, ClipboardList, Crown, Gamepad2, Gem, Gift, Globe, House, Mail, MessageSquareMore, Music2, Palette, Plus, Settings, Shield, Skull, Star, Trophy, UserRound, Users, Vibrate, Volume2, Wallet, Wrench } from "lucide-react";
import { dollars, money, releaseRequest, releaseTiers, RequestError, requestMessage, type Account } from "@/lib/release-api";
import { arenaSound, readAudioPreferences, saveAudioPreferences, setArenaMusic, unlockArenaAudio } from "@/lib/release-audio";
import { ReleaseExtra, type ExtraView } from "./release-extras";
import { isCrashVibrationEnabled, saveCrashVibration } from "@/lib/crash-vibration";

const Arena = dynamic(() => import("./release-arena").then(module => module.ReleaseArena), { loading: () => <Status>جارٍ تجهيز الساحة…</Status> });
const ReleaseWallet = dynamic(() => import("./release-funds").then(module => module.ReleaseWallet), { loading: () => <Status>جارٍ تحميل المحفظة…</Status> });
const ReleaseAdmin = dynamic(() => import("./release-funds").then(module => module.ReleaseAdmin), { loading: () => <Status>جارٍ تحميل لوحة الإدارة…</Status> });
const extras = new Set(["/leaderboard", "/referrals", "/roulette", "/snake", "/vs-plus"]);
function isExtraView(view: View): view is ExtraView { return Object.hasOwn(extraTitles, view); }
const validDestinations = new Set(["/", "/profile", "/settings", "/wallet", "/game", "/admin", ...extras]);
const demoNotice = "رصيد تجريبي — بلا قيمة نقدية";
type View = "lobby" | "profile" | "settings" | "wallet" | "game" | "admin" | "register" | "login" | "leaderboard" | ExtraView;
type TierStatus = { cents: number; enabled: boolean; eligible: boolean };

const extraTitles: Record<ExtraView, string> = { roulette: "عجلة المكافآت", referrals: "الإحالات", snake: "تصميم الثعبان", "vs-plus": "تحديات +VS" };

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
    const assets = Promise.allSettled([preload("/snickz-loading.webp"), preload("/snickz-lobby-gold.webp"), preload("/snickz-lobby-emblems.webp"), preload("/snickz-stadium.webp"), preload("/snickz-arena-floor.webp"), preload("/snickz-arena-head.webp"), preload("/snickz-power-icons.webp"), import("./release-arena")]);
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
      <div className="release-loading-title" dir="ltr"><strong>SNICKZ</strong><span>PLAY <b>◆</b> GROW <b>◆</b> WIN</span></div>
      <div className="release-loading-meter">
        <p>جارٍ تحميل اللعبة…</p>
        <div className="release-progress" dir="ltr" role="progressbar" aria-label="تحميل اللعبة" aria-valuenow={Math.floor(progress)}><span style={{ width: progress + "%" }} /></div>
      </div>
    </div>;
}

function PlayerAvatar({ name }: { name: string }) {
  return <span aria-hidden="true" className="release-avatar">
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
  const tiersRef = useRef<HTMLDivElement>(null);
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
  const focusTiers = () => {
    if (!account) { play(); return; }
    tiersRef.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus();
  };
  return <section className="release-lobby" aria-label="الرئيسية">
    <header className="release-lobby-header" dir="ltr">
      <button type="button" className="release-player-chip" onClick={() => onOpen("/profile")} aria-label="الملف الشخصي">
        <span className="release-avatar" aria-hidden="true" />
        <span><bdi>{account?.display_name || "ضيف"}</bdi><small><Star aria-hidden="true" /><bdi>{account?.snk_id || "إنشاء حساب"}</bdi></small></span>
      </button>
      <div className="release-lobby-logo" aria-label="SNICKZ">
        <strong aria-hidden="true">SNICK<span>Z</span></strong><span className="release-lobby-emblem" aria-hidden="true" />
      </div>
      <div className="release-header-actions">
        <button type="button" className="release-balance-chip" aria-label={account ? `المحفظة، ${money(account.wallet.balance_micros)} تجريبي` : "المحفظة"} onClick={() => onOpen("/wallet")}>
          <Wallet aria-hidden="true" /><bdi>{account ? money(account.wallet.balance_micros) : "—"}</bdi><span><Plus aria-hidden="true" /></span>
        </button>
        <button type="button" className="release-icon-button" aria-label="إعدادات الإشعارات" onClick={() => onOpen("/settings")}><Bell /></button>
        <button type="button" className="release-icon-button" aria-label="الدعوات والإحالات" onClick={() => onOpen("/referrals")}><Mail /></button>
        <button type="button" className="release-icon-button" aria-label="الإعدادات" onClick={() => onOpen("/settings")}><Settings /></button>
      </div>
    </header>
    <nav className="release-lobby-nav" aria-label="أقسام اللعبة">
      <button type="button" aria-current="page" onClick={() => onOpen("/")}><House />الرئيسية</button>
      <button type="button" onClick={focusTiers}><Gamepad2 />الألعاب</button>
      <button type="button" onClick={() => onOpen("/profile")}><Trophy />إحصاءاتي</button>
      <button type="button" onClick={() => onOpen("/snake")}><Palette />التصميم</button>
      <button type="button" onClick={() => onOpen("/roulette")}><Gift />المكافآت</button>
      <button type="button" onClick={() => onOpen("/referrals")}><Users />الأصدقاء</button>
      <button type="button" onClick={() => onOpen("/leaderboard")}><ChartNoAxesColumnIncreasing />المتصدرون</button>
    </nav>
    <div className="release-tier-heading">
      <span className="release-tier-crown" aria-hidden="true" /><h1>اختر فئة الجولة</h1><p>جولات تجريبية</p>
    </div>
    <div ref={tiersRef} className="release-tiers" dir="ltr" role="group" aria-label="فئات الجولات">
      {releaseTiers.map(tier => <button type="button" key={tier.cents} aria-pressed={selection === tier.cents} data-featured={tier.cents === 50} className="release-tier" onClick={() => choose(tier.cents)}>
        {tier.cents === 50 ? <span className="release-tier-feature">جولة مميزة</span> : <Crown aria-hidden="true" />}
        <strong>{tier.cents % 100 ? dollars(tier.cents) : "$" + tier.cents / 100}</strong><small>{tier.title}</small>
        <span className="release-coin-stack" aria-hidden="true"><i /><i /><i /></span>
      </button>)}
    </div>
    <div className="release-lobby-promos" role="group" aria-label="المكافآت والتصميم">
      <button type="button" className="release-promo" onClick={() => onOpen("/roulette")}>
        <span className="release-promo-art" aria-hidden="true" /><span><b>المكافآت</b><small>أدر عجلة المكافآت</small></span>
      </button>
      <button type="button" className="release-promo" onClick={() => onOpen("/snake")}>
        <span className="release-promo-art" aria-hidden="true" /><span><b>ورشة العمل</b><small>اختر ألوان ثعبانك</small></span>
      </button>
    </div>
    <div className="release-lobby-entry">
      <button type="button" className="release-gold-button release-play" onClick={play}>دخول الجولة <ChevronsLeft aria-hidden="true" /></button>
      <p className="release-lobby-note" role="status">{notice || demoNotice}</p>
    </div>
    <nav className="release-lobby-dock" dir="ltr" aria-label="اختصارات اللعبة">
      <button type="button" aria-label="الإحالات" onClick={() => onOpen("/referrals")}><MessageSquareMore /></button>
      <button type="button" onClick={() => onOpen("/profile")}><ClipboardList /><span>إحصاءاتي</span></button>
      <button type="button" onClick={() => onOpen("/wallet")}><Wallet /><span>المحفظة</span></button>
      <button type="button" onClick={() => onOpen("/snake")}><Wrench /><span>ورشة العمل</span></button>
      <button type="button" onClick={() => onOpen("/leaderboard")}><Trophy /><span>المتصدرون</span></button>
    </nav>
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
      <div className="release-profile-id">
        <div className="release-profile-medallion" aria-hidden="true"><Crown /></div>
        <div className="release-profile-copy"><h2 dir="auto">{account.display_name}</h2><code dir="ltr">{account.snk_id}</code><p dir="auto">{account.email || account.phone}</p></div>
      </div>
      <div className="release-stat-strip">
        <div><Skull /><span>الإقصاءات</span><b>{profile?.stats.kills ?? "—"}</b></div>
        <div><Trophy /><span>أرباح الجولات التجريبية</span><b dir="ltr">{profile ? money(profile.stats.earnings_micros) : "—"}</b></div>
        <div><Star /><span>الجولات</span><b>{profile?.stats.rounds_played ?? "—"}</b></div>
      </div>
      {error && <p role="alert" className="release-inline-notice">{error}</p>}
      <div className="release-achievements"><h3>إنجازاتي</h3><span><Crown /><Shield /><Star /><Gem /><Trophy /></span><small>قريباً</small></div>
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
  else if (isExtraView(view)) page = <Panel title={extraTitles[view]} icon={<Gift />} onHome={goHome}><ReleaseExtra view={view} account={account} /></Panel>;
  else if (view === "game") page = validTier ? <Arena tier={tier} onHome={goHome} /> : <Panel title="الساحة" icon={<Trophy />} onHome={goHome}><Status>الفئة المطلوبة غير متاحة.</Status></Panel>;
  else page = <Status>جارٍ تجهيز الصفحة…</Status>;
  return <main className="release" data-release-view={view} onPointerDown={() => void unlockArenaAudio()}>
    <div className="release-stage">{page}</div>
  </main>;
}
