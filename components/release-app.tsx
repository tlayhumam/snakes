"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type FormEvent, type ReactNode } from "react";
import dynamic from "next/dynamic";
import NextImage from "next/image";
import { useRouter } from "next/navigation";
import { ArrowRight, Bell, ChartNoAxesColumnIncreasing, ChevronsLeft, ClipboardList, Crown, Gamepad2, Gift, House, Mail, Menu, MessageSquareMore, Palette, Plus, Settings, Star, Trophy, UserRound, Users, Wallet, Wrench } from "lucide-react";
import { balanceNotice, dollars, money, releaseRequest, releaseTiers, RequestError, requestMessage, type Account, type WalletData } from "@/lib/release-api";
import { walletBalances } from "@/lib/wallet-balances";
import { arenaSound, setArenaMusic, unlockArenaAudio } from "@/lib/release-audio";
import { ReleaseSnakeDesigner } from "./release-extras";
import { ReleaseChallengeSetup } from "./release-challenge-setup";
import { readArenaPreferences } from "@/lib/arena-preferences";
import { useSignupVerification } from "./signup-turnstile";

const Arena = dynamic(() => import("./release-arena").then(module => module.ReleaseArena), { loading: () => <Status>جارٍ تجهيز الساحة…</Status> });
const ReleaseWallet = dynamic(() => import("./release-funds").then(module => module.ReleaseWallet), { loading: () => <Status>جارٍ تحميل المحفظة…</Status> });
const ReleasePlayerProfile = dynamic(() => import("./release-player-pages").then(module => module.ReleasePlayerProfile));
const ReleaseWinners = dynamic(() => import("./release-player-pages").then(module => module.ReleaseWinners));
const ReleaseReferrals = dynamic(() => import("./release-social-settings").then(module => module.ReleaseReferrals));
const ReleaseSettings = dynamic(() => import("./release-social-settings").then(module => module.ReleaseSettings));
const ReleaseRoulette = dynamic(() => import("./release-roulette").then(module => module.ReleaseRoulette));
const ReleaseChallenges = dynamic(() => import("./release-challenges").then(module => module.ReleaseChallenges));
const extras = new Set(["/leaderboard", "/referrals", "/roulette", "/snake", "/vs-plus"]);
const validDestinations = new Set(["/", "/profile", "/settings", "/wallet", "/game", ...extras]);
type GoldPage = "profile" | "settings" | "leaderboard" | "referrals" | "roulette" | "vs-plus" | "snake";
type View = GoldPage | "lobby" | "wallet" | "game" | "register" | "login";

function isGoldPage(view: View): view is GoldPage {
  return view === "profile" || view === "settings" || view === "leaderboard" || view === "referrals" || view === "roulette" || view === "vs-plus" || view === "snake";
}
type TierStatus = { cents: number; enabled: boolean; eligible: boolean };

function subscribeToLocation(callback: () => void) {
  window.addEventListener("popstate", callback);
  return () => window.removeEventListener("popstate", callback);
}

