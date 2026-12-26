"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Activity, ArrowDownToLine, ArrowUpFromLine, Banknote, CalendarDays, Coins, RefreshCw, SlidersHorizontal, Users, Wallet } from "lucide-react";
import { money, adminRequest, requestMessage } from "@/lib/release-api";

const periods = { week: "هذا الأسبوع", month: "هذا الشهر", all: "كل الوقت" } as const;
type Period = keyof typeof periods;
type Amounts = {
  revenue_micros: number; entry_share_micros: number; game_fund_micros: number; shop_revenue_micros: number;
  promo_manual_credits_micros?: number; promo_manual_debits_micros?: number; promo_player_payouts_micros?: number;
  promo_entries_micros?: number; promo_game_fund_micros?: number; promo_face_value_cost_micros?: number;
  promo_cost_micros: number; player_payouts_micros: number; paid_entries_micros: number; withdrawal_fees_micros: number;
  archived_entry_share_micros: number; archived_ticket_funding_micros: number;
  round_void_adjustment_micros: number; other_revenue_adjustment_micros: number;
  entries_count: number; paid_entries_count: number; demo_deposits_micros: number; demo_deposits_count: number;
  archived_entries_count: number; paid_entries_gross_micros: number; paid_entries_refund_micros: number;
  hosted_deposits_micros: number; hosted_deposits_count: number; approved_withdrawals_micros: number;
  approved_withdrawals_count: number; withdrawal_requests_count: number; new_users_count: number;
  rounds_count: number; completed_rounds_count: number; manual_credits_micros: number; manual_debits_micros: number;
};
type Movement = { date: string; revenue_micros: number; player_payouts_micros: number };
type OverviewData = {
  mode?: "demo" | "live";
  period: Period;
  period_start: string | null;
  period_end: string;
  capital: { bonus_available_micros?: number; demo_wallet_micros: number; available_micros: number; locked_micros: number; hosted_deposit_micros: number };
  totals: Amounts;
  active: { users_count: number; rounds_count: number; pending_withdrawals_count: number; pending_withdrawals_micros: number };
  trend: Movement[];
};
type OverviewResult = { data?: OverviewData; error?: string };

const number = new Intl.NumberFormat("ar");
const dateFormat = new Intl.DateTimeFormat("ar", { day: "numeric", month: "short", timeZone: "UTC", calendar: "gregory" });
const reportTime = new Intl.DateTimeFormat("ar", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit",
  timeZone: "UTC", calendar: "gregory", hourCycle: "h23",
});
const amount = (micros: number) => micros < 0 ? "−" + money(-micros) : money(micros);
const signedAmount = (micros: number) => micros > 0 ? "+" + amount(micros) : amount(micros);
const dateLabel = (datetime: string) => dateFormat.format(new Date(datetime));
const REFRESH_INTERVAL_MS = 30_000;
const REQUEST_TIMEOUT_MS = 12_000;

function Metric({ label, value, note, icon, tone }: {
  label: string; value: string; note: string; icon: ReactNode; tone?: "gold" | "green" | "blue" | "pink";
}) {
  return <article className="adm-card adm-metric" data-tone={tone}>
    <div><span className="adm-metric-icon">{icon}</span><h2>{label}</h2></div>
    <strong><bdi>{value}</bdi></strong>
    <p>{note}</p>
  </article>;
}

function Rows({ rows }: { rows: { label: string; value: string; bold?: boolean }[] }) {
  return <dl className="adm-rows">{rows.map(row => <div key={row.label} data-total={row.bold || undefined}>
    <dt>{row.label}</dt><dd><bdi>{row.value}</bdi></dd>
  </div>)}</dl>;
}

