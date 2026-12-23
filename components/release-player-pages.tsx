"use client";

import {
  BarChart3, Check, ChevronLeft, Clock3, Coins, Copy, Crown, Gem, Gift, History,
  Mail, Palette, Phone, Skull, Star, Swords, Target, Ticket, Trophy, UserRound, type LucideIcon,
} from "lucide-react";
import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { balanceNotice, dollars, money, releaseRequest, requestMessage, type Account } from "@/lib/release-api";

import { splitRoundValue } from "@/lib/wallet-balances";

type PlayerPageProps = { account: Account; onOpen: (href: string) => void };

type ProfileStats = {
  rounds_played: number;
  kills: number;
  earnings_micros: number;
  bonus_earnings_micros?: number;
  survived_rounds?: number;
  completed_rounds?: number;
  cashed_out_rounds?: number;
  round_time_seconds?: number;
};

type RecentRound = {
  id: string;
  tier_cents: number;
  ended_at: string;
  outcome: "survived" | "eliminated" | "cashed_out" | "timed_out" | "voided";
  kills: number;
  round_score_micros: number;
  earnings_micros: number;
  bonus_earnings_micros?: number;
};

type Profile = Omit<Account, "wallet"> & {
  wallet: Account["wallet"] & { tickets?: Record<string, number>; store_vouchers?: number };
  stats: ProfileStats;
  recent_rounds?: RecentRound[];
};

type RankingRow = {
  rank?: number;
  snk_id: string;
  display_name: string;
  kills: number;
  earnings_micros: number;
  bonus_earnings_micros?: number;
  snake?: { primary: string; secondary: string; pattern: string };
};

const numbers = new Intl.NumberFormat("en-US", { maximumFractionDigits: 6 });
const dateTime = new Intl.DateTimeFormat("ar", { dateStyle: "short", timeStyle: "short" });

const profileTabs = [
  { id: "stats", title: "إحصاءاتي", icon: BarChart3 },
  { id: "achievements", title: "إنجازاتي", icon: Trophy },
  { id: "rewards", title: "جوائزي", icon: Star },
  { id: "history", title: "سجل المباريات", icon: History },
] as const;
type ProfileTab = (typeof profileTabs)[number]["id"];

const roundOutcomes: Record<RecentRound["outcome"], string> = {
  survived: "نجاة",
  eliminated: "إقصاء",
  cashed_out: "خرج بالمكاسب",
  timed_out: "انتهى الوقت",
  voided: "أُلغيت وأُعيد الدخول",
};

function usePageData<T>(path: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    releaseRequest<T>(path, { signal: request.signal }).then(setData).catch(failure => {
      if (!request.signal.aborted) setError(requestMessage(failure));
    });
    return () => request.abort();
  }, [path, attempt]);

  function retry() {
    setError("");
    setAttempt(value => value + 1);
  }

  return { data, error, retry };
}

function PageStatus({ error, retry, children }: { error: string; retry: () => void; children: ReactNode }) {
  return error ? <div className="rel-player-page-status" role="alert">
    <p>{error}</p><button className="rel-player-action" type="button" onClick={retry}>إعادة المحاولة</button>
  </div> : <div className="rel-player-page-status" role="status">{children}</div>;
}

function durationLabel(seconds: number) {
  if (seconds === 0) return "0 ث";
  if (seconds < 60) return `${seconds} ث`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds % 3600 / 60);
  return hours ? `${hours} س ${minutes} د` : `${minutes} د`;
}

function Stat({ icon: Icon, label, value, framed = false }: { icon: LucideIcon; label: string; value: ReactNode; framed?: boolean }) {
  return <div className={framed ? "rel-player-stat rel-player-metal" : "rel-player-stat"}>
    <Icon aria-hidden="true" /><strong><bdi>{value}</bdi></strong><span>{label}</span>
  </div>;
}

function achievements(stats: ProfileStats) {
  return [
    { title: "الجولة الأولى", description: "أكمل جولة واحدة", icon: Swords, unlocked: (stats.completed_rounds ?? 0) > 0 },
    { title: "الإقصاء الأول", description: "أقصِ ثعباناً في الحلبة", icon: Skull, unlocked: stats.kills > 0 },
    { title: "النجاة الأولى", description: "ابقَ حتى نهاية الجولة", icon: Crown, unlocked: (stats.survived_rounds ?? 0) > 0 },
    { title: "المكاسب الأولى", description: "اخرج من جولة بمكاسب", icon: Gem, unlocked: (stats.cashed_out_rounds ?? 0) > 0 },
  ];
}

