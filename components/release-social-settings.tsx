"use client";

import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Bell, ChartNoAxesColumnIncreasing, Check, ChevronRight, CircleCheck, Coins, Copy, Eye, Gamepad2, Gift, LogOut, Music2, RotateCw, Settings, Share2, SlidersHorizontal, UserRound, Users, Vibrate, Volume2 } from "lucide-react";
import { readArenaPreferences, saveArenaPreferences, type ArenaPreferences } from "@/lib/arena-preferences";
import { isCrashVibrationEnabled, saveCrashVibration } from "@/lib/crash-vibration";
import { money, releaseRequest, requestMessage, type Account } from "@/lib/release-api";
import { readAudioPreferences, saveAudioPreferences } from "@/lib/release-audio";

type ReferralStats = { code: string; total: number; active: number; commission_micros: number; bonus_commission_micros?: number };

export function ReleaseReferrals({ account }: { account: Account }) {
  const [stats, setStats] = useState<ReferralStats | null>(null);
  const [notice, setNotice] = useState("");
  const code = stats?.code ?? account.referral_code;
  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<ReferralStats>("/api/referrals", { signal: controller.signal }).then(setStats).catch(error => {
      if (!controller.signal.aborted) setNotice(requestMessage(error));
    });
    return () => controller.abort();
  }, []);

  const share = async () => {
    const url = new URL("/register", window.location.origin);
    url.searchParams.set("ref", code);
    try {
      if (navigator.share) {
        await navigator.share({ title: "انضم إليّ في سنيكس", url: url.href });
        setNotice("تمت مشاركة رابط الدعوة.");
      } else {
        await navigator.clipboard.writeText(url.href);
        setNotice("تم نسخ رابط الدعوة.");
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) setNotice("تعذّرت المشاركة. يمكنك نسخ رمز الإحالة.");
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setNotice("تم نسخ رمز الإحالة.");
    } catch {
      setNotice("تعذّر النسخ. يمكنك تحديد الرمز ونسخه يدوياً.");
    }
  };

  return <section className="rel-referrals" aria-label="برنامج الإحالات">
    <header className="rel-page-panel rel-referrals-title" dir="ltr">
      <span className="release-reward-art" data-art="friends" aria-hidden="true" /><div><h1>برنامج الإحالات</h1><p>ادعُ أصدقاءك واربح المكافآت</p></div><span className="release-reward-art" data-art="gift" aria-hidden="true" />
    </header>
    <div className="rel-page-panel rel-referrals-main">
      <div className="rel-referrals-share">
        <div className="rel-referrals-code" dir="rtl">
          <button type="button" className="rel-referrals-copy" onClick={() => void copy()}><Copy />رمز الإحالة الخاص بك</button>
          <code dir="ltr">{code}</code>
        </div>
        <button type="button" className="rel-page-gold" onClick={() => void share()}><Share2 />مشاركة الرابط</button>
      </div>
      <div className="rel-referrals-rewards">
        <h2>مكافآت الإحالة</h2>
        <div className="rel-referrals-reward-grid" dir="ltr">
          <div dir="rtl"><span className="release-reward-art" data-art="coins" aria-hidden="true" /><strong>٣ تذاكر + ٣ لفات</strong><small>عند تسجيل صديق</small></div>
          <ChevronRight className="rel-referrals-chevron" aria-hidden="true" />
          <div dir="rtl"><span className="release-reward-art" data-art="chest" aria-hidden="true" /><strong>٥ تذاكر + ٥ لفات</strong><small>عند تفعيل الإحالة</small></div>
          <ChevronRight className="rel-referrals-chevron" aria-hidden="true" />
          <div dir="rtl"><span className="release-reward-art" data-art="crown" aria-hidden="true" /><strong>٢٠٪ عمولة رصيد لعب</strong><small>من حصة سنيكس المؤهّلة · غير قابلة للسحب</small></div>
        </div>
      </div>
      <p className="rel-referrals-notice" role="status">{notice || "مكافآت الإحالة مخصصة للعب ولا تُسحب مباشرة. مكاسب نجوم الجولات الجديدة نقدية عند حفظها بالفوز كآخر ناجٍ أو سحب الحلبة."}</p>
    </div>
    <div className="rel-page-panel rel-referrals-stats">
      <h2><ChartNoAxesColumnIncreasing aria-hidden="true" />إحصائيات الإحالات</h2>
      <dl dir="ltr">
        <div><Users aria-hidden="true" /><dt>إجمالي الأصدقاء</dt><dd>{stats?.total ?? "—"}</dd></div>
        <div><CircleCheck aria-hidden="true" /><dt>إحالات نشطة</dt><dd>{stats?.active ?? "—"}</dd></div>
        <div><Gift aria-hidden="true" /><dt>رصيد لعب من العمولة</dt><dd>{stats ? money(stats.bonus_commission_micros ?? stats.commission_micros) : "—"}</dd></div>
      </dl>
    </div>
  </section>;
}