function subscribeToArenaPreferences(callback: () => void) {
  window.addEventListener("storage", callback);
  return () => window.removeEventListener("storage", callback);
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
    const assets = Promise.allSettled([preload("/snickz-loading.webp"), preload("/snickz-lobby-gold.webp"), preload("/snickz-lobby-emblems.webp"), preload("/snickz-challenges-scene.webp"), preload("/snickz-stadium.webp"), preload("/snickz-arena-head.webp"), preload("/snickz-power-icons.webp"), import("./release-arena")]);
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

type OpenPage = (path: string) => void;

function LobbyHeader({ account, onOpen, menu, onSettings }: { account: Account | null; onOpen: OpenPage; menu?: { expanded: boolean; toggle: () => void }; onSettings?: boolean }) {
  const balances = account ? walletBalances(account.wallet) : null;
  return <header className="release-lobby-header" dir="ltr">
      {menu ? <button type="button" className="release-icon-button release-page-menu" aria-label="أقسام اللعبة"
        aria-expanded={menu.expanded} aria-controls="release-profile-nav" onClick={menu.toggle}><Menu /></button> : <button type="button" className="release-player-chip" onClick={() => onOpen("/profile")} aria-label="الملف الشخصي">
        <span className="release-avatar" aria-hidden="true" />
        <span><bdi>{account?.display_name || "ضيف"}</bdi><small><Star aria-hidden="true" /><bdi>{account?.snk_id || "إنشاء حساب"}</bdi></small></span>
      </button>}
      <div className="release-lobby-logo">
        <strong>SNICK<span>Z</span></strong><span className="release-lobby-emblem" aria-hidden="true" />
      </div>
      <div className="release-header-actions">
        <button type="button" className="release-balance-chip" aria-label={account ? `المحفظة، نقدي ${money(balances?.cash ?? 0)}، رصيد لعب غير قابل للسحب ${money(balances?.bonus ?? 0)}` : "المحفظة"} onClick={() => onOpen("/wallet")}>
          <Wallet aria-hidden="true" /><div className="release-balance-split"><small>نقدي <bdi>{balances ? money(balances.cash) : "—"}</bdi></small><small>رصيد لعب <bdi>{balances ? money(balances.bonus) : "—"}</bdi></small></div><span><Plus aria-hidden="true" /></span>
        </button>
        <button type="button" className="release-icon-button" aria-label="إعدادات الإشعارات" onClick={() => onOpen("/settings")}><Bell /></button>
        <button type="button" className="release-icon-button" aria-label="الدعوات والإحالات" onClick={() => onOpen("/referrals")}><Mail /></button>
        <button type="button" className="release-icon-button" aria-label="الإعدادات" aria-current={onSettings ? "page" : undefined} onClick={() => onOpen("/settings")}><Settings /></button>
      </div>
    </header>;
}

const mainNavigation = [
  { view: "lobby", path: "/", label: "الرئيسية", icon: House },
  { view: "game", path: "/", label: "الألعاب", icon: Gamepad2 },
  { view: "vs-plus", path: "/vs-plus", label: "التحديات", icon: Trophy },
  { view: "snake", path: "/snake", label: "التصميم", icon: Palette },
  { view: "roulette", path: "/roulette", label: "المكافآت", icon: Gift },
  { view: "referrals", path: "/referrals", label: "الأصدقاء", icon: Users },
  { view: "leaderboard", path: "/leaderboard", label: "المتصدرون", icon: ChartNoAxesColumnIncreasing },
] as const;
const settingsItem = { view: "settings", path: "/settings", label: "الإعدادات", icon: Settings } as const;

function LobbyNavigation({ view, onOpen, onGames }: { view: "lobby" | GoldPage; onOpen: OpenPage; onGames?: () => void }) {
  const items = view === "referrals" || view === "settings" || view === "profile" ? [...mainNavigation, settingsItem] : mainNavigation;
  return <nav id={view === "profile" ? "release-profile-nav" : undefined} className="release-lobby-nav" aria-label="أقسام اللعبة"
    style={{ "--rel-page-nav-count": items.length } as CSSProperties}>
    {items.map(({ view: destination, path, label, icon: Icon }) => <button key={destination} type="button"
      aria-current={destination === view ? "page" : undefined} onClick={destination === "game" && onGames ? onGames : () => onOpen(path)}>
      <Icon aria-hidden="true" />{label}
    </button>)}
  </nav>;
}

function LobbyDock({ onOpen }: { onOpen: OpenPage }) {
  return <nav className="release-lobby-dock" dir="ltr" aria-label="اختصارات اللعبة">
      <button type="button" aria-label="الإحالات" onClick={() => onOpen("/referrals")}><MessageSquareMore /></button>
      <button type="button" onClick={() => onOpen("/profile")}><ClipboardList /><span>إحصاءاتي</span></button>
      <button type="button" onClick={() => onOpen("/wallet")}><Wallet /><span>المحفظة</span></button>
      <button type="button" onClick={() => onOpen("/snake")}><Wrench /><span>ورشة العمل</span></button>
      <button type="button" onClick={() => onOpen("/leaderboard")}><Trophy /><span>المتصدرون</span></button>
    </nav>;
}

function GoldPageShell({ view, account, onOpen, children }: { view: GoldPage; account: Account; onOpen: OpenPage; children: ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false);
  return <section className="release-lobby release-page" data-page={view}>
    <LobbyHeader account={account} onOpen={onOpen} onSettings={view === "settings"} menu={view === "profile" ? { expanded: menuOpen, toggle: () => setMenuOpen(open => !open) } : undefined} />
    {(view !== "profile" || menuOpen) && <LobbyNavigation view={view} onOpen={path => { setMenuOpen(false); onOpen(path); }} />}
    {children}
    {view === "vs-plus" && <LobbyDock onOpen={onOpen} />}
  </section>;
}

function CelebrityChallenges({ account, onOpen }: { account: Account; onOpen: OpenPage }) {
  const [setupOpen, setSetupOpen] = useState(false);
  return setupOpen
    ? <ReleaseChallengeSetup onShowRanking={() => setSetupOpen(false)} />
    : <ReleaseChallenges account={account} onOpen={onOpen} onShowSetup={() => setSetupOpen(true)} />;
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
      if (!item.eligible) { setNotice("أودع $10 أولاً لفتح هذه الفئة."); return; }
    }
    onOpen("/game?tier=" + (selection / 100).toFixed(2));
  };
  const focusTiers = () => {
    if (!account) { play(); return; }
    tiersRef.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus();
  };
  return <section className="release-lobby" aria-label="الرئيسية">
    <LobbyHeader account={account} onOpen={onOpen} />
    <LobbyNavigation view="lobby" onOpen={onOpen} onGames={focusTiers} />
    <div className="release-tier-heading">
      <span className="release-tier-crown" aria-hidden="true" /><h1>اختر فئة الجولة</h1><p>{account?.mode === "live" ? "جولات مدفوعة" : account ? "جولات تجريبية" : "اختر جولتك وابدأ اللعب"}</p>
    </div>
    <div ref={tiersRef} className="release-tiers" dir="ltr" role="group" aria-label="فئات الجولات">
      {releaseTiers.map(tier => <button type="button" key={tier.cents} aria-pressed={selection === tier.cents} data-featured={tier.cents === 50} className="release-tier" onClick={() => choose(tier.cents)}>
        {tier.cents === 50 ? <span className="release-tier-feature">جولة مميزة</span> : <Crown aria-hidden="true" />}
        <strong>{tier.cents % 100 ? dollars(tier.cents) : "$" + tier.cents / 100}</strong><small>{tier.title}</small>
        <span className="release-reward-art release-tier-coins" data-art="coins" aria-hidden="true" />
      </button>)}
    </div>
    <button type="button" className="release-challenges-promo" onClick={() => onOpen("/vs-plus")}>
      <strong>تحديات المشاهير</strong><span className="rel-challenges-soon">قريباً</span>
    </button>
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
      <p className="release-lobby-note" role="status">{notice || (account ? balanceNotice(account.mode) : "٥٠ تذكرة مجانية لجولات $0.01 عند التسجيل")}</p>
    </div>
    <LobbyDock onOpen={onOpen} />
  </section>;
}