function ProfileAchievements({ stats }: { stats: ProfileStats }) {
  return <ul className="rel-profile-achievement-grid" dir="rtl">
    {achievements(stats).map(({ title, description, icon: Icon, unlocked }) => <li className="rel-player-metal" key={title} data-unlocked={unlocked}>
      <Icon aria-hidden="true" /><b>{title}</b><span>{description}</span><small>{unlocked ? "مكتمل" : "قيد التقدّم"}</small>
    </li>)}
  </ul>;
}

function ProfileSummary({ stats, onViewAchievements }: { stats: ProfileStats; onViewAchievements: () => void }) {
  const survivalRate = stats.completed_rounds !== undefined && stats.survived_rounds !== undefined
    ? `${stats.completed_rounds ? Math.round(stats.survived_rounds / stats.completed_rounds * 100) : 0}%` : "—";

  return <div className="rel-profile-summary">
    <div className="rel-profile-card-grid rel-player-metal">
      <Stat framed icon={Swords} label="الجولات التي لعبتها" value={numbers.format(stats.rounds_played)} />
      <Stat framed icon={Target} label="نسبة النجاة" value={survivalRate} />
      <Stat framed icon={Clock3} label="إجمالي مدة الجولات" value={stats.round_time_seconds === undefined ? "—" : durationLabel(stats.round_time_seconds)} />
      <Stat framed icon={Gem} label="المكاسب النقدية / رصيد اللعب" value={<>{money(splitRoundValue(stats.earnings_micros, stats.bonus_earnings_micros).cash)}<small className="rel-player-bonus">رصيد لعب {money(stats.bonus_earnings_micros ?? 0)}</small></>} />
    </div>
    <aside className="rel-profile-badges rel-player-metal" dir="rtl" aria-label="أوسمتي">
      <h2>أوسمتي</h2>
      <ul>
        {achievements(stats).map(({ title, icon: Icon, unlocked }) => <li key={title} data-unlocked={unlocked} aria-label={`${title}، ${unlocked ? "مكتمل" : "قيد التقدّم"}`}><Icon aria-hidden="true" /></li>)}
      </ul>
      <button className="rel-player-action rel-player-metal" type="button" onClick={onViewAchievements}>عرض الأوسمة <ChevronLeft aria-hidden="true" /></button>
    </aside>
  </div>;
}

function ProfileRewards({ wallet, onOpen }: { wallet: Profile["wallet"]; onOpen: PlayerPageProps["onOpen"] }) {
  return <div className="rel-profile-rewards" dir="rtl">
    <div className="rel-profile-card-grid">
      <Stat framed icon={Star} label="لفات الروليت" value={numbers.format(wallet.spins)} />
      <Stat framed icon={Ticket} label="تذاكر الجولات" value={wallet.tickets ? numbers.format(Object.values(wallet.tickets).reduce((sum, tickets) => sum + tickets, 0)) : "—"} />
      <Stat framed icon={Coins} label="رصيد عملات SNK" value={numbers.format(wallet.snk_coin_micros / 1_000_000)} />
      <Stat framed icon={Gift} label="قسائم المكافآت" value={wallet.store_vouchers === undefined ? "—" : numbers.format(wallet.store_vouchers)} />
    </div>
    <button className="rel-player-action" type="button" onClick={() => onOpen("/roulette")}><Star aria-hidden="true" /> افتح الروليت <ChevronLeft aria-hidden="true" /></button>
  </div>;
}

