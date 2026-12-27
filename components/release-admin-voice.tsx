"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, ChevronLeft, ChevronRight, Flag, Mic, MicOff, RefreshCw, Search, ShieldCheck, UserRound, X } from "lucide-react";
import { adminRequest, requestMessage } from "@/lib/release-api";

type VoiceStatus = { enabled: boolean; configured: boolean; available: boolean };
type Person = { id: string; display_name: string; snk_id: string };
type VoiceReport = {
  id: string;
  round_id: string;
  reporter_id: string;
  reporter_name: string;
  reporter_snk_id: string;
  target_id: string;
  target_name: string;
  target_snk_id: string;
  reason: string;
  details: string | null;
  status: "open" | "resolved";
  created_at: string;
  resolved_at: string | null;
};
type VoiceBan = { user_id: string; display_name: string; snk_id: string; reason: string; updated_at: string };
type Reports = { reports: VoiceReport[]; total: number };
type Bans = { bans: VoiceBan[]; total: number };
type SearchResults = { users: Person[]; total: number };
type BanAction = { user: Person; banned: boolean };

const PAGE_SIZE = 12;
const count = new Intl.NumberFormat("ar");
const dateTime = new Intl.DateTimeFormat("ar", { dateStyle: "medium", timeStyle: "short" });
const reasons: Record<string, string> = { abuse: "إساءة لفظية", spam: "إزعاج أو تكرار", harassment: "مضايقة", other: "سبب آخر" };

function formatTime(value: string) {
  const zoned = /(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + "Z";
  const date = new Date(zoned);
  return Number.isNaN(date.getTime()) ? "—" : dateTime.format(date);
}

function useVoiceResource<T>(path: string | null, revision = 0) {
  const key = path ? path + "#" + revision : null;
  const [result, setResult] = useState<{ key: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path || !key) return;
    const controller = new AbortController();
    void adminRequest<T>(path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setResult({ key, data });
    }).catch(error => {
      if (!controller.signal.aborted) setResult({ key, error: requestMessage(error) });
    });
    return () => controller.abort();
  }, [path, key]);
  return { data: result?.key === key ? result.data : undefined, error: result?.key === key ? result.error : undefined };
}

function PersonLabel({ person }: { person: Person }) {
  return <div className="adm-voice-person">
    <span aria-hidden="true"><UserRound size={17} /></span>
    <div><strong dir="auto">{person.display_name}</strong><bdi>{person.snk_id}</bdi></div>
  </div>;
}

function ResourceStatus({ error, onRetry }: { error?: string; onRetry: () => void }) {
  return <div className="adm-activity-empty" role={error ? "alert" : "status"}>
    <p>{error ?? "جارٍ التحميل…"}</p>
    {error && <button type="button" className="adm-button" onClick={onRetry}>إعادة المحاولة</button>}
  </div>;
}

function Pager({ offset, total, onChange }: { offset: number; total: number; onChange: (offset: number) => void }) {
  return <nav className="adm-activity-pager" aria-label="صفحات النتائج">
    <span>{total ? <bdi>{count.format(offset + 1)}–{count.format(Math.min(offset + PAGE_SIZE, total))} / {count.format(total)}</bdi> : "٠ نتائج"}</span>
    <div>
      <button type="button" className="adm-button adm-icon-button" aria-label="الصفحة السابقة" disabled={!offset} onClick={() => onChange(Math.max(offset - PAGE_SIZE, 0))}><ChevronRight /></button>
      <button type="button" className="adm-button adm-icon-button" aria-label="الصفحة التالية" disabled={offset + PAGE_SIZE >= total} onClick={() => onChange(offset + PAGE_SIZE)}><ChevronLeft /></button>
    </div>
  </nav>;
}

