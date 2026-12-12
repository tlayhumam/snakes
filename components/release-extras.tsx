"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Copy, Eye, Gift, Magnet, Zap } from "lucide-react";
import { dollars, money, releaseRequest, requestMessage, type Account } from "@/lib/release-api";

export type ExtraView = "store" | "roulette" | "referrals" | "snake" | "vs-plus";
type Product = { code: string; price_micros: number; units: number };
type Snake = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars" };
type Challenge = { id: string; title: string; participants_count: number; capacity: number; reward_micros: number; invite_enabled: boolean };
const powers = {
  magnet: { title: "المغناطيس", icon: Magnet },
  speed: { title: "دفعة السرعة", icon: Zap },
  camera: { title: "الرؤية الواسعة", icon: Eye },
};

export function ReleaseExtra({ view, account, onOpen }: { view: ExtraView; account: Account; onOpen: (href: string) => void }) {
  const [products, setProducts] = useState<Product[] | null>(null);
  const [balance, setBalance] = useState(account.wallet.balance_micros);
  const [referrals, setReferrals] = useState<{ code: string; total: number; active: number; commission_micros: number } | null>(null);
  const [spins, setSpins] = useState(account.wallet.spins);
  const [snake, setSnake] = useState<Snake | null>(null);
  const [challenges, setChallenges] = useState<Challenge[] | null>(null);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    const error = (reason: unknown) => { if (!controller.signal.aborted) setNotice(requestMessage(reason)); };
    if (view === "store") void releaseRequest<{ items: Product[] }>("/api/store", options).then(response => setProducts(response.items)).catch(error);
    if (view === "referrals") void releaseRequest<NonNullable<typeof referrals>>("/api/referrals", options).then(setReferrals).catch(error);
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

  async function purchase(code: string) {
    const response = await releaseRequest<{ wallet: { balance_micros: number } }>("/api/store/purchase", {
      method: "POST", body: JSON.stringify({ item_code: code, quantity: 1 }),
    });
    setBalance(response.wallet.balance_micros);
    setNotice("أضيفت الميزة إلى مخزونك.");
  }

  async function spin() {
    const response = await releaseRequest<{ reward_type: string; reward_value: number; spins_remaining: number }>("/api/roulette/spin", { method: "POST" });
    setSpins(response.spins_remaining);
    const prize = response.reward_type === "cash" ? dollars(response.reward_value)
      : response.reward_type.startsWith("ticket_") ? "تذكرة جولة " + dollars(Number(response.reward_type.slice(7))) : "قسيمة متجر";
    setNotice("جائزتك " + prize);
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
    {view === "store" && <>
      <p>رصيد المتجر <bdi>{money(balance)}</bdi></p>
      {products?.filter(item => item.code in powers).map(item => {
        const { title, icon: Icon } = powers[item.code as keyof typeof powers];
        return <div className="release-extra-row" key={item.code}><Icon /><strong>{title}</strong><span>{item.units} استخدام</span><button className="release-gold-button" disabled={pending} onClick={() => void run(() => purchase(item.code))}>{money(item.price_micros)}</button></div>;
      })}
      <button className="release-text-button" onClick={() => onOpen("/wallet")}>المحفظة</button>
    </>}
    {view === "roulette" && <div className="release-extra-roulette">
      <div className={"release-roulette-art" + (pending ? " spinning" : "")} aria-hidden="true"><Gift /></div>
      <p>{spins} لفات متاحة</p>
      <button className="release-gold-button" disabled={pending || spins === 0} onClick={() => void run(spin)}>ابدأ اللفة</button>
    </div>}
    {view === "referrals" && referrals && <>
      <div className="release-stat-strip"><div><span>الدعوات</span><b>{referrals.total}</b></div><div><span>الدعوات النشطة</span><b>{referrals.active}</b></div><div><span>العمولة</span><bdi>{money(referrals.commission_micros)}</bdi></div></div>
      <div className="release-extra-row"><code dir="ltr">{referrals.code}</code><button className="release-gold-button" onClick={() => void run(async () => {
        await navigator.clipboard.writeText(window.location.origin + "/register?ref=" + encodeURIComponent(referrals.code));
        setNotice("تم نسخ الرابط.");
      })}><Copy /> نسخ رابط الدعوة</button></div>
    </>}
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