function ProfileHistory({ rounds }: { rounds: RecentRound[] }) {
  if (!rounds.length) return <div className="rel-player-page-status" dir="rtl">ستظهر هنا نتائج جولاتك بعد انتهائها.</div>;
  return <div className="rel-profile-history" dir="rtl">
    <table>
      <thead><tr><th scope="col">الموعد</th><th scope="col">الفئة</th><th scope="col">النتيجة</th><th scope="col">الإقصاءات</th><th scope="col">النقاط</th><th scope="col">النقد / رصيد اللعب</th></tr></thead>
      <tbody>{rounds.map(round => <tr key={round.id}>
        <td><time dateTime={round.ended_at}>{dateTime.format(new Date(round.ended_at))}</time></td>
        <td><bdi>{dollars(round.tier_cents)}</bdi></td>
        <td><span className="rel-profile-outcome" data-outcome={round.outcome}>{roundOutcomes[round.outcome]}</span></td>
        <td><bdi>{numbers.format(round.kills)}</bdi></td>
        <td><bdi>{numbers.format(round.round_score_micros / 1_000_000)}</bdi></td>
        <td><bdi>{money(splitRoundValue(round.earnings_micros, round.bonus_earnings_micros).cash)}</bdi> نقدي{(round.bonus_earnings_micros ?? 0) > 0 && <small className="rel-player-bonus">رصيد لعب <bdi>{money(round.bonus_earnings_micros ?? 0)}</bdi></small>}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

export function ReleasePlayerProfile({ account, onOpen }: PlayerPageProps) {
  const { data: profile, error, retry } = usePageData<Profile>("/api/profile");
  const [tab, setTab] = useState<ProfileTab>("stats");
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [copied, setCopied] = useState<"done" | "failed" | null>(null);
  const identity = profile ?? account;
  const stats = profile?.stats;

  async function copyId() {
    try {
      await navigator.clipboard.writeText(identity.snk_id);
      setCopied("done");
    } catch {
      setCopied("failed");
    }
  }

  return <section className="rel-player-page rel-profile-page" aria-labelledby="rel-profile-title">
    <div className="rel-profile-avatar" aria-hidden="true"><i /><span /></div>
    <button className="rel-profile-palette rel-player-action" type="button" aria-label="تصميم الثعبان" onClick={() => onOpen("/snake")}><Palette aria-hidden="true" /></button>
    <div className="rel-profile-identity" dir="ltr">
      <h1 id="rel-profile-title"><bdi>{identity.display_name}</bdi></h1>
      <div className="rel-profile-public-id"><code>{identity.snk_id}</code><button className="rel-player-action" type="button" aria-label="نسخ معرّف اللاعب" onClick={() => void copyId()}>
        {copied === "done" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      </button></div>
      {identity.email ? <p><Mail aria-hidden="true" /><bdi>{identity.email}</bdi></p> : identity.phone && <p><Phone aria-hidden="true" /><bdi>{identity.phone}</bdi></p>}
      {copied && <small className="rel-profile-copy-status" role="status" dir="rtl">{copied === "done" ? "تم نسخ المعرّف" : "تعذّر النسخ. يمكنك تحديد المعرّف ونسخه."}</small>}
    </div>
    <div className="rel-profile-key-stats rel-player-metal" aria-label="ملخص الإحصاءات">
      <Stat icon={Trophy} label="مرات النجاة" value={stats?.survived_rounds === undefined ? "—" : numbers.format(stats.survived_rounds)} />
      <Stat icon={BarChart3} label="إجمالي النقاط" value={numbers.format(identity.wallet.permanent_score_micros / 1_000_000)} />
      <Stat icon={Skull} label="الإقصاءات" value={stats ? numbers.format(stats.kills) : "—"} />
    </div>
    <div className="rel-profile-ribbon"><span className="rel-profile-heraldry" aria-hidden="true"><Crown /></span><span>الملف الشخصي</span></div>
    <button className="rel-profile-more rel-player-action rel-player-metal" type="button" dir="rtl" aria-expanded={detailsOpen} aria-controls="rel-profile-actions" onClick={() => setDetailsOpen(open => !open)}>
      <ChevronLeft aria-hidden="true" />معلومات أكثر
    </button>
    <div id="rel-profile-actions" className="rel-profile-actions rel-player-metal" dir="rtl" hidden={!detailsOpen}>
      <button className="rel-player-action" type="button" onClick={() => onOpen("/snake")}><Palette aria-hidden="true" /> تصميم الثعبان</button>
      <button className="rel-player-action" type="button" onClick={() => onOpen("/settings")}><UserRound aria-hidden="true" /> إعدادات الحساب</button>
    </div>
    <div className="rel-profile-tabs rel-player-metal" role="group" aria-label="أقسام الملف الشخصي">
      {profileTabs.map(({ id, title, icon: Icon }) => <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}><Icon aria-hidden="true" />{title}</button>)}
    </div>
    <div className="rel-profile-content" aria-label={profileTabs.find(option => option.id === tab)?.title}>
      {!profile ? <PageStatus error={error} retry={retry}>جارٍ تحميل بيانات الملف الشخصي…</PageStatus> : <>
        {tab === "stats" && <ProfileSummary stats={profile.stats} onViewAchievements={() => setTab("achievements")} />}
        {tab === "achievements" && <ProfileAchievements stats={profile.stats} />}
        {tab === "rewards" && <ProfileRewards wallet={profile.wallet} onOpen={onOpen} />}
        {tab === "history" && <ProfileHistory rounds={profile.recent_rounds ?? []} />}
      </>}
    </div>
  </section>;
}

function standingAccent(row: RankingRow) {
  const accent = row.snake?.primary;
  return accent && /^#[\da-f]{6}$/i.test(accent) ? { "--rel-standing-accent": accent } as CSSProperties : undefined;
}

function StandingAvatar({ row }: { row: RankingRow }) {
  return <span className="rel-standing-avatar" style={standingAccent(row)} aria-hidden="true">{Array.from(row.display_name.trim())[0]}</span>;
}

export function ReleaseWinners({ account }: { account: Account }) {
  const { data, error, retry } = usePageData<{ rows: RankingRow[] }>("/api/leaderboard");
  const rows = data?.rows.slice(0, 5);

  return <section className="rel-player-page rel-winners-page" aria-labelledby="rel-winners-title">
    <header className="rel-winners-heading" dir="rtl">
      <h1 id="rel-winners-title">المتصدرون</h1><p>ترتيب لاعبي سنيكز</p>
    </header>
    {!!rows?.length && <ol className="rel-winners-podium" aria-label="المراكز الثلاثة الأولى">
      {[0, 1, 2].map(index => {
        const row = rows[index];
        return <li className="rel-winners-podium-place" key={index} data-rank={index + 1} data-occupied={Boolean(row)} style={row ? standingAccent(row) : undefined}>
          <div className="rel-winners-standard" aria-hidden="true"><span>{index === 0 ? <Crown /> : <Trophy />}</span></div>
          <div className="rel-winners-podium-name rel-player-metal">
            {row ? <><strong><bdi>{row.display_name}</bdi></strong><bdi>{money(splitRoundValue(row.earnings_micros, row.bonus_earnings_micros).cash)} نقدي</bdi>{(row.bonus_earnings_micros ?? 0) > 0 && <small className="rel-player-bonus">رصيد لعب <bdi>{money(row.bonus_earnings_micros ?? 0)}</bdi></small>}</> : <span>بانتظار لاعب</span>}
          </div>
        </li>;
      })}
    </ol>}
    <div className="rel-winners-table rel-player-metal" dir="rtl" tabIndex={0} role="region" aria-label="جدول المتصدرين">
      {!rows ? <PageStatus error={error} retry={retry}>جارٍ تحميل الترتيب…</PageStatus> : !rows.length ? <div className="rel-player-page-status"><Trophy aria-hidden="true" /> تظهر النتائج بعد انتهاء أول جولة.</div> : <table>
        <thead><tr><th scope="col" aria-label="الترتيب">#</th><th scope="col">اللاعب</th><th scope="col">الإقصاءات</th><th scope="col">النقد / رصيد اللعب</th></tr></thead>
        <tbody>{rows.map((row, index) => {
          const rank = row.rank ?? index + 1;
          return <tr key={row.snk_id} data-own={row.snk_id === account.snk_id}>
            <td><span className="rel-winners-rank" data-rank={rank}>{rank <= 3 && <Crown aria-hidden="true" />}<bdi>{rank}</bdi></span></td>
            <th scope="row"><span className="rel-winners-name"><StandingAvatar row={row} /><bdi>{row.display_name}</bdi></span></th>
            <td><bdi>{numbers.format(row.kills)}</bdi></td>
            <td className="rel-winners-earnings"><bdi>{money(splitRoundValue(row.earnings_micros, row.bonus_earnings_micros).cash)} نقدي</bdi>{(row.bonus_earnings_micros ?? 0) > 0 && <small className="rel-player-bonus">رصيد لعب <bdi>{money(row.bonus_earnings_micros ?? 0)}</bdi></small>}</td>
          </tr>;
        })}</tbody>
      </table>}
    </div>
    <div className="rel-winners-footer" dir="rtl">
      <p>{balanceNotice(account.mode)}</p>
    </div>
  </section>;
}
