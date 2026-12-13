"use client";

import { useEffect, useState, type FormEvent } from "react";
import { money, releaseRequest, requestMessage, type Account } from "@/lib/release-api";

export type ExtraView = "snake" | "vs-plus";
type Snake = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars" };
type Challenge = { id: string; title: string; participants_count: number; capacity: number; reward_micros: number; invite_enabled: boolean };

export function ReleaseExtra({ view, account }: { view: ExtraView; account: Account }) {
  const [snake, setSnake] = useState<Snake | null>(null);
  const [challenges, setChallenges] = useState<Challenge[] | null>(null);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    const error = (reason: unknown) => { if (!controller.signal.aborted) setNotice(requestMessage(reason)); };
    if (view === "snake") void releaseRequest<{ snake: Snake }>("/api/profile", options).then(response => setSnake(response.snake)).catch(error);
    if (view === "vs-plus") void loadChallenges(options).catch(error);
    return () => controller.abort();
  }, [view]);

  async function loadChallenges(options?: RequestInit) {
    const response = await releaseRequest<{ challenges: Challenge[] }>("/api/vs/challenges", options);
    setChallenges(response.challenges);
  }

  async function run(task: () => Promise<void>) {
    setPending(true);
    setNotice("");
    try { await task(); } catch (reason) { setNotice(requestMessage(reason)); }
    finally { setPending(false); }
  }

  function createChallenge(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void run(async () => {
      await releaseRequest("/api/vs/challenges", { method: "POST", body: JSON.stringify({
        title: data.get("title"), creator_platform_id: data.get("id"), reward_cents: Math.round(Number(data.get("reward")) * 100), invite_enabled: true,
      }) });
      await loadChallenges();
      setNotice("تم إنشاء التحدي التجريبي.");
    });
  }

  return <div className="release-auth-body release-extra">
    {view === "snake" && snake && <form className="release-auth-form" onSubmit={(event) => {
      event.preventDefault();
      void run(async () => {
        await releaseRequest("/api/profile/snake", { method: "PATCH", body: JSON.stringify(snake) });
        setNotice("تم حفظ التصميم.");
      });
    }}>
      <label>لون الثعبان<input type="color" value={snake.primary} onChange={event => setSnake({ ...snake, primary: event.target.value })} /></label>
      <label>لون الزخرفة<input type="color" value={snake.secondary} onChange={event => setSnake({ ...snake, secondary: event.target.value })} /></label>
      <label>النمط<select value={snake.pattern} onChange={event => setSnake({ ...snake, pattern: event.target.value as Snake["pattern"] })}><option value="dots">نقاط</option><option value="bands">شرائط</option><option value="stars">نجوم</option></select></label>
      <button className="release-gold-button" disabled={pending}>حفظ التصميم</button>
    </form>}
    {view === "vs-plus" && <>
      <form className="release-auth-form" onSubmit={createChallenge}>
        <label>عنوان التحدي<input name="title" minLength={3} maxLength={120} required /></label>
        <label>معرّف القناة<input name="id" minLength={2} maxLength={80} required /></label>
        <label>الجائزة التجريبية بالدولار<input type="number" name="reward" min="1" max="10000" step=".01" required /></label>
        <button className="release-gold-button" disabled={pending}>إنشاء تحدٍّ</button>
      </form>
      {challenges?.map(challenge => <div className="release-extra-row" key={challenge.id}><strong>{challenge.title}</strong><bdi>{challenge.participants_count}/{challenge.capacity}</bdi><bdi>{money(challenge.reward_micros)}</bdi>
        {challenge.invite_enabled && <button className="release-gold-button" disabled={pending || challenge.participants_count >= challenge.capacity} onClick={() => void run(async () => {
          await releaseRequest("/api/vs/challenges/" + challenge.id + "/join", { method: "POST", body: JSON.stringify({ platform_id: account.snk_id }) });
          await loadChallenges();
          setNotice("انضممت إلى التحدي.");
        })}>انضمام</button>}
      </div>)}
    </>}
    {notice && <p className="release-inline-notice" role="status">{notice}</p>}
    <p className="release-lobby-note">رصيد تجريبي — بلا قيمة نقدية</p>
  </div>;
}