type ToggleProps = { icon: ReactNode; label: string; checked: boolean; onToggle: () => void };

function Toggle({ icon, label, checked, onToggle }: ToggleProps) {
  return <button type="button" className="rel-settings-toggle" role="switch" aria-checked={checked} onClick={onToggle}>
    {icon}<span>{label}</span><i aria-hidden="true" />
  </button>;
}

type SliderProps = { icon: ReactNode; label: string; value: number; min: number; max: number; onChange: (value: number) => void };

function Slider({ icon, label, value, min, max, onChange }: SliderProps) {
  const fill = `${(value - min) * 100 / (max - min)}%`;
  return <label className="rel-settings-range">
    {icon}<span>{label}</span><input type="range" dir="ltr" min={min} max={max} step={5} value={value}
      aria-valuetext={`${value}%`} style={{ "--range-fill": fill } as CSSProperties} onChange={event => onChange(event.currentTarget.valueAsNumber)} />
    <output dir="ltr">{value}%</output>
  </label>;
}

export function ReleaseSettings() {
  const [arena, setArena] = useState(readArenaPreferences);
  const [audio, setAudio] = useState(readAudioPreferences);
  const [vibration, setVibration] = useState(isCrashVibrationEnabled);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  function updateArena<K extends keyof ArenaPreferences>(key: K, value: ArenaPreferences[K]) {
    setArena(current => ({ ...current, [key]: value }));
    setNotice("");
  }
  const toggleAudio = (key: keyof typeof audio) => {
    setAudio(current => ({ ...current, [key]: !current[key] }));
    setNotice("");
  };
  const save = () => {
    try {
      saveArenaPreferences(arena);
      saveAudioPreferences(audio);
      saveCrashVibration(vibration);
      setNotice("تم حفظ التغييرات على هذا الجهاز.");
    } catch {
      setNotice("تعذّر حفظ الإعدادات على هذا الجهاز.");
    }
  };
  const logout = async () => {
    setPending(true);
    try {
      await releaseRequest("/api/auth/logout", { method: "POST" });
      window.location.replace("/");
    } catch (error) {
      setNotice(requestMessage(error));
      setPending(false);
    }
  };
  return <section className="rel-settings" aria-labelledby="rel-settings-title">
    <header className="rel-settings-title"><Settings aria-hidden="true" /><h1 id="rel-settings-title">الإعدادات</h1></header>
    <div className="rel-settings-groups">
      <div className="rel-page-panel rel-settings-group">
        <h2><Gamepad2 aria-hidden="true" />إعدادات اللعبة</h2>
        <Slider icon={<Gamepad2 />} label="حجم عصا التوجيه" value={arena.joystickScale} min={80} max={125} onChange={value => updateArena("joystickScale", value)} />
        <Slider icon={<Eye />} label="شفافية عناصر الواجهة" value={arena.hudOpacity} min={60} max={100} onChange={value => updateArena("hudOpacity", value)} />
        <Toggle icon={<Coins />} label="إظهار المقتنيات" checked={arena.showPickups} onToggle={() => updateArena("showPickups", !arena.showPickups)} />
        <Toggle icon={<UserRound />} label="إظهار أسماء اللاعبين" checked={arena.showNames} onToggle={() => updateArena("showNames", !arena.showNames)} />
      </div>
      <div className="rel-page-panel rel-settings-group">
        <h2><SlidersHorizontal aria-hidden="true" />إعدادات إضافية</h2>
        <Toggle icon={<Bell />} label="إشعارات اللعبة" checked={audio.notifications} onToggle={() => toggleAudio("notifications")} />
        <Toggle icon={<RotateCw />} label="تدوير الحلبة تلقائياً" checked={arena.autoRotate} onToggle={() => updateArena("autoRotate", !arena.autoRotate)} />
        <div className="rel-settings-compact">
          <Toggle icon={<Volume2 />} label="المؤثرات" checked={audio.sound} onToggle={() => toggleAudio("sound")} />
          <Toggle icon={<Music2 />} label="الموسيقى" checked={audio.music} onToggle={() => toggleAudio("music")} />
          <Toggle icon={<Vibrate />} label="الاهتزاز" checked={vibration} onToggle={() => { setVibration(current => !current); setNotice(""); }} />
        </div>
      </div>
    </div>
    <footer className="rel-settings-footer">
      <button className="rel-page-gold" type="button" onClick={save}><Check />حفظ التغييرات</button>
      <button className="rel-settings-logout" type="button" disabled={pending} onClick={() => void logout()}><LogOut />تسجيل الخروج</button>
      <p role="status">{notice}</p>
    </footer>
  </section>;
}