function Dialog({ title, children, busy = false, onClose }: { title: string; children: ReactNode; busy?: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => { if (dialog?.open) dialog.close(); };
  }, []);
  return <dialog ref={ref} dir="rtl" className="adm-activity-modal adm-voice-modal" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <header><h2 id={titleId}>{title}</h2><button type="button" className="adm-button adm-icon-button" aria-label="إغلاق" disabled={busy} onClick={onClose}><X /></button></header>
    <div className="adm-activity-modal-body">{children}</div>
  </dialog>;
}

function BanDialog({ action, onClose, onSaved }: { action: BanAction; onClose: () => void; onSaved: () => void }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pending.current) return;
    const cleanReason = reason.trim();
    if (cleanReason.length < 3) { setError("أدخل سبباً واضحاً من ثلاثة أحرف على الأقل."); return; }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await adminRequest(`/api/admin/voice/bans/${encodeURIComponent(action.user.id)}`, {
        method: "PUT", body: JSON.stringify({ banned: action.banned, reason: cleanReason }),
      });
      onSaved();
    } catch (error) {
      setError(requestMessage(error));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };
  return <Dialog title={action.banned ? "حظر المحادثة الصوتية" : "رفع حظر الصوت"} onClose={onClose} busy={busy}>
    <form className="adm-voice-form" onSubmit={event => void save(event)}>
      <PersonLabel person={action.user} />
      <p className="adm-voice-note">{action.banned ? "سيُمنع هذا اللاعب من الانضمام إلى المحادثة الصوتية ويُفصل من الصوت إن كان متصلاً." : "سيتمكن اللاعب من الانضمام إلى المحادثة الصوتية مجدداً."} هذا الإجراء يخص الصوت فقط.</p>
      <label>سبب الإجراء<textarea value={reason} onChange={event => setReason(event.target.value)} minLength={3} maxLength={200} required disabled={busy} placeholder={action.banned ? "اكتب سبب حظر الصوت…" : "اكتب سبب رفع الحظر…"} /></label>
      <small>يُسجّل السبب وحساب المسؤول في سجل التدقيق.</small>
      {error && <p className="adm-activity-error" role="alert">{error}</p>}
      <footer><button type="button" className="adm-button" disabled={busy} onClick={onClose}>إلغاء</button>
        <button type="submit" className={`adm-button ${action.banned ? "adm-voice-danger" : "adm-primary"}`} disabled={busy}>{action.banned ? <MicOff /> : <Mic />}{busy ? "جارٍ الحفظ…" : action.banned ? "تأكيد حظر الصوت" : "تأكيد رفع الحظر"}</button></footer>
    </form>
  </Dialog>;
}

function SearchDialog({ onClose, onPick }: { onClose: () => void; onPick: (person: Person) => void }) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [revision, setRevision] = useState(0);
  const [validation, setValidation] = useState("");
  const { data, error } = useVoiceResource<SearchResults>(query ? `/api/admin/users?${new URLSearchParams({ q: query, limit: "12", offset: "0" })}` : null, revision);
  return <Dialog title="اختيار لاعب لحظر الصوت" onClose={onClose}>
    <form className="adm-voice-search" role="search" onSubmit={event => {
      event.preventDefault();
      const clean = search.trim();
      if (clean.length < 2) { setValidation("أدخل حرفين على الأقل أو رقم SNK للاعب."); return; }
      setValidation(""); setQuery(clean); setRevision(value => value + 1);
    }}>
      <label><span className="sr-only">الاسم أو رقم SNK أو بيانات الاتصال</span><Search size={17} aria-hidden="true" />
        <input type="search" dir="auto" value={search} onChange={event => setSearch(event.target.value)} maxLength={100} placeholder="الاسم أو رقم SNK أو بيانات الاتصال" autoFocus /></label>
      <button type="submit" className="adm-button adm-primary">بحث</button>
    </form>
    {validation && <p className="adm-activity-error" role="alert">{validation}</p>}
    {!query ? <p className="adm-voice-note">ابحث عن حساب اللاعب، ثم اختره لتسجيل حظر المحادثة الصوتية.</p>
      : !data ? <ResourceStatus error={error} onRetry={() => setRevision(value => value + 1)} />
        : data.users.length ? <>
          <ul className="adm-voice-search-results">{data.users.map(person => <li key={person.id}><PersonLabel person={person} />
            <button type="button" className="adm-button" onClick={() => onPick(person)} aria-label={`اختيار ${person.display_name}`}>اختيار</button></li>)}</ul>
          {data.total > data.users.length && <p className="adm-voice-note">تظهر أول ١٢ نتيجة. استخدم الاسم الكامل أو رقم SNK للوصول للحساب المطلوب.</p>}
        </> : <p className="adm-activity-empty">لا توجد حسابات مطابقة.</p>}
  </Dialog>;
}