function MovementChart({ entries, period }: { entries: Movement[]; period: Period }) {
  const [picked, setPicked] = useState("");
  const displayed = entries.find(entry => entry.date === picked) ?? entries.at(-1);
  const ceiling = Math.max(1, ...entries.flatMap(entry => [Math.abs(entry.revenue_micros), entry.player_payouts_micros]));
  const hasActivity = entries.some(entry => entry.revenue_micros !== 0 || entry.player_payouts_micros !== 0);
  return <section className="adm-card adm-movement" aria-labelledby="admin-movement-title">
    <div className="adm-section-heading">
      <div><h2 id="admin-movement-title">الإيراد وأرباح اللاعبين</h2><p>{period === "all" ? "آخر 30 يوماً · UTC" : "التوزيع اليومي · UTC"}</p></div>
      {displayed && <label className="adm-date-select"><CalendarDays aria-hidden="true" /><select aria-label="عرض بيانات يوم" value={displayed.date} onChange={event => setPicked(event.target.value)}>
        {entries.map(entry => <option key={entry.date} value={entry.date}>{dateLabel(entry.date)}</option>)}
      </select></label>}
    </div>
    {hasActivity ? <>
      <div className="adm-chart" aria-hidden="true" dir="ltr">
        {entries.map(entry => <div className="adm-chart-bucket" data-selected={entry.date === displayed?.date} key={entry.date}>
          <div className="adm-chart-positive">
            <span data-series="revenue" style={{ height: Math.max(0, entry.revenue_micros / ceiling * 100) + "%" }} />
            <span data-series="payouts" style={{ height: entry.player_payouts_micros / ceiling * 100 + "%" }} />
          </div>
          <div className="adm-chart-negative">
            <span data-series="revenue" style={{ height: Math.max(0, -entry.revenue_micros / ceiling * 100) + "%" }} />
          </div>
        </div>)}
      </div>
      <div className="adm-chart-labels" dir="ltr" aria-hidden="true"><span>{dateLabel(entries[0].date)}</span><span>{dateLabel(entries[entries.length - 1].date)}</span></div>
    </> : <div className="adm-chart-empty"><Activity aria-hidden="true" /><p>لا يوجد إيراد أو أرباح مسجّلة خلال الفترة المعروضة.</p></div>}
    {displayed && <div className="adm-chart-key" aria-live="polite">
      <span data-series="revenue">صافي الإيراد <bdi>{amount(displayed.revenue_micros)}</bdi></span>
      <span data-series="payouts">أرباح اللاعبين <bdi>{amount(displayed.player_payouts_micros)}</bdi></span>
    </div>}
  </section>;
}

type MatchmakingConfig = { min_round_players: number; bot_fill_enabled?: boolean };
function AdminMatchmaking() {
  const [minimum, setMinimum] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [botFillEnabled, setBotFillEnabled] = useState(false);
  const [draftBotFill, setDraftBotFill] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    adminRequest<MatchmakingConfig>("/api/admin/config/matchmaking", { signal: controller.signal }).then(config => {
      if (controller.signal.aborted) return;
      setMinimum(config.min_round_players);
      setDraft(String(config.min_round_players));
      setBotFillEnabled(config.bot_fill_enabled === true);
      setDraftBotFill(config.bot_fill_enabled === true);
    }).catch(error => {
      if (!controller.signal.aborted) setMessage({ text: requestMessage(error), error: true });
    });
    return () => controller.abort();
  }, [attempt]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const players = Number(draft);
    if (!Number.isInteger(players) || players < 2 || players > 30) {
      setMessage({ text: "أدخل عدداً صحيحاً من 2 إلى 30.", error: true });
      return;
    }
    setMessage(null);
    setSaving(true);
    try {
      const config = await adminRequest<MatchmakingConfig>("/api/admin/config/matchmaking", {
        method: "PATCH", body: JSON.stringify({ min_round_players: players, bot_fill_enabled: draftBotFill }),
      });
      setMinimum(config.min_round_players);
      setDraft(String(config.min_round_players));
      setBotFillEnabled(config.bot_fill_enabled === true);
      setDraftBotFill(config.bot_fill_enabled === true);
      setMessage({ text: "تم حفظ إعدادات المطابقة لقوائم الانتظار الجديدة.", error: false });
    } catch (error) {
      setMessage({ text: requestMessage(error), error: true });
    } finally { setSaving(false); }
  }

  return <section className="adm-card adm-matchmaking" aria-labelledby="admin-matchmaking-title">
    <div>
      <h2 id="admin-matchmaking-title"><SlidersHorizontal aria-hidden="true" />إعدادات المطابقة</h2>
      <p>عند إيقاف الملء الآلي، تبدأ مهلة الانتظار بعد اكتمال الحد الأدنى من اللاعبين الحقيقيين.</p>
      <p>التغييرات لقوائم الانتظار الجديدة فقط؛ القوائم والجولات المفتوحة تُكمل بإعداداتها المحفوظة.</p>
    </div>
    {minimum !== null ? <form onSubmit={save} aria-busy={saving}>
      <label>الحد الأدنى للاعبين<input type="number" dir="ltr" min={2} max={30} step={1} required value={draft} onChange={event => setDraft(event.target.value)} disabled={saving} /></label>
      <label className="adm-matchmaking-bot"><input type="checkbox" checked={draftBotFill} onChange={event => setDraftBotFill(event.target.checked)} disabled={saving} /><span>ملء جولات <bdi>0.01$</bdi> بلاعبين آليين<small>مهلة 15 ثانية من أول لاعب حقيقي، ثم استكمال العدد إلى الحد الأدنى فقط. الفئات الأخرى للاعبين الحقيقيين.</small></span></label>
      <button type="submit" className="adm-button adm-primary" disabled={saving || (Number(draft) === minimum && draftBotFill === botFillEnabled)}>{saving ? "جارٍ الحفظ…" : "حفظ الإعدادات"}</button>
    </form> : message ? <button type="button" className="adm-button" onClick={() => { setMessage(null); setAttempt(value => value + 1); }}>إعادة التحميل</button>
      : <p role="status">جارٍ تحميل الإعداد…</p>}
    {message && <p className="adm-settings-status" data-error={message.error} role={message.error ? "alert" : "status"}>{message.text}</p>}
  </section>;
}

