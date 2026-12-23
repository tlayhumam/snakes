"use client";

import { ArrowUpRight, BarChart3, Crown, Eye, History, LockKeyhole, Mic, Target, Trophy } from "lucide-react";
import { useEffect, useState, type CSSProperties } from "react";
import { splitRoundValue } from "@/lib/wallet-balances";
import { money, releaseRequest, requestMessage, type Account } from "@/lib/release-api";

type Challenger = {
  rank: number;
  snk_id: string;
  display_name: string;
  kills: number;
  earnings_micros: number;
  bonus_earnings_micros?: number;
  round_score_micros: number;
  snake?: { primary: string };
};

type ChallengeProps = { account: Account; onOpen: (href: string) => void; onShowSetup: () => void };

const counts = new Intl.NumberFormat("en-US", { maximumFractionDigits: 6 });
const demoNotice = "رصيد تجريبي — بلا قيمة نقدية";

function RankedAvatar({ player }: { player: Challenger }) {
  const accent = player.snake?.primary;
  const style = accent && /^#[\da-f]{6}$/i.test(accent) ? { "--rel-challenge-accent": accent } as CSSProperties : undefined;
  const initial = Array.from(player.display_name.trim())[0];
  return <span className="rel-celebrity-avatar" style={style} aria-hidden="true">{initial}</span>;
}

function RankDetails({ player, isOwnPlayer, onLeaderboard }: { player: Challenger; isOwnPlayer: boolean; onLeaderboard: () => void }) {
  return <aside className="rel-celebrity-detail" id="rel-celebrity-detail" aria-labelledby="rel-celebrity-player" dir="rtl">
    <div className="rel-celebrity-detail-identity">
      <div className="rel-celebrity-portrait"><RankedAvatar player={player} />{player.rank === 1 && <Crown aria-hidden="true" />}</div>
      <h2 id="rel-celebrity-player"><bdi>{player.display_name}</bdi>{isOwnPlayer && <small>أنت</small>}</h2>
      <code dir="ltr">{player.snk_id}</code>
    </div>
    <dl className="rel-celebrity-player-stats">
      <div><dt><Trophy aria-hidden="true" />المركز</dt><dd><bdi>#{counts.format(player.rank)}</bdi></dd></div>
      <div><dt><Target aria-hidden="true" />الإقصاءات</dt><dd><bdi>{counts.format(player.kills)}</bdi></dd></div>
      <div><dt><BarChart3 aria-hidden="true" />النقاط</dt><dd><bdi>{counts.format(player.round_score_micros / 1_000_000)}</bdi></dd></div>
    </dl>
    <div className="rel-celebrity-demo">
      <p>مكاسب نقدية <bdi>{money(splitRoundValue(player.earnings_micros, player.bonus_earnings_micros).cash)}</bdi> · رصيد لعب <bdi>{money(player.bonus_earnings_micros ?? 0)}</bdi></p>
      <small>{demoNotice}</small>
    </div>
    <button className="rel-celebrity-full-ranking" type="button" onClick={onLeaderboard}>عرض المتصدرين<ArrowUpRight aria-hidden="true" /></button>
  </aside>;
}