function ReportDialog({ report, onClose }: { report: VoiceReport; onClose: () => void }) {
  return <Dialog title="تفاصيل بلاغ الصوت" onClose={onClose}>
    <dl className="adm-activity-details">
      <div><dt>صاحب البلاغ</dt><dd><PersonLabel person={{ id: report.reporter_id, display_name: report.reporter_name, snk_id: report.reporter_snk_id }} /></dd></div>
      <div><dt>اللاعب المُبلّغ عنه</dt><dd><PersonLabel person={{ id: report.target_id, display_name: report.target_name, snk_id: report.target_snk_id }} /></dd></div>
      <div><dt>السبب</dt><dd>{reasons[report.reason] ?? "سبب آخر"}</dd></div>
      <div><dt>الحالة</dt><dd>{report.status === "open" ? "بحاجة إلى مراجعة" : "تمت المراجعة"}</dd></div>
      <div><dt>تاريخ البلاغ</dt><dd><time dateTime={report.created_at}>{formatTime(report.created_at)}</time></dd></div>
      {report.resolved_at && <div><dt>تاريخ المراجعة</dt><dd><time dateTime={report.resolved_at}>{formatTime(report.resolved_at)}</time></dd></div>}
      <div className="adm-voice-wide"><dt>تفاصيل اللاعب</dt><dd dir="auto">{report.details || "لم يكتب اللاعب تفاصيل إضافية."}</dd></div>
      <div className="adm-voice-wide"><dt>معرّف الجولة</dt><dd><bdi>{report.round_id}</bdi></dd></div>
      <div className="adm-voice-wide"><dt>معرّف البلاغ</dt><dd><bdi>{report.id}</bdi></dd></div>
    </dl>
    <p className="adm-voice-note">يحتوي البلاغ على بيانات المراجعة المكتوبة فقط؛ لا يتضمن تسجيلاً صوتياً. إغلاق البلاغ لا يحظر اللاعب تلقائياً.</p>
  </Dialog>;
}

