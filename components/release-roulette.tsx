"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Gem, RotateCw } from "lucide-react";
import { balanceNotice, dollars, releaseRequest, requestMessage, type Account, type WalletData } from "@/lib/release-api";
import { arenaSound } from "@/lib/release-audio";

type Prize = { reward_type: string; reward_value: number };
type Catalog = { rewards: Prize[]; spins_remaining: number };
type Spin = Prize & { id: string; spins_remaining: number; wallet: WalletData };

const spinDuration = 10_000;
const revolutions = 7;

function describePrize({ reward_type: type, reward_value: value }: Prize) {
  if (type === "cash") return { art: value > 1 ? "gem" : "coins", label: "رصيد لعب غير قابل للسحب", detail: dollars(value) };
  if (type.startsWith("ticket_")) {
    return { art: "ticket", label: value === 1 ? "تذكرة جولة" : `${value} تذاكر جولات`, detail: dollars(Number(type.slice(7))) };
  }
  return { art: "chest", label: type === "voucher" ? "قسيمة مكافأة" : "مكافأة", detail: value > 1 ? String(value) : "" };
}

function displaySlots(rewards: Prize[]) {
  return rewards.length <= 6 ? [...rewards, ...rewards] : rewards;
}

function makeSegments(count: number) {
  const sweep = 360 / count;
  const fills = Array.from({ length: count }, (_, index) => {
    const color = index % 2 ? "#201411" : "#b31815";
    return `${color} ${index * sweep}deg ${(index + 1) * sweep}deg`;
  });
  return {
    "--wheel-fills": `conic-gradient(from ${-sweep / 2}deg, ${fills.join(", ")})`,
    "--wheel-dividers": `repeating-conic-gradient(from ${-sweep / 2}deg, #edbf5c91 0deg .45deg, transparent .45deg ${sweep}deg)`,
  } as CSSProperties;
}

function animateWheel(wheel: HTMLElement, from: number, to: number, signal: AbortSignal) {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return new Promise<void>(resolve => {
    const started = performance.now();
    let frame = 0;
    const stop = () => {
      cancelAnimationFrame(frame);
      signal.removeEventListener("abort", stop);
      resolve();
    };
    const draw = (now: number) => {
      const progress = Math.min(1, (now - started) / spinDuration);
      if (!reducedMotion || progress === 1) {
        const eased = 1 - (1 - progress) ** 3.2;
        wheel.style.transform = `rotate(${from + (to - from) * eased}deg)`;
      }
      if (progress === 1) stop();
      else frame = requestAnimationFrame(draw);
    };
    signal.addEventListener("abort", stop, { once: true });
    frame = requestAnimationFrame(draw);
  });
}

