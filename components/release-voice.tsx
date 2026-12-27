"use client";

import { Flag, Headphones, LoaderCircle, LogOut, Mic, MicOff, Radio, UsersRound, Volume2, VolumeX, X } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type PointerEvent } from "react";
import { releaseRequest } from "@/lib/release-api";
import { loadVoiceAdapter } from "@/lib/voice-livekit";
import { VoiceSession, voiceError, type VoiceBinding, type VoiceToken } from "@/lib/voice-session";

type Config = { enabled: boolean; reason?: string };
type ReportReason = "abuse" | "spam" | "harassment" | "other";
const reasons: Record<ReportReason, string> = { abuse: "ألفاظ مسيئة", spam: "إزعاج أو ضوضاء", harassment: "مضايقة", other: "سبب آخر" };

export function ReleaseVoice({ binding, waiting }: { binding: VoiceBinding; waiting: boolean }) {
  const [session] = useState(() => new VoiceSession(binding, {
    token: (seat, signal) => releaseRequest<VoiceToken>("/api/voice/token", { method: "POST", body: JSON.stringify(seat), signal }),
    adapter: loadVoiceAdapter,
    leave: seat => releaseRequest("/api/voice/leave", { method: "POST", body: JSON.stringify(seat), keepalive: true }),
  }));
  const voice = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
  const [config, setConfig] = useState<Config | null>(null);
  const [open, setOpen] = useState(false);
  const [pushToTalk, setPushToTalk] = useState(false);
  const [reportTarget, setReportTarget] = useState<string | null>(null);
  const [reportReason, setReportReason] = useState<ReportReason>("abuse");
  const [reportDetails, setReportDetails] = useState("");
  const [reportMessage, setReportMessage] = useState("");
  const [reportPending, setReportPending] = useState(false);
  const host = useRef<HTMLDivElement>(null);
  const reportBusy = useRef(false);
  const mounted = useRef(true);
  const connected = voice.status === "connected" || voice.status === "reconnecting";
  const joining = voice.status === "joining";

  useEffect(() => {
    mounted.current = true;
    session.activate();
    const request = new AbortController();
    void releaseRequest<Config>("/api/voice/config", { signal: request.signal }).then(value => { if (!request.signal.aborted) setConfig(value); }).catch(() => {
      if (!request.signal.aborted) setConfig({ enabled: false, reason: "المحادثة الصوتية غير متاحة الآن. يمكنك متابعة اللعب." });
    });
    return () => { mounted.current = false; request.abort(); session.dispose(); };
  }, [session]);

  useEffect(() => {
    const release = () => { if (pushToTalk) void session.setMicrophone(false); };
    const visibility = () => { if (document.hidden) void session.setMicrophone(false); };
    const down = (event: KeyboardEvent) => {
      if (!pushToTalk || voice.status !== "connected" || event.code !== "KeyV") return;
      if (event.target instanceof HTMLElement && (event.target.matches("input,textarea,select") || event.target.isContentEditable)) return;
      event.preventDefault();
      if (!event.repeat) void session.setMicrophone(true);
    };
    const up = (event: KeyboardEvent) => { if (pushToTalk && event.code === "KeyV") void session.setMicrophone(false); };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", release);
    window.addEventListener("pagehide", release);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", release);
      window.removeEventListener("pagehide", release);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [pushToTalk, session, voice.status]);

  useEffect(() => {
    if (!open) return;
    const outside = (event: globalThis.PointerEvent) => {
      if (event.target instanceof Node && !host.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);

  const microphoneClick = () => {
    if (!connected) { setOpen(true); return; }
    if (!pushToTalk) void session.setMicrophone(!voice.microphone);
  };
  const startTalk = (event: PointerEvent<HTMLButtonElement>) => {
    if (!pushToTalk || voice.status !== "connected") return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    void session.setMicrophone(true);
  };
  const stopTalk = () => { if (pushToTalk) void session.setMicrophone(false); };
  const speakerClick = () => {
    if (!connected) { if (config?.enabled) void session.join(); else setOpen(true); return; }
    void session.setListening(voice.playbackBlocked ? true : !voice.listening);
  };
  const sendReport = async () => {
    if (!reportTarget || reportBusy.current) return;
    reportBusy.current = true;
    setReportPending(true);
    setReportMessage("");
    try {
      await releaseRequest("/api/voice/reports", {
        method: "POST", body: JSON.stringify({ round_id: binding.round_id, target_participant_id: reportTarget, reason: reportReason, details: reportDetails.trim() }),
      });
      if (mounted.current) { setReportTarget(null); setReportMessage("تم إرسال البلاغ للمراجعة."); setReportDetails(""); }
    } catch (error) {
      if (mounted.current) setReportMessage(voiceError(error, "تعذّر إرسال البلاغ الآن. حاول مجدداً."));
    } finally {
      reportBusy.current = false;
      if (mounted.current) setReportPending(false);
    }
  };
  const statusText = joining ? "جارٍ الانضمام للصوت…" : voice.status === "reconnecting" ? "جارٍ استعادة الاتصال الصوتي…"
    : connected ? "متصل بصوت الجولة" : config === null ? "جارٍ التحقق من الصوت…" : config.enabled ? "المحادثة الصوتية اختيارية" : config.reason || "المحادثة الصوتية غير متاحة الآن";
  const microphoneLabel = !connected ? "إعدادات الميكروفون والانضمام للصوت" : pushToTalk ? "اضغط مطولاً للتحدث" : voice.microphone ? "إيقاف الميكروفون" : "تشغيل الميكروفون";
  const speakerLabel = !connected ? "الانضمام للاستماع إلى اللاعبين" : voice.playbackBlocked ? "اضغط لتشغيل صوت اللاعبين" : voice.listening ? "كتم صوت اللاعبين" : "الاستماع إلى اللاعبين";

  return <div ref={host} className="rel-voice" data-waiting={waiting} dir="rtl" onKeyDown={event => {
    if (event.key === "Escape") {
      setOpen(false);
      event.stopPropagation();
      return;
    }
    const target = event.target;
    const editing = target instanceof HTMLElement && (target.matches("input,textarea,select") || target.isContentEditable);
    const inPanel = target instanceof HTMLElement && target.closest(".rel-voice-panel");
    // Toolbar focus must not trap steering. Form/navigation keys stay local to
    // the popover, and Space/Enter activate voice buttons without buying boost.
    if (editing || event.defaultPrevented || event.code === "Space" || event.code === "Enter" || (inPanel && event.code !== "KeyV")) event.stopPropagation();
  }}>
    <div className="rel-voice-controls" role="group" aria-label="المحادثة الصوتية">
      <button type="button" className="rel-voice-control" aria-label={microphoneLabel} title={microphoneLabel} aria-pressed={voice.microphone} aria-busy={voice.microphonePending}
        disabled={joining || (!pushToTalk && voice.microphonePending)} data-hold={pushToTalk} aria-keyshortcuts={pushToTalk ? "V" : undefined}
        onClick={microphoneClick} onPointerDown={startTalk} onPointerUp={stopTalk} onPointerCancel={stopTalk} onLostPointerCapture={stopTalk} onBlur={stopTalk}
        onKeyDown={event => { if (pushToTalk && connected && (event.code === "KeyV" || event.code === "Enter")) { event.preventDefault(); if (!event.repeat) void session.setMicrophone(true); } }}
        onKeyUp={event => { if (pushToTalk && (event.code === "KeyV" || event.code === "Enter")) { event.preventDefault(); stopTalk(); } }}>
        {voice.microphonePending ? <LoaderCircle className="rel-voice-loading" /> : voice.microphone ? <Mic /> : <MicOff />}
        {pushToTalk && <span className="rel-voice-hold-dot" aria-hidden="true" />}
      </button>
      <button type="button" className="rel-voice-control" aria-label={speakerLabel} title={speakerLabel} aria-pressed={connected && voice.listening} aria-busy={joining} disabled={joining}
        data-playback-blocked={connected && voice.listening && voice.playbackBlocked} onClick={speakerClick}>
        {joining ? <LoaderCircle className="rel-voice-loading" /> : connected && voice.listening ? <Volume2 /> : <VolumeX />}
      </button>
      <button type="button" className="rel-voice-control rel-voice-roster-button" aria-label="لاعبو المحادثة الصوتية وإعداداتها" title="صوت الجولة" aria-expanded={open} aria-controls="arena-voice-panel"
        data-connected={connected} onClick={() => setOpen(value => !value)}><UsersRound /><span>{connected ? voice.peers.length + 1 : "·"}</span></button>
    </div>
    {open && <section className="rel-voice-panel" id="arena-voice-panel" role="dialog" aria-modal="false" aria-labelledby="arena-voice-title">
      <header><div><Headphones aria-hidden="true" /><h2 id="arena-voice-title">صوت الجولة</h2></div><button type="button" aria-label="إغلاق إعدادات الصوت" onClick={() => setOpen(false)}><X /></button></header>
      <div className="rel-voice-panel-body">
        <p className="rel-voice-connection" data-connected={connected} role="status"><i aria-hidden="true" />{statusText}</p>
        {!connected && <>
          <p>تحدّث مع اللاعبين من الانتظار وحتى نهاية مشاركتك. يبدأ الاتصال والميكروفون مغلق.</p>
          <button type="button" className="rel-voice-join" disabled={!config?.enabled || joining} onClick={() => void session.join()}>{joining ? "جارٍ الاتصال…" : "انضمام للصوت"}<Headphones /></button>
        </>}
        {connected && <>
          {voice.listening && voice.playbackBlocked && <button type="button" className="rel-voice-playback" onClick={() => void session.setListening(true)}>اضغط لتشغيل صوت اللاعبين <Volume2 /></button>}
          <label className="rel-voice-volume"><Volume2 aria-hidden="true" /><span>صوت اللاعبين</span><input aria-label="مستوى صوت اللاعبين" type="range" min="0" max="100" value={Math.round(voice.volume * 100)} onChange={event => session.setVolume(Number(event.target.value) / 100)} /><bdi>{Math.round(voice.volume * 100)}%</bdi></label>
          <label className="rel-voice-ptt"><Radio aria-hidden="true" /><span>اضغط مطولاً للتحدث</span><input type="checkbox" checked={pushToTalk} onChange={event => { void session.setMicrophone(false); setPushToTalk(event.target.checked); }} /></label>
          <div className="rel-voice-you"><span><i data-speaking={voice.microphone} aria-hidden="true" />أنت</span><small>{voice.microphone ? "الميكروفون يعمل" : pushToTalk ? "اضغط مطولاً أو استخدم V للتحدث" : "الميكروفون مغلق"}</small></div>
          <ul className="rel-voice-peers" aria-label="اللاعبون المتصلون بالصوت">
            {voice.peers.map(peer => {
              const muted = voice.muted.includes(peer.id);
              return <li key={peer.id} data-speaking={peer.speaking && !muted && voice.listening}>
                <span className="rel-voice-peer-name"><i aria-hidden="true" /><bdi>{peer.name}</bdi><small>{muted ? "مكتوم لديك" : !peer.microphone ? "الميكروفون مغلق" : peer.speaking ? "يتحدث" : "متصل"}</small></span>
                <button type="button" aria-label={`${muted ? "إلغاء كتم" : "كتم"} ${peer.name}`} aria-pressed={muted} onClick={() => session.toggleMuted(peer.id)}>{muted ? <VolumeX /> : <Volume2 />}</button>
                <button type="button" aria-label={`الإبلاغ عن ${peer.name}`} onClick={() => { setReportTarget(peer.id); setReportMessage(""); }}><Flag /></button>
              </li>;
            })}
          </ul>
          {voice.peers.length === 0 && <p className="rel-voice-empty">لا يوجد لاعب آخر متصل بالصوت بعد. اللاعبون الآليون لا يتحدثون.</p>}
          <button type="button" className="rel-voice-leave" onClick={() => { stopTalk(); void session.leave(); }}><LogOut />مغادرة المحادثة الصوتية</button>
        </>}
        {voice.error && <p className="rel-voice-error" role="alert">{voice.error}</p>}
        {reportTarget && <form className="rel-voice-report" onSubmit={event => { event.preventDefault(); void sendReport(); }}>
          <h3>الإبلاغ عن لاعب</h3>
          <label>سبب البلاغ<select value={reportReason} onChange={event => setReportReason(event.target.value as ReportReason)} disabled={reportPending}>{Object.entries(reasons).map(([value, name]) => <option value={value} key={value}>{name}</option>)}</select></label>
          <label>تفاصيل إضافية (اختياري)<textarea maxLength={500} value={reportDetails} onChange={event => setReportDetails(event.target.value)} disabled={reportPending} rows={2} /></label>
          <div><button type="submit" disabled={reportPending}>{reportPending ? "جارٍ الإرسال…" : "إرسال البلاغ"}</button><button type="button" disabled={reportPending} onClick={() => setReportTarget(null)}>إلغاء</button></div>
        </form>}
        {reportMessage && <p className="rel-voice-report-message" role="status">{reportMessage}</p>}
        <p className="rel-voice-note">الصوت للاعبي هذه الجولة فقط. تتوقف المحادثة عند الإقصاء أو السحب أو المغادرة. مستوى الصوت هنا مستقل عن الموسيقى ومؤثرات اللعبة.</p>
      </div>
    </section>}
  </div>;
}