export function AdminVoice() {
  const [tab, setTab] = useState<"reports" | "bans">("reports");
  const [reportStatus, setReportStatus] = useState<"open" | "resolved">("open");
  const [reportOffset, setReportOffset] = useState(0);
  const [banOffset, setBanOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [resolving, setResolving] = useState<string[]>([]);
  const pending = useRef(new Set<string>());
  const [report, setReport] = useState<VoiceReport | null>(null);
  const [banAction, setBanAction] = useState<BanAction | null>(null);
  const [searching, setSearching] = useState(false);
  const status = useVoiceResource<VoiceStatus>("/api/admin/voice/status", revision);
  const reports = useVoiceResource<Reports>(`/api/admin/voice/reports?${new URLSearchParams({ status: reportStatus, limit: String(PAGE_SIZE), offset: String(reportOffset) })}`, revision);
  const bans = useVoiceResource<Bans>(`/api/admin/voice/bans?${new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(banOffset) })}`, revision);
  const refresh = () => setRevision(value => value + 1);

  const resolve = async (row: VoiceReport) => {
    if (pending.current.has(row.id)) return;
    pending.current.add(row.id);
    setResolving([...pending.current]);
    setError(""); setNotice("");
    try {
      await adminRequest(`/api/admin/voice/reports/${encodeURIComponent(row.id)}/resolve`, { method: "POST" });
      setNotice("تم تسجيل مراجعة البلاغ. حظر الصوت إجراء مستقل عند الحاجة.");
      if (reports.data?.reports.length === 1 && reportOffset > 0) setReportOffset(value => Math.max(0, value - PAGE_SIZE));
      refresh();
    } catch (error) { setError(requestMessage(error)); }
    finally { pending.current.delete(row.id); setResolving([...pending.current]); }
  };

  const serviceLabel = status.data ? !status.data.configured ? "إعداد الصوت غير مكتمل" : !status.data.enabled ? "المحادثة الصوتية معطّلة" : status.data.available ? "خدمة الصوت متاحة" : "تعذّر الوصول لخدمة الصوت" : null;
  return <div className="adm-voice">
    <header className="adm-page-heading"><div><h1>المحادثة الصوتية</h1><p>مراجعة البلاغات وإدارة صلاحية الانضمام إلى صوت الجولات.</p></div>
      <div className="adm-page-actions"><button type="button" className="adm-button" onClick={refresh}><RefreshCw />تحديث</button>
        <button type="button" className="adm-button adm-primary" onClick={() => setSearching(true)}><MicOff />حظر صوت لاعب</button></div>
    </header>
    <section className="adm-card adm-voice-service" aria-label="حالة المحادثة الصوتية">
      <span className="adm-voice-service-icon" aria-hidden="true"><Mic /></span>
      <div>{serviceLabel ? <strong data-available={status.data?.enabled && status.data.configured && status.data.available} role="status">{serviceLabel}</strong>
        : status.error ? <p role="alert">{status.error}</p> : <p role="status">جارٍ التحقق من خدمة الصوت…</p>}
        <p>حظر الصوت يمنع التحدث والاستماع إلى اللاعبين. حساب اللاعب ورصيده وإمكانية اللعب تبقى كما هي.</p></div>
      <ShieldCheck aria-hidden="true" />
    </section>
    {notice && <p className="adm-activity-success" role="status">{notice}</p>}
    {error && <p className="adm-activity-error" role="alert">{error}</p>}
    <div className="adm-voice-toolbar">
      <div className="adm-periods" role="group" aria-label="نوع السجل">
        <button type="button" aria-pressed={tab === "reports"} onClick={() => setTab("reports")}><Flag size={16} aria-hidden="true" />بلاغات الصوت</button>
        <button type="button" aria-pressed={tab === "bans"} onClick={() => setTab("bans")}><MicOff size={16} aria-hidden="true" />حظر الصوت</button>
      </div>
      {tab === "reports" && <label className="adm-voice-filter">حالة البلاغ<select value={reportStatus} onChange={event => { setReportStatus(event.target.value as "open" | "resolved"); setReportOffset(0); }}>
        <option value="open">بحاجة إلى مراجعة</option><option value="resolved">تمت المراجعة</option>
      </select></label>}
    </div>
    {tab === "reports" ? <section className="adm-activity-card" aria-label="بلاغات المحادثة الصوتية">
      <p className="adm-voice-table-hint">اسحب الجدول أفقياً لعرض جميع التفاصيل والإجراءات.</p>
      {!reports.data ? <ResourceStatus error={reports.error} onRetry={refresh} /> : <>
        {reports.data.reports.length ? <div className="adm-activity-table-scroll"><table className="adm-activity-table adm-voice-table">
          <caption className="sr-only">بلاغات المحادثة الصوتية</caption>
          <thead><tr><th scope="col">اللاعب المُبلّغ عنه</th><th scope="col">صاحب البلاغ</th><th scope="col">السبب</th><th scope="col">التاريخ</th><th scope="col">الإجراءات</th></tr></thead>
          <tbody>{reports.data.reports.map(row => <tr key={row.id}>
            <td><PersonLabel person={{ id: row.target_id, display_name: row.target_name, snk_id: row.target_snk_id }} /></td>
            <td><PersonLabel person={{ id: row.reporter_id, display_name: row.reporter_name, snk_id: row.reporter_snk_id }} /></td>
            <td><strong>{reasons[row.reason] ?? "سبب آخر"}</strong><small className="adm-voice-report-preview" dir="auto">{row.details || "بلا تفاصيل إضافية"}</small></td>
            <td><time dateTime={row.created_at}>{formatTime(row.created_at)}</time></td>
            <td><div className="adm-voice-row-actions">
              <button type="button" className="adm-button" onClick={() => setReport(row)}>التفاصيل</button>
              {row.status === "open" && <button type="button" className="adm-button" disabled={resolving.includes(row.id)} onClick={() => void resolve(row)}><Check />{resolving.includes(row.id) ? "جارٍ الحفظ…" : "إغلاق البلاغ"}</button>}
              <button type="button" className="adm-button adm-voice-danger" onClick={() => setBanAction({ user: { id: row.target_id, display_name: row.target_name, snk_id: row.target_snk_id }, banned: true })}><MicOff />حظر الصوت</button>
            </div></td>
          </tr>)}</tbody>
        </table></div> : <p className="adm-activity-empty">{reportStatus === "open" ? "لا توجد بلاغات صوت تحتاج إلى مراجعة." : "لا توجد بلاغات صوت تمت مراجعتها."}</p>}
        <Pager offset={reportOffset} total={reports.data.total} onChange={setReportOffset} />
      </>}
    </section> : <section className="adm-activity-card" aria-label="اللاعبون المحظورون من الصوت">
      <p className="adm-voice-table-hint">اسحب الجدول أفقياً لعرض جميع التفاصيل والإجراءات.</p>
      {!bans.data ? <ResourceStatus error={bans.error} onRetry={refresh} /> : <>
        {bans.data.bans.length ? <div className="adm-activity-table-scroll"><table className="adm-activity-table adm-voice-table">
          <caption className="sr-only">حظر المحادثة الصوتية النشط</caption>
          <thead><tr><th scope="col">اللاعب</th><th scope="col">سبب الحظر</th><th scope="col">آخر إجراء</th><th scope="col">الإجراءات</th></tr></thead>
          <tbody>{bans.data.bans.map(row => <tr key={row.user_id}>
            <td><PersonLabel person={{ id: row.user_id, display_name: row.display_name, snk_id: row.snk_id }} /></td>
            <td className="adm-voice-ban-reason" dir="auto">{row.reason}</td><td><time dateTime={row.updated_at}>{formatTime(row.updated_at)}</time></td>
            <td><button type="button" className="adm-button" onClick={() => setBanAction({ user: { id: row.user_id, display_name: row.display_name, snk_id: row.snk_id }, banned: false })}><Mic />رفع حظر الصوت</button></td>
          </tr>)}</tbody>
        </table></div> : <p className="adm-activity-empty">لا يوجد لاعبون محظورون من المحادثة الصوتية.</p>}
        <Pager offset={banOffset} total={bans.data.total} onChange={setBanOffset} />
      </>}
    </section>}
    <p className="adm-voice-note">تُحفظ إجراءات الإشراف في سجل التدقيق. تتم مراجعة البلاغات بناءً على بياناتها؛ لا تُسجّل المحادثات الصوتية.</p>
    {report && <ReportDialog report={report} onClose={() => setReport(null)} />}
    {searching && <SearchDialog onClose={() => setSearching(false)} onPick={user => { setSearching(false); setBanAction({ user, banned: true }); }} />}
    {banAction && <BanDialog action={banAction} onClose={() => setBanAction(null)} onSaved={() => {
      setNotice(banAction.banned ? `تم حظر المحادثة الصوتية لحساب ${banAction.user.display_name}.` : `تم رفع حظر الصوت عن حساب ${banAction.user.display_name}.`);
      setError("");
      if (!banAction.banned && bans.data?.bans.length === 1 && banOffset > 0) setBanOffset(value => Math.max(0, value - PAGE_SIZE));
      setBanAction(null); refresh();
    }} />}
  </div>;
}