export function ReleaseRoulette({ account, onWalletUpdate }: { account: Account; onWalletUpdate?: (wallet: WalletData) => void }) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [catalogError, setCatalogError] = useState("");
  const [spinError, setSpinError] = useState("");
  const [spins, setSpins] = useState(account.wallet.spins);
  const [phase, setPhase] = useState<"idle" | "requesting" | "spinning">("idle");
  const [outcome, setOutcome] = useState<{ prize: Prize; index: number } | null>(null);
  const wheel = useRef<HTMLDivElement>(null);
  const rotation = useRef(0);
  const pendingRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<Catalog>("/api/roulette", { signal: controller.signal }).then(response => {
      if (controller.signal.aborted) return;
      if (!response.rewards.length) { setCatalogError("لا توجد جوائز متاحة حالياً."); return; }
      setCatalog(response);
      setSpins(response.spins_remaining);
    }).catch(error => {
      if (!controller.signal.aborted) setCatalogError(requestMessage(error));
    });
    return () => controller.abort();
  }, [account.id, loadAttempt]);

  useEffect(() => () => pendingRequest.current?.abort(), []);

  async function spin() {
    if (!catalog || !wheel.current || !spins || pendingRequest.current) return;
    const controller = new AbortController();
    const disc = wheel.current;
    pendingRequest.current = controller;
    setSpinError("");
    setOutcome(null);
    setPhase("requesting");
    arenaSound("tap");
    try {
      const result = await releaseRequest<Spin>("/api/roulette/spin", { method: "POST", signal: controller.signal });
      if (controller.signal.aborted) return;
      setSpins(result.spins_remaining);
      let rewards = catalog.rewards;
      if (!rewards.some(prize => prize.reward_type === result.reward_type && prize.reward_value === result.reward_value)) {
        // A catalog refreshed during deployment can return a newly added prize.
        rewards = [...rewards, { reward_type: result.reward_type, reward_value: result.reward_value }];
        setCatalog({ rewards, spins_remaining: result.spins_remaining });
      }
      const slots = displaySlots(rewards);
      const index = slots.findIndex(prize => prize.reward_type === result.reward_type && prize.reward_value === result.reward_value);
      const angle = (360 - index * 360 / slots.length) % 360;
      const distance = (angle - rotation.current + 360) % 360;
      setPhase("spinning");
      await animateWheel(disc, rotation.current, rotation.current + revolutions * 360 + distance, controller.signal);
      if (controller.signal.aborted) return;
      rotation.current = angle;
      disc.style.transform = `rotate(${angle}deg)`;
      setOutcome({ prize: result, index });
      if (result.wallet) onWalletUpdate?.(result.wallet);
      arenaSound("win");
    } catch (error) {
      if (!controller.signal.aborted) {
        setSpinError(requestMessage(error));
        // The server may have completed the spin before the connection failed.
        try {
          const current = await releaseRequest<Account>("/api/me", { signal: controller.signal });
          if (!controller.signal.aborted) {
            setSpins(current.wallet.spins);
            onWalletUpdate?.(current.wallet);
          }
        } catch { /* Leave the last confirmed spin count visible. */ }
      }
    } finally {
      if (pendingRequest.current === controller) pendingRequest.current = null;
      if (!controller.signal.aborted) setPhase("idle");
    }
  }

  const busy = phase !== "idle";
  const rewards = catalog?.rewards ?? [];
  const slots = displaySlots(rewards);
  const won = outcome ? describePrize(outcome.prize) : null;
  const featured = rewards.slice(-4);
  const buttonText = catalogError ? "إعادة المحاولة" : phase === "spinning" ? "تدور العجلة…" :
    phase === "requesting" ? "جارٍ تجهيز اللفة…" : !catalog ? "جارٍ التحميل…" : !spins ? "نفدت اللفات" : "ابدأ اللفة";

  return <section className="rel-roulette" aria-labelledby="roulette-title">
    <div className="rel-roulette-wheel" aria-hidden="true" data-spinning={phase === "spinning"}>
      <div className="rel-roulette-metal" />
      <div className="rel-roulette-rim" />
      <div className="rel-roulette-disc" ref={wheel} style={makeSegments(slots.length || 12)}>
        {slots.map((prize, index) => {
          const { art, detail } = describePrize(prize);
          return <div key={`${prize.reward_type}:${prize.reward_value}:${index}`} className="rel-roulette-sector"
            style={{ "--sector-turn": `${index * 360 / slots.length}deg` } as CSSProperties}
            data-selected={outcome?.index === index}>
            <span className="rel-roulette-wedge-reward"><span className="release-reward-art" data-art={art} />{detail && <bdi>{detail}</bdi>}</span>
          </div>;
        })}
      </div>
      <div className="rel-roulette-hub" />
      <span className="rel-roulette-pointer"><Gem /></span>
    </div>

    <div className="rel-roulette-controls">
      <header className="rel-roulette-heading">
        <span className="release-reward-art" data-art="crown" aria-hidden="true" />
        <h1 id="roulette-title">الروليت</h1>
        <p>لفّ واربح مكافآت للعب</p>
      </header>
      <div className="rel-roulette-info">
        <p><span className="release-reward-art" data-art="gift" aria-hidden="true" />جوائز عجلة المكافآت</p>
        <p className="rel-roulette-credit-note">جوائز الرصيد تُضاف رصيد لعب غير قابل للسحب مباشرة. نجوم الجولات التي تلعبها تمنح مكاسب نقدية عند حفظها بالفوز كآخر ناجٍ أو سحب الحلبة.</p>
        <div className="rel-roulette-count"><span>اللفات المجانية المتاحة</span><strong>{spins}</strong></div>
        <div className="rel-roulette-status" role="status" aria-live="polite">
          {catalogError || spinError || (won ? <><span>جائزتك</span> <b>{won.label} {won.detail && <bdi>{won.detail}</bdi>}</b></> :
            phase === "spinning" ? <span>اللفة جارية</span> : <span>اللفة مجانية</span>)}
        </div>
      </div>
      <button type="button" className="rel-roulette-cta" disabled={busy || (!catalogError && (!catalog || spins < 1))} onClick={() => {
        if (catalogError) {
          setCatalogError("");
          setLoadAttempt(current => current + 1);
        } else void spin();
      }}>
        <RotateCw aria-hidden="true" /><span>{buttonText}</span>
      </button>
      <p className="rel-roulette-demo">{balanceNotice(account.mode)}</p>
    </div>

    {featured.length > 0 && <aside className="rel-roulette-prizes" aria-label="أبرز الجوائز">
      <h2><span className="release-reward-art" data-art="crown" aria-hidden="true" />أبرز الجوائز</h2>
      <ul>
        {featured.map(prize => {
          const { art, label, detail } = describePrize(prize);
          return <li key={`${prize.reward_type}:${prize.reward_value}`}><span className="release-reward-art" data-art={art} aria-hidden="true" /><span>{label}</span>{detail && <bdi>{detail}</bdi>}</li>;
        })}
      </ul>
    </aside>}
  </section>;
}