export function AdminOverview() {
  const [period, setPeriod] = useState<Period>("month");
  const [reports, setReports] = useState<Partial<Record<Period, OverviewResult>>>({});
  const [attempt, setAttempt] = useState(0);
  const { data: overview, error } = reports[period] ?? {};

  useEffect(() => {
    const path = "/api/admin/overview?" + new URLSearchParams({ period });
    let activeRequest: AbortController | undefined;

    async function load() {
      if (document.hidden || activeRequest) return;
      const request = new AbortController();
      activeRequest = request;
      let timedOut = false;
      const timeout = window.setTimeout(() => {
        timedOut = true;
        request.abort();
      }, REQUEST_TIMEOUT_MS);

      try {
        const data = await adminRequest<OverviewData>(path, { signal: request.signal });
        if (activeRequest !== request) return;
        if (timedOut) throw new Error("Report request timed out.");
        if (data.period !== period) throw new Error("Unexpected report period.");
        setReports(previous => ({ ...previous, [period]: { data } }));
      } catch (failure) {
        if (activeRequest !== request) return;
        const error = timedOut ? "انتهت مهلة الاتصال بالخادم." : requestMessage(failure);
        setReports(previous => ({ ...previous, [period]: { data: previous[period]?.data, error } }));
      } finally {
        window.clearTimeout(timeout);
        if (activeRequest === request) activeRequest = undefined;
      }
    }

    function cancel() {
      const request = activeRequest;
      activeRequest = undefined;
      request?.abort();
    }

    function visibilityChanged() {
      if (document.hidden) cancel();
      else void load();
    }

    void load();
    const interval = window.setInterval(() => void load(), REFRESH_INTERVAL_MS);
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", visibilityChanged);
      cancel();
    };
  }, [period, attempt]);

  const refresh = () => setAttempt(value => value + 1);

  return <>
    <div className="adm-page-heading">
      <div>
        <h1>نظرة عامة</h1>
        <p>{overview?.period_start
          ? <><time dateTime={overview.period_start}>{dateLabel(overview.period_start)}</time> – <time dateTime={overview.period_end}>{dateLabel(overview.period_end)}</time></>
          : period === "all" ? "منذ بدء تشغيل اللعبة" : "الأرصدة والإيرادات ونشاط الجولات"}
          {overview && <> · آخر تحديث <time dateTime={overview.period_end}>{reportTime.format(new Date(overview.period_end))} UTC</time></>}
        </p>
      </div>
      <div className="adm-page-actions">
        <div className="adm-periods" role="group" aria-label="فترة التقرير">
          {Object.entries(periods).map(([key, title]) => <button key={key} type="button" aria-pressed={period === key} onClick={() => setPeriod(key as Period)}>{title}</button>)}
        </div>
        <button type="button" className="adm-button adm-icon-button" onClick={refresh} disabled={!overview && !error} aria-label="تحديث التقرير" title="تحديث التقرير"><RefreshCw aria-hidden="true" /></button>
      </div>
    </div>
    {overview ? <>
      {error && <p className="adm-report-warning" role="status">الأرقام من آخر تحديث ناجح. {error}</p>}
      <OverviewReport data={overview} />
    </> : error ? <div className="adm-card adm-report-state" role="alert">{error}<button type="button" className="adm-button" onClick={refresh}>إعادة المحاولة</button></div>
      : <div className="adm-card adm-report-state" role="status">جارٍ تحميل التقرير…</div>}
    <AdminMatchmaking />
  </>;
}