function Auth({ register, next, gated, referral, onOpen }: { register: boolean; next: string; gated: boolean; referral: string | null; onOpen: (path: string) => void }) {
  const [contact, setContact] = useState<"email" | "phone">("email");
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const signupVerification = useSignupVerification(register);
  const signupInFlight = useRef(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (register && signupInFlight.current) return;
    const data = new FormData(event.currentTarget);
    const identity = String(data.get("identity") || "").trim();
    const displayName = String(data.get("display_name") || "").trim();
    if (register && displayName.length < 2) { setNotice("أدخل اسمك الكامل."); return; }
    const turnstileToken = signupVerification.submissionToken();
    if (turnstileToken === false) return;
    if (register) signupInFlight.current = true;
    setPending(true);
    setNotice("");
    try {
      await releaseRequest(register ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify(register
          ? { display_name: displayName, [contact]: identity, password: data.get("password"), referral_code: referral || undefined, turnstile_token: turnstileToken }
          : { identifier: identity, password: data.get("password") }),
      });
      window.location.replace(next);
    } catch (error) {
      if (register) {
        signupVerification.reset();
        signupInFlight.current = false;
      }
      setNotice(requestMessage(error));
      setPending(false);
    }
  };
  return <Panel title={register ? "إنشاء حساب" : "تسجيل الدخول"} icon={<UserRound />} onHome={() => onOpen("/")}>
    <div className="release-auth-body">
      {register
        ? <p className="release-inline-notice">٥٠ تذكرة مجانية لجولات <bdi>$0.01</bdi> عند إنشاء الحساب.</p>
        : gated && <p className="release-inline-notice">سجّل الدخول للمتابعة.</p>}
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
        {signupVerification.control}
        {notice && <p role="alert" className="release-inline-notice">{notice}</p>}
        <button className="release-gold-button" disabled={pending || !signupVerification.canSubmit}>{pending ? "جارٍ الإرسال…" : register ? "إنشاء الحساب" : "دخول"}</button>
      </form>
      <button className="release-text-button" onClick={() => onOpen((register ? "/login" : "/register") + "?" + new URLSearchParams({ next, ...(gated ? { required: "1" } : {}), ...(referral ? { ref: referral } : {}) }))}>
        {register ? "لديّ حساب" : "إنشاء حساب جديد"}
      </button>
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
  const rotateArena = useSyncExternalStore(subscribeToArenaPreferences, () => readArenaPreferences().autoRotate, () => true);
  const goldPage = isGoldPage(view);
  const updateWallet = useCallback((wallet: WalletData) => setAccount(current => current ? { ...current, wallet } : current), []);
  const finishIntro = useCallback(() => setIntro(false), []);
  const authPage = view === "login" || view === "register";
  const musicMood = view === "game" ? null : intro ? "loading" : "menu";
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
    if (!musicMood) return;
    setArenaMusic(musicMood);
    return () => setArenaMusic(null);
  }, [musicMood]);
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
  else if (goldPage) page = <GoldPageShell view={view} account={account} onOpen={open}>
    {view === "profile" && <ReleasePlayerProfile account={account} onOpen={open} />}
    {view === "settings" && <ReleaseSettings />}
    {view === "referrals" && <><div className="rel-page-panel rel-referrals-brand" aria-hidden="true">SNICKZ</div><ReleaseReferrals account={account} /></>}
    {view === "roulette" && <ReleaseRoulette account={account} onWalletUpdate={updateWallet} />}
    {view === "leaderboard" && <ReleaseWinners account={account} />}
    {view === "snake" && <ReleaseSnakeDesigner />}
    {view === "vs-plus" && <CelebrityChallenges account={account} onOpen={open} />}
  </GoldPageShell>;
  else if (view === "wallet") page = <ReleaseWallet account={account} onHome={goHome} />;
  else if (view === "game") page = validTier ? <Arena key={tier} tier={tier} mode={account.mode} onHome={goHome} /> : <Panel title="الساحة" icon={<Trophy />} onHome={goHome}><Status>الفئة المطلوبة غير متاحة.</Status></Panel>;
  else page = <Status>جارٍ تجهيز الصفحة…</Status>;
  return <main className="release" data-release-view={view} data-gold-page={goldPage} data-auto-rotate={rotateArena}
    onPointerDown={() => void unlockArenaAudio()} onClick={musicMood ? () => void unlockArenaAudio() : undefined}>
    <div className="release-stage">{page}</div>
  </main>;
}