export function ReleaseChallenges({ account, onOpen, onShowSetup }: ChallengeProps) {
  const [rows, setRows] = useState<Challenger[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [view, setView] = useState<"ranking" | "history">("ranking");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    releaseRequest<{ rows: Challenger[] }>("/api/leaderboard", { signal: request.signal }).then(response => {
      setRows(response.rows.slice(0, 4));
    }).catch(failure => {
      if (!request.signal.aborted) setError(requestMessage(failure));
    });
    return () => request.abort();
  }, [attempt]);

  const selected = rows?.find(row => row.snk_id === selectedId) ?? rows?.[0];
  const kills = rows?.reduce((total, row) => total + row.kills, 0) ?? 0;
  const score = rows?.reduce((total, row) => total + row.round_score_micros, 0) ?? 0;

  function retry() {
    setError("");
    setAttempt(value => value + 1);
  }

  return <section className="rel-celebrity-history" aria-labelledby="rel-celebrity-title">
    <header className="rel-celebrity-header" dir="rtl">
      <span className="release-reward-art rel-celebrity-crown" data-art="crown" aria-hidden="true" />
      <div className="rel-celebrity-banner">
        <div><h1 id="rel-celebrity-title">سجل تحديات المشاهير</h1><span className="rel-challenges-soon">قريباً</span></div>
        <p><LockKeyhole aria-hidden="true" />جولات بث مباشر بدعوة خاصة · ٣٠ لاعباً</p>
      </div>
      {rows !== null && <dl className="rel-celebrity-summary" aria-label="ملخص اللاعبين المعروضين">
        <div><dt>اللاعبون المعروضون</dt><dd><bdi>{counts.format(rows.length)}</bdi></dd></div>
        <div><dt>إجمالي إقصاءاتهم</dt><dd><bdi>{counts.format(kills)}</bdi></dd></div>
        <div><dt>النقاط المحفوظة</dt><dd><bdi>{counts.format(score / 1_000_000)}</bdi></dd></div>
      </dl>}
    </header>

    <div className="rel-celebrity-content">
      <section className="rel-celebrity-rankings" dir="rtl" aria-label="ترتيب سنيكز وسجل التحديات">
        <div className="rel-celebrity-toolbar">
          <div className="rel-celebrity-views" role="group" aria-label="عرض الترتيب أو السجل">
            <button type="button" aria-pressed={view === "ranking"} onClick={() => setView("ranking")}><Trophy aria-hidden="true" />ترتيب سنيكز</button>
            <button type="button" aria-pressed={view === "history"} onClick={() => setView("history")}><History aria-hidden="true" />سجل التحديات</button>
          </div>
          <button type="button" className="rel-celebrity-setup-link" onClick={onShowSetup}><Mic aria-hidden="true" />إنشاء تحدٍّ</button>
        </div>

        {view === "history" ? <div className="rel-celebrity-message">
          <History aria-hidden="true" /><h2>سجل التحديات قريباً</h2><p>ستظهر هنا الجولات والنتائج بعد إطلاق تحديات المشاهير.</p>
        </div> : error ? <div className="rel-celebrity-message" role="alert">
          <p>{error}</p><button className="rel-page-gold" type="button" onClick={retry}>إعادة المحاولة</button>
        </div> : !rows ? <div className="rel-celebrity-message" role="status">جارٍ تحميل ترتيب سنيكز…</div> : !rows.length ? <div className="rel-celebrity-message" role="status">
          <Trophy aria-hidden="true" /><p>يظهر ترتيب سنيكز عند اكتمال أول جولة.</p>
        </div> : <ol className="rel-celebrity-list" aria-label="أول أربعة لاعبين في ترتيب سنيكز">
          {rows.map(player => <li key={player.snk_id}>
            <button className="rel-celebrity-row" type="button" aria-pressed={player.snk_id === selected?.snk_id} aria-controls="rel-celebrity-detail" onClick={() => setSelectedId(player.snk_id)}>
              <span className="rel-celebrity-row-avatar"><RankedAvatar player={player} /><b aria-label={`المركز ${player.rank}`}>{player.rank}</b></span>
              <span className="rel-celebrity-row-player" dir="rtl">
                <strong><bdi>{player.display_name}</bdi></strong>
                <span><Target aria-hidden="true" />{counts.format(player.kills)} إقصاء <span aria-hidden="true">·</span> <bdi>{money(splitRoundValue(player.earnings_micros, player.bonus_earnings_micros).cash)} نقدي</bdi>{(player.bonus_earnings_micros ?? 0) > 0 && <small className="rel-player-bonus">رصيد لعب {money(player.bonus_earnings_micros ?? 0)}</small>}</span>
              </span>
              <span className="rel-celebrity-row-action" dir="rtl"><Eye aria-hidden="true" />التفاصيل</span>
            </button>
          </li>)}
        </ol>}
      </section>

      {view === "ranking" && selected ? <RankDetails player={selected} isOwnPlayer={selected.snk_id === account.snk_id} onLeaderboard={() => onOpen("/leaderboard")} /> :
        <aside className="rel-celebrity-detail rel-celebrity-detail-wait" id="rel-celebrity-detail" dir="rtl">
          {view === "history" ? <LockKeyhole aria-hidden="true" /> : <Trophy aria-hidden="true" />}
          <h2>{view === "history" ? "المشاركة بدعوة خاصة" : "ترتيب سنيكز"}</h2>
          <p>{view === "history" ? "يدعو صانع المحتوى لاعبين من جمهوره للانضمام إلى جولة البث المباشر." : "تظهر هنا تفاصيل اللاعبين من الجولات التجريبية العامة."}</p>
        </aside>}
    </div>
  </section>;
}