function OverviewReport({ data }: { data: OverviewData }) {
  const { totals, capital, active, trend, period } = data;
  const live = data.mode === "live";
  const deposits = live ? totals.hosted_deposits_micros : totals.demo_deposits_micros;
  const depositCount = live ? totals.hosted_deposits_count : totals.demo_deposits_count;
  const {
    archived_entries_count: archivedEntries = 0, archived_entry_share_micros: archivedEntryShare = 0,
    archived_ticket_funding_micros: archivedTicketFunding = 0, round_void_adjustment_micros: voidAdjustment = 0,
    other_revenue_adjustment_micros: otherAdjustment = 0, paid_entries_refund_micros: entryRefunds = 0,
  } = totals;
  const hasArchivedActivity = archivedEntries > 0 || archivedEntryShare !== 0 || archivedTicketFunding !== 0;
  return <div className="adm-overview">
    <div className="adm-metrics">
      <Metric label={live ? "النقد في محافظ اللاعبين" : "رأس المال التجريبي"} value={amount(capital.demo_wallet_micros)} note="الرصيد النقدي الحالي، متاح ومحجوز؛ رصيد اللعب منفصل" icon={<Wallet />} tone="gold" />
      <Metric label="صافي إيراد اللعبة" value={amount(totals.revenue_micros)} note="الإيراد النقدي للفترة المحددة؛ أرصدة اللعب منفصلة" icon={<Coins />} tone="green" />
      <Metric label="المكاسب النقدية للاعبين" value={amount(totals.player_payouts_micros)} note="المكاسب النقدية المضافة للمحافظ فقط" icon={<Banknote />} tone="blue" />
      <Metric label={live ? "إيداعات CoinPayments" : "الإيداعات التجريبية"} value={amount(deposits)} note={number.format(depositCount) + " إيداعات مكتملة"} icon={<ArrowDownToLine />} tone="pink" />
    </div>
    <div className="adm-overview-grid">
      <MovementChart key={period} entries={trend} period={period} />
      <section className="adm-card" aria-labelledby="admin-revenue-title">
        <div className="adm-section-heading"><div><h2 id="admin-revenue-title">تفاصيل صافي إيراد اللعبة</h2><p>{periods[period]} · المبالغ العائدة للصندوق قد تتضمن تمويلاً خُصص سابقاً للجوائز.</p></div><Coins aria-hidden="true" /></div>
        <Rows rows={[
          { label: "حصة رسوم الدخول", value: amount(totals.entry_share_micros - archivedEntryShare) },
          ...(archivedEntryShare ? [{ label: "حصة رسوم الدخول للمشاركات المؤرشفة", value: signedAmount(archivedEntryShare) }] : []),
          { label: "المبالغ المتبقية من الجولات", value: amount(totals.game_fund_micros) },
          { label: "مشتريات المتجر والمزايا", value: amount(totals.shop_revenue_micros) },
          { label: "رسوم السحب الخارجي للعبة", value: amount(totals.withdrawal_fees_micros ?? 0) },
          { label: "تكلفة تمويل الجوائز والمكافآت نقداً", value: amount(archivedTicketFunding - totals.promo_cost_micros) },
          ...(archivedTicketFunding ? [{ label: "تمويل تذاكر المشاركات المؤرشفة", value: signedAmount(-archivedTicketFunding) }] : []),
          ...(voidAdjustment ? [{ label: "تسويات الجولات الملغاة", value: signedAmount(voidAdjustment) }] : []),
          ...(otherAdjustment ? [{ label: "تسويات إيراد أخرى", value: signedAmount(otherAdjustment) }] : []),
          { label: "صافي الإيراد المسجل", value: amount(totals.revenue_micros), bold: true },
        ]} />
      </section>
      <section className="adm-card" aria-labelledby="admin-wallets-title">
        <div className="adm-section-heading"><div><h2 id="admin-wallets-title">أرصدة المحافظ</h2><p>الرصيد في وقت إعداد التقرير</p></div><Wallet aria-hidden="true" /></div>
        <Rows rows={[
          { label: live ? "النقد المتاح للسحب" : "الرصيد التجريبي المتاح", value: amount(capital.available_micros) },
          { label: live ? "الرصيد المحجوز" : "الرصيد التجريبي المحجوز", value: amount(capital.locked_micros) },
          { label: live ? "إجمالي الأرصدة النقدية" : "إجمالي الرصيد التجريبي", value: amount(capital.demo_wallet_micros), bold: true },
          { label: "رصيد لعب غير قابل للسحب", value: amount(capital.bonus_available_micros ?? 0) },
          ...(capital.hosted_deposit_micros > 0 ? [{ label: "إيداعات سابقة بانتظار التسوية", value: amount(capital.hosted_deposit_micros) }] : []),
        ]} />
      </section>
      <section className="adm-card" aria-labelledby="admin-promo-title">
        <div className="adm-section-heading"><div><h2 id="admin-promo-title">رصيد اللعب الترويجي</h2><p>الرصيد الترويجي غير قابل للسحب مباشرة؛ تمويل الجوائز النقدية الناتجة عنه محسوب ضمن تكاليف المكافآت</p></div><Coins aria-hidden="true" /></div>
        <Rows rows={[
          { label: "الرصيد الترويجي الحالي", value: amount(capital.bonus_available_micros ?? 0), bold: true },
          { label: "إضافات ترويجية يدوية", value: amount(totals.promo_manual_credits_micros ?? 0) },
          { label: "خصومات ترويجية يدوية", value: amount(totals.promo_manual_debits_micros ?? 0) },
          { label: "مكاسب رصيد اللعب", value: amount(totals.promo_player_payouts_micros ?? 0) },
          { label: "دخول الجولات برصيد اللعب", value: amount(totals.promo_entries_micros ?? 0) },
          { label: "رصيد اللعب العائد للصندوق", value: amount(totals.promo_game_fund_micros ?? 0) },
          { label: "القيمة الاسمية للمكافآت الترويجية", value: amount(totals.promo_face_value_cost_micros ?? 0) },
        ]} />
      </section>
      <section className="adm-card" aria-labelledby="admin-flow-title">
        <div className="adm-section-heading"><div><h2 id="admin-flow-title">الإيداعات والسحوبات وتعديلات المحافظ</h2><p>{periods[period]}</p></div><ArrowUpFromLine aria-hidden="true" /></div>
        <Rows rows={[
          { label: live ? "السحوبات الخارجية المعتمدة" : "السحوبات الخارجية التجريبية المعتمدة", value: amount(totals.approved_withdrawals_micros) },
          { label: "طلبات السحب المعلقة حالياً", value: amount(active.pending_withdrawals_micros) },
          { label: "إيداعات بوابة الدفع المكتملة", value: amount(totals.hosted_deposits_micros) },
          { label: live ? "إضافات نقدية يدوية للمحافظ" : "إضافات يدوية للمحافظ التجريبية", value: amount(totals.manual_credits_micros) },
          { label: live ? "خصومات نقدية يدوية من المحافظ" : "خصومات يدوية من المحافظ التجريبية", value: amount(totals.manual_debits_micros) },
          { label: live ? "صافي الإيداعات والسحوبات والتعديلات" : "صافي الإيداعات والسحوبات والتعديلات التجريبية", value: amount(deposits + totals.manual_credits_micros - totals.approved_withdrawals_micros - totals.manual_debits_micros), bold: true },
        ]} />
        <a className="adm-card-link" href="/admin/transactions">عرض سجل الحركات المالية</a>
      </section>
    </div>
    <section className="adm-card adm-activity-summary" aria-labelledby="admin-activity-title">
      <div className="adm-section-heading"><div><h2 id="admin-activity-title">نشاط اللاعبين والجولات</h2><p>{periods[period]}</p></div><Users aria-hidden="true" /></div>
      <Rows rows={[
        { label: "إجمالي المستخدمين حتى الآن", value: number.format(active.users_count) },
        { label: "الحسابات الجديدة خلال الفترة", value: number.format(totals.new_users_count) },
        { label: "الجولات الجارية الآن", value: number.format(active.rounds_count) },
        { label: "الجولات التي بدأت خلال الفترة", value: number.format(totals.rounds_count) },
        { label: "الجولات المكتملة خلال الفترة", value: number.format(totals.completed_rounds_count) },
        { label: "مشاركات حسابات اللاعبين الحالية", value: number.format(totals.entries_count) },
        { label: "المشاركات المؤرشفة", value: number.format(archivedEntries) },
        { label: "رسوم الدخول المخصومة من المحافظ", value: amount(totals.paid_entries_gross_micros ?? totals.paid_entries_micros) },
        { label: "رسوم الدخول المعادة إلى المحافظ", value: amount(entryRefunds) },
        { label: "صافي رسوم الدخول من سجل المحافظ", value: amount(totals.paid_entries_micros) },
      ]} />
      {hasArchivedActivity && <p className="adm-overview-note">يحتفظ التقرير بتسويات صندوق الجولات المشتركة بعد حذف الحسابات. وتظهر حصة الدخول وتكاليف التذاكر المؤرشفة ضمن صافي الإيراد.</p>}
      <a className="adm-card-link" href="/admin/users">عرض المستخدمين</a>
    </section>
  </div>;
}
