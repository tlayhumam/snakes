"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDownToLine, ArrowUpFromLine, ChevronLeft, ChevronRight, RefreshCw, Search, UserRound, X } from "lucide-react";
import { useAdminMode } from "./release-admin";
import { amountInCents, money, operationKey, adminRequest, requestMessage, type Operation } from "@/lib/release-api";
import { ledgerBalances, walletBalances, type BalanceType } from "@/lib/wallet-balances";
import { payoutErrorMessage } from "@/lib/payout-display";
import { describeAdminTransaction } from "@/lib/admin-transaction-labels";

type AdminProps = { onWalletChange?: () => void };
type AccountRow = {
  id: string;
  snk_id: string;
  display_name: string;
  email: string | null;
  phone: string | null;
  role: string;
  created_at: string;
  balance_micros: number;
  bonus_balance_micros?: number;
  hosted_deposit_micros: number;
};
type AccountPage = { users: AccountRow[]; total: number };
type Direction = "credit" | "debit";
type ActivitySource = "deposit" | "withdrawal" | "ledger";
type Activity = {
  id: string;
  user_id: string | null;
  snk_id: string | null;
  display_name: string | null;
  source: ActivitySource;
  kind: string;
  status: string;
  mode: "demo" | "live";
  method: string | null;
  amount_micros: number;
  balance_type?: BalanceType | "mixed";
  bonus_amount_micros?: number;
  cash_amount_micros?: number;
  fee_micros: number;
  created_at: string;
  reason: string | null;
  round_id: string | null;
  destination?: string | null;
  payout_reference?: string | null;
  automation?: boolean;
  provider_withdrawal_id?: string | null;
  provider_status?: number | null;
  provider_error?: string | null;
  payout_currency?: string | null;
  payout_address?: string | null;
  payout_tag?: string | null;
  payout_amount?: string | null;
  payout_amount_units?: number | null;
};
type ActivityPage = { transactions: Activity[]; total: number };
type UserDetails = {
  user: Omit<AccountRow, "balance_micros" | "bonus_balance_micros" | "hosted_deposit_micros"> & { has_funded: boolean };
  wallet: {
    balance_micros: number;
  bonus_balance_micros?: number;
    locked_micros: number;
    hosted_deposit_micros: number;
    tickets: Record<"1" | "10" | "100", number>;
    spins: number;
    store_vouchers: number;
    snk_coin_micros: number;
    permanent_score_micros: number;
    inventory: { magnets: number; speed_boosts: number; cameras: number; premium_spins: number };
  };
  stats: Record<
    "demo_deposits_micros" | "hosted_deposits_micros" | "approved_withdrawals_micros" | "pending_withdrawals_micros" |
    "manual_credits_micros" | "manual_debits_micros" | "player_payouts_micros" | "rounds_played" | "kills" |
    "rounds_won" | "referred_accounts" | "active_referrals", number> & Partial<Record<
      "promo_manual_credits_micros" | "promo_manual_debits_micros" | "promo_player_payouts_micros", number>>;
  recent_transactions: Activity[];
};
type WithdrawalDecision = "approved" | "rejected";

const PAGE_SIZE = 12;
const count = new Intl.NumberFormat("ar");
const dateTime = new Intl.DateTimeFormat("ar", { dateStyle: "medium", timeStyle: "short" });
const sourceNames: Record<ActivitySource, string> = { deposit: "عمليات الإيداع", withdrawal: "طلبات السحب الخارجي", ledger: "حركات المحافظ والصندوق" };
const statusNames: Record<string, string> = {
  creating: "قيد التجهيز", pending: "قيد الانتظار", completed: "مكتمل",
  approved: "معتمد", rejected: "مرفوض", cancelled: "ملغى", expired: "منتهي",
  needs_review: "يحتاج مراجعة", queued: "بانتظار التنفيذ الآلي",
  submitting: "جارٍ إرسال التحويل", submitted: "بانتظار تأكيد التحويل",
};
const methodNames: Record<string, string> = { coinpayments: "CoinPayments", shamcash: "ShamCash", agent: "تحويل عبر وكيل" };

function formatTime(value: string) {
  const zoned = /(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + "Z";
  const date = new Date(zoned);
  return Number.isNaN(date.getTime()) ? "—" : dateTime.format(date);
}

function amountLabel(micros: number) {
  return micros === 0 ? money(0) : (micros > 0 ? "+" : "−") + money(Math.abs(micros));
}

function ActivitySummary({ row }: { row: Activity }) {
  const { title, description } = describeAdminTransaction(row);
  return <div className="adm-activity-transaction-summary">
    <strong>{title}</strong>
    <p>{description}</p>
    <small>{row.mode === "demo" ? "تجريبية" : "فعلية"}{row.method ? ` · ${methodNames[row.method] ?? row.method}` : ""}</small>
  </div>;
}

function useResource<T>(path: string) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: T; error?: string }>();
  const key = path + "#" + revision;

  useEffect(() => {
    const controller = new AbortController();
    void adminRequest<T>(path, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setResult({ key, data });
    }).catch(error => {
      if (!controller.signal.aborted) setResult({ key, error: requestMessage(error) });
    });
    return () => controller.abort();
  }, [path, key]);

  return {
    data: result?.key === key ? result.data : undefined,
    error: result?.key === key ? result.error : undefined,
    refresh: () => setRevision(previous => previous + 1),
  };
}

function ResourceStatus({ error, onRetry }: { error?: string; onRetry: () => void }) {
  return <div className="adm-activity-empty" role={error ? "alert" : "status"}>
    <p>{error ?? "جارٍ التحميل…"}</p>
    {error && <button type="button" className="adm-activity-button" onClick={onRetry}>إعادة المحاولة</button>}
  </div>;
}

function Person({ row }: { row: Pick<AccountRow, "display_name" | "snk_id"> }) {
  return <div className="adm-activity-person">
    <span className="adm-activity-avatar" aria-hidden="true">{Array.from(row.display_name.trim())[0] || <UserRound />}</span>
    <div><strong dir="auto">{row.display_name}</strong><bdi>{row.snk_id}</bdi></div>
  </div>;
}

function SearchField({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return <label className="adm-activity-search">
    <span className="sr-only">{label}</span>
    <Search aria-hidden="true" size={17} />
    <input type="search" dir="auto" value={value} onChange={event => onChange(event.target.value)} maxLength={100} placeholder="الاسم، رقم SNK، البريد أو الهاتف" />
  </label>;
}

function RefreshButton({ onClick }: { onClick: () => void }) {
  return <button type="button" className="adm-activity-button adm-activity-icon" onClick={onClick} aria-label="تحديث النتائج"><RefreshCw size={17} aria-hidden="true" /></button>;
}

function Pager({ offset, total, onChange }: { offset: number; total: number; onChange: (offset: number) => void }) {
  return <nav className="adm-activity-pager" aria-label="صفحات النتائج">
    <span>{total ? <bdi>{count.format(offset + 1)}–{count.format(Math.min(offset + PAGE_SIZE, total))} / {count.format(total)}</bdi> : "٠ نتائج"}</span>
    <div>
      <button type="button" className="adm-activity-button adm-activity-icon" aria-label="الصفحة السابقة" disabled={!offset} onClick={() => onChange(Math.max(offset - PAGE_SIZE, 0))}><ChevronRight size={17} aria-hidden="true" /></button>
      <button type="button" className="adm-activity-button adm-activity-icon" aria-label="الصفحة التالية" disabled={offset + PAGE_SIZE >= total} onClick={() => onChange(offset + PAGE_SIZE)}><ChevronLeft size={17} aria-hidden="true" /></button>
    </div>
  </nav>;
}

function Modal({ title, onClose, busy, children }: { title: string; onClose: () => void; busy?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => { if (dialog?.open) dialog.close(); };
  }, []);

  return <dialog ref={ref} dir="rtl" className="adm-activity-modal" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <header>
      <h2 id={titleId}>{title}</h2>
      <button type="button" className="adm-activity-button adm-activity-icon" aria-label="إغلاق" onClick={onClose} disabled={busy}><X size={18} aria-hidden="true" /></button>
    </header>
    <div className="adm-activity-modal-body">{children}</div>
  </dialog>;
}

function WalletAdjustment({ row, onClose, onSaved, prepareOperation }: {
  row: AccountRow;
  onClose: () => void;
  onSaved: (balances: { balance_micros: number; bonus_balance_micros?: number }, balanceType: BalanceType) => void;
  prepareOperation: (fingerprint: string) => string;
}) {
  const live = useAdminMode() === "live";
  const [direction, setDirection] = useState<Direction>("credit");
  const [balanceType, setBalanceType] = useState<BalanceType | "">("");
  const balances = walletBalances(row);
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const pendingRef = useRef(false);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pendingRef.current) return;
    const cents = amountInCents(amount) * (direction === "credit" ? 1 : -1);
    const cleanReason = reason.trim();
    if (!balanceType || !cents || cleanReason.length < 3) {
      setError("اختر نوع الرصيد وأدخل مبلغاً صالحاً وسبباً من ثلاثة أحرف على الأقل.");
      return;
    }
    if (direction === "debit" && Math.abs(cents) * 10_000 > (balanceType === "bonus" ? balances.bonus : balances.cash)) {
      setError("المبلغ أكبر من الرصيد المتاح في النوع المحدد.");
      return;
    }
    setPending(true);
    pendingRef.current = true;
    setError("");
    try {
      const idempotencyKey = prepareOperation(JSON.stringify([row.id, cents, cleanReason, balanceType]));
      const result = await adminRequest<{ balance_micros: number; bonus_balance_micros?: number }>(`/api/admin/users/${encodeURIComponent(row.id)}/wallet/adjustments`, {
        method: "POST",
        body: JSON.stringify({ amount_cents: cents, reason: cleanReason, balance_type: balanceType, idempotency_key: idempotencyKey }),
      });
      onSaved(result, balanceType);
    } catch (failure) {
      setError(requestMessage(failure));
    } finally {
      setPending(false);
      pendingRef.current = false;
    }
  };

  return <Modal title={live ? "تعديل رصيد المحفظة" : "تعديل الرصيد التجريبي"} onClose={onClose} busy={pending}>
    <div className="adm-activity-modal-account">
      <Person row={row} />
      <div><span>نقدي قابل للسحب</span><strong><bdi>{money(balances.cash)}</bdi></strong><span>رصيد لعب غير قابل للسحب <bdi>{money(balances.bonus)}</bdi></span></div>
    </div>
    <form className="adm-activity-adjustment" onSubmit={save} aria-busy={pending}>
      <label>نوع الرصيد<select required value={balanceType} onChange={event => setBalanceType(event.target.value as BalanceType | "")} disabled={pending}>
        <option value="" disabled>اختر نوع الرصيد</option><option value="cash">نقدي قابل للسحب</option><option value="bonus">رصيد لعب غير قابل للسحب</option>
      </select></label>
      {balanceType === "bonus" && <p className="adm-activity-muted">رصيد ترويجي للجولات والمزايا، لا يُسحب مباشرة ولا يفتح الفئات التي تتطلب إيداعاً فعلياً. نجوم الجولات الجديدة تُموَّل كجوائز نقدية حتى عند الدخول بهذا الرصيد.</p>}
      <fieldset disabled={pending}>
        <legend>العملية</legend>
        <div className="adm-activity-adjustment-buttons">
          <button type="button" aria-pressed={direction === "credit"} onClick={() => setDirection("credit")}><ArrowDownToLine size={17} aria-hidden="true" />إضافة يدوية</button>
          <button type="button" aria-pressed={direction === "debit"} onClick={() => setDirection("debit")}><ArrowUpFromLine size={17} aria-hidden="true" />خصم يدوي</button>
        </div>
      </fieldset>
      <label>المبلغ بالدولار<input dir="ltr" inputMode="decimal" maxLength={8} required placeholder="0.00" value={amount} onChange={event => setAmount(event.target.value)} disabled={pending} /></label>
      <label>سبب العملية<textarea value={reason} onChange={event => setReason(event.target.value)} required minLength={3} maxLength={400} rows={2} disabled={pending} /></label>
      {error && <p className="adm-activity-error" role="alert">{error}</p>}
      <footer>
        <button type="button" className="adm-activity-button" onClick={onClose} disabled={pending}>إلغاء</button>
        <button type="submit" className="adm-activity-button" data-variant={direction === "credit" ? "gold" : "danger"} disabled={pending || !balanceType}>{pending ? "جارٍ التسجيل…" : direction === "credit" ? live ? "تأكيد الإضافة اليدوية" : "تأكيد الإضافة التجريبية" : live ? "تأكيد الخصم اليدوي" : "تأكيد الخصم التجريبي"}</button>
      </footer>
    </form>
  </Modal>;
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function UserProfile({ id, onClose }: { id: string; onClose: () => void }) {
  const live = useAdminMode() === "live";
  const { data, error, refresh } = useResource<UserDetails>(`/api/admin/users/${encodeURIComponent(id)}`);
  const { user, wallet, stats } = data ?? {};

  return <Modal title="تفاصيل الحساب" onClose={onClose}>
    {!data || !user || !wallet || !stats ? <ResourceStatus error={error} onRetry={refresh} /> : <>
      <div className="adm-activity-modal-account"><Person row={user} /><span className="adm-activity-pill" data-status={user.role === "admin" ? "approved" : "recorded"}>{user.role === "admin" ? "مدير" : "لاعب"}</span></div>
      <dl className="adm-activity-details">
        <Detail label="البريد الإلكتروني"><bdi>{user.email || "—"}</bdi></Detail>
        <Detail label="رقم الهاتف"><bdi>{user.phone || "—"}</bdi></Detail>
        <Detail label="تاريخ التسجيل"><time dateTime={user.created_at}>{formatTime(user.created_at)}</time></Detail>
        <Detail label="الفئات المدفوعة">{user.has_funded ? "مفتوحة" : "مقفلة"}</Detail>
      </dl>
      <h3>المحفظة</h3>
      <dl className="adm-activity-details">
        <Detail label="النقد المتاح للسحب"><bdi>{money(wallet.balance_micros)}</bdi></Detail>
        <Detail label="رصيد لعب غير قابل للسحب"><bdi>{money(wallet.bonus_balance_micros ?? 0)}</bdi></Detail>
        <Detail label="إجمالي المتاح للعب"><bdi>{money(walletBalances(wallet).playable)}</bdi></Detail>
        <Detail label={live ? "الرصيد المحجوز" : "الرصيد التجريبي المحجوز"}><bdi>{money(wallet.locked_micros)}</bdi></Detail>
        {wallet.hosted_deposit_micros > 0 && <Detail label="إيداعات سابقة بانتظار التسوية"><bdi>{money(wallet.hosted_deposit_micros)}</bdi></Detail>}
        {!live && <Detail label="إجمالي الإيداعات التجريبية"><bdi>{money(stats.demo_deposits_micros)}</bdi></Detail>}
        <Detail label="إجمالي الإيداعات الفعلية"><bdi>{money(stats.hosted_deposits_micros)}</bdi></Detail>
        <Detail label={live ? "السحب المعتمد" : "السحب التجريبي المعتمد"}><bdi>{money(stats.approved_withdrawals_micros)}</bdi></Detail>
        <Detail label={live ? "السحب المعلّق" : "السحب التجريبي المعلّق"}><bdi>{money(stats.pending_withdrawals_micros)}</bdi></Detail>
        <Detail label="إضافات نقدية يدوية"><bdi>{money(stats.manual_credits_micros)}</bdi></Detail>
        <Detail label="إضافات رصيد لعب يدوية"><bdi>{money(stats.promo_manual_credits_micros ?? 0)}</bdi></Detail>
        <Detail label="خصومات رصيد اللعب"><bdi>{money(stats.promo_manual_debits_micros ?? 0)}</bdi></Detail>
        <Detail label="مكاسب رصيد اللعب"><bdi>{money(stats.promo_player_payouts_micros ?? 0)}</bdi></Detail>
        <Detail label="خصومات نقدية يدوية"><bdi>{money(stats.manual_debits_micros)}</bdi></Detail>
        <Detail label={live ? "أرباح الجولات" : "أرباح الجولات التجريبية"}><bdi>{money(stats.player_payouts_micros)}</bdi></Detail>
      </dl>
      <h3>نشاط اللعب والمكافآت</h3>
      <dl className="adm-activity-details">
        <Detail label="الجولات">{count.format(stats.rounds_played)}</Detail>
        <Detail label="الفوز">{count.format(stats.rounds_won)}</Detail>
        <Detail label="الإقصاءات">{count.format(stats.kills)}</Detail>
        <Detail label="الإحالات النشطة / الكل"><bdi>{count.format(stats.active_referrals)} / {count.format(stats.referred_accounts)}</bdi></Detail>
        <Detail label="التذاكر بحسب الفئة"><ul className="adm-activity-ticket-list">{Object.entries(wallet.tickets).map(([tier, value]) => <li key={tier}><bdi>{money(Number(tier) * 10_000)}</bdi> · {count.format(value)}</li>)}</ul></Detail>
        <Detail label="لفات الروليت">{count.format(wallet.spins)}</Detail>
        <Detail label="لفات مميزة">{count.format(wallet.inventory.premium_spins)}</Detail>
        <Detail label="قسائم المتجر">{count.format(wallet.store_vouchers)}</Detail>
        <Detail label="عملات SNK"><bdi>{count.format(wallet.snk_coin_micros / 1_000_000)}</bdi></Detail>
        <Detail label="النقاط الدائمة"><bdi>{count.format(wallet.permanent_score_micros / 1_000_000)}</bdi></Detail>
        <Detail label="المغناطيس">{count.format(wallet.inventory.magnets)}</Detail>
        <Detail label="السرعة">{count.format(wallet.inventory.speed_boosts)}</Detail>
        <Detail label="الكاميرات">{count.format(wallet.inventory.cameras)}</Detail>
      </dl>
      <h3>آخر الحركات المالية</h3>
      {data.recent_transactions.length ? <ul className="adm-activity-recent">{data.recent_transactions.map(row => <li key={`${row.source}:${row.id}`}>
        <div><ActivitySummary row={row} /><time dateTime={row.created_at}>{formatTime(row.created_at)}</time></div>
        <ActivityAmount row={row} />
      </li>)}</ul> : <p className="adm-activity-muted">لا توجد حركات مالية لهذا الحساب.</p>}
    </>}
  </Modal>;
}

export function AdminUsers({ onWalletChange }: AdminProps) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<{ row: AccountRow; action: "profile" | "wallet" } | null>(null);
  const [notice, setNotice] = useState("");
  const operation = useRef<Operation | null>(null);
  const searchParams = new URLSearchParams({ q: query, limit: String(PAGE_SIZE), offset: String(offset) });
  const { data, error, refresh } = useResource<AccountPage>(`/api/admin/users?${searchParams}`);

  return <div className="adm-activity">
    <header className="adm-page-heading"><h1>المستخدمون</h1></header>
    <form className="adm-activity-tools" role="search" aria-label="بحث المستخدمين" onSubmit={event => { event.preventDefault(); setQuery(search.trim()); setOffset(0); }}>
      <SearchField value={search} onChange={setSearch} label="الاسم أو رقم SNK أو بيانات الاتصال" />
      <button className="adm-activity-button" type="submit" data-variant="gold">بحث</button>
      <RefreshButton onClick={refresh} />
    </form>
    {notice && <p className="adm-activity-success" role="status">{notice}</p>}
    <section className="adm-activity-card" aria-label="قائمة المستخدمين">
      {!data ? <ResourceStatus error={error} onRetry={refresh} /> : <>
        {data.users.length ? <div className="adm-activity-table-scroll"><table className="adm-activity-table">
          <caption className="sr-only">حسابات المستخدمين</caption>
          <thead><tr><th scope="col">المستخدم</th><th scope="col" className="adm-activity-secondary">بيانات الاتصال</th><th scope="col">النقد / رصيد اللعب</th><th scope="col" className="adm-activity-secondary">تاريخ التسجيل</th><th scope="col">الإجراءات</th></tr></thead>
          <tbody>{data.users.map(row => <tr key={row.id}>
            <td><Person row={row} />{row.role === "admin" && <span className="adm-activity-role">مدير</span>}</td>
            <td className="adm-activity-contact adm-activity-secondary"><bdi>{row.email ?? row.phone ?? "—"}</bdi>{row.email && row.phone && <bdi>{row.phone}</bdi>}</td>
            <td className="adm-activity-numeric"><bdi>{money(row.balance_micros)}</bdi> نقدي<small className="adm-bonus-value">رصيد لعب <bdi>{money(row.bonus_balance_micros ?? 0)}</bdi></small></td>
            <td className="adm-activity-secondary"><time dateTime={row.created_at}>{formatTime(row.created_at)}</time></td>
            <td><div className="adm-activity-row-actions">
              <button type="button" className="adm-activity-button" aria-label={`تفاصيل ${row.display_name}`} onClick={() => setSelected({ row, action: "profile" })}>التفاصيل</button>
              <button type="button" className="adm-activity-button" data-variant="accent" aria-label={`تعديل رصيد ${row.display_name}`} onClick={() => setSelected({ row, action: "wallet" })}>تعديل الرصيد</button>
            </div></td>
          </tr>)}</tbody>
        </table></div> : <p className="adm-activity-empty">لا توجد حسابات مطابقة.</p>}
        <Pager offset={offset} total={data.total} onChange={setOffset} />
      </>}
    </section>
    {selected?.action === "profile" && <UserProfile id={selected.row.id} onClose={() => setSelected(null)} />}
    {selected?.action === "wallet" && <WalletAdjustment row={selected.row} onClose={() => setSelected(null)} prepareOperation={fingerprint => {
      operation.current = operationKey(operation.current, fingerprint);
      return operation.current.key;
    }} onSaved={(balances, balanceType) => {
      operation.current = null;
      setSelected(null);
      setNotice(`تم تسجيل تعديل ${balanceType === "bonus" ? "رصيد اللعب" : "الرصيد النقدي"} لحساب ${selected.row.display_name}. نقدي ${money(balances.balance_micros)} · رصيد لعب ${money(balances.bonus_balance_micros ?? 0)}.`);
      refresh();
      onWalletChange?.();
    }} />}
  </div>;
}

function ActivityAmount({ row }: { row: Activity }) {
  const value = row.source === "ledger" ? ledgerBalances(row) : { cash: row.amount_micros, bonus: 0 };
  const { scope } = describeAdminTransaction(row);
  const pureBonus = value.cash === 0 && value.bonus !== 0;
  return <span className="adm-activity-amount">
    <small className="adm-activity-amount-scope">{scope}</small>
    {!pureBonus && <span><bdi className="adm-activity-numeric" data-sign={Math.sign(value.cash)}>{amountLabel(value.cash)}</bdi> نقدي</span>}
    {pureBonus ? <span className="adm-bonus-value"><bdi className="adm-activity-numeric">{amountLabel(value.bonus)}</bdi> رصيد لعب</span>
      : value.bonus !== 0 && <small className="adm-bonus-value">رصيد لعب <bdi>{amountLabel(value.bonus)}</bdi></small>}
    <small>{row.source === "ledger" ? "أثر على الرصيد" : "مبلغ الطلب"}</small>
  </span>;
}

function ActivityStatus({ row }: { row: Activity }) {
  const label = row.source === "withdrawal" && row.automation && row.status === "rejected"
    ? "أُعيد المبلغ إلى محفظة اللاعب" : row.status === "recorded" || (row.source === "ledger" && row.status === "completed") ? "مسجّل" : statusNames[row.status] ?? row.status;
  return <span className="adm-activity-pill" data-status={row.status}>{label}</span>;
}

function TransactionDetails({ row, onClose, onDecision }: { row: Activity; onClose: () => void; onDecision: (decision: WithdrawalDecision) => void }) {
  const [decision, setDecision] = useState<WithdrawalDecision | null>(null);
  const [busy, setBusy] = useState(false);
  const [payoutReference, setPayoutReference] = useState("");
  const [error, setError] = useState("");
  const pending = useRef(false);
  const canDecide = row.source === "withdrawal" && row.status === "pending" && !row.automation;
  const description = describeAdminTransaction(row);

  const submit = async () => {
    if (!canDecide || !decision || pending.current) return;
    if (row.mode === "live" && decision === "approved" && payoutReference.trim().length < 3) {
      setError("أدخل مرجع التحويل الذي تم تنفيذه إلى اللاعب.");
      return;
    }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await adminRequest(`/api/admin/withdrawals/${encodeURIComponent(row.id)}`, { method: "PATCH", body: JSON.stringify({ decision, ...(row.mode === "live" && decision === "approved" ? { payout_reference: payoutReference.trim() } : {}) }) });
      onDecision(decision);
    } catch (failure) {
      setError(requestMessage(failure));
    } finally {
      setBusy(false);
      pending.current = false;
    }
  };

  return <Modal title={description.title} onClose={onClose} busy={busy}>
    <div className="adm-activity-explanation"><strong>{description.scope}</strong><p>{description.description}</p></div>
    <dl className="adm-activity-details">
      <Detail label="معرّف السجل"><bdi>{row.id}</bdi></Detail>
      <Detail label="الحساب المرتبط">{row.display_name ? <span dir="auto">{row.display_name} <bdi>{row.snk_id}</bdi></span> : row.user_id ? "حساب اللاعب" : "صندوق اللعبة"}</Detail>
      <Detail label="المبلغ المسجّل"><ActivityAmount row={row} /></Detail>
      <Detail label="الحالة"><ActivityStatus row={row} /></Detail>
      <Detail label="البيئة">{row.mode === "demo" ? "تجريبية" : "فعلية"}</Detail>
      <Detail label="التاريخ"><time dateTime={row.created_at}>{formatTime(row.created_at)}</time></Detail>
      <Detail label="الرمز الداخلي"><bdi>{row.kind}</bdi></Detail>
      {row.method && <Detail label="وسيلة الدفع">{methodNames[row.method] ?? row.method}</Detail>}
      {!!row.fee_micros && <>
        <Detail label="الرسوم"><bdi>{money(row.fee_micros)}</bdi></Detail>
        <Detail label={row.source === "withdrawal" && row.status !== "approved" && row.status !== "completed" ? "صافي التحويل المتوقع" : "صافي التحويل"}><bdi>{money(Math.abs(row.amount_micros) - row.fee_micros)}</bdi></Detail>
      </>}
      {row.round_id && <Detail label="الجولة"><bdi>{row.round_id}</bdi></Detail>}
      {row.reason && <Detail label="السبب"><span dir="auto">{row.reason}</span></Detail>}
      {row.destination && <Detail label="عنوان التحويل والعملة والشبكة"><bdi>{row.destination}</bdi></Detail>}
      {row.payout_reference && <Detail label="مرجع التحويل المنفذ"><bdi>{row.payout_reference}</bdi></Detail>}
      {row.automation && <Detail label="طريقة التنفيذ">تحويل آلي عبر CoinPayments</Detail>}
      {row.payout_currency && <Detail label="عملة وشبكة التحويل"><bdi>{row.payout_currency}</bdi></Detail>}
      {row.payout_address && <Detail label="عنوان المحفظة"><bdi>{row.payout_address}</bdi></Detail>}
      {row.payout_tag && <Detail label="وسم الوجهة"><bdi>{row.payout_tag}</bdi></Detail>}
      {row.payout_currency && (row.payout_amount || (row.payout_amount_units != null && Number.isSafeInteger(row.payout_amount_units))) && <Detail label="مبلغ العملة"><bdi>{row.payout_amount ?? (row.payout_amount_units! / 100_000_000).toFixed(8)} {row.payout_currency}</bdi></Detail>}
      {row.provider_withdrawal_id && <Detail label="رقم عملية CoinPayments"><bdi>{row.provider_withdrawal_id}</bdi></Detail>}
      {row.provider_error && <Detail label="حالة التنفيذ">{payoutErrorMessage(row.provider_error)}</Detail>}
    </dl>
    {canDecide && <div className="adm-activity-decision" aria-busy={busy}>
      {decision ? <>
        <strong>{decision === "approved" ? row.mode === "live" ? "تأكيد تنفيذ التحويل اليدوي إلى اللاعب" : "تأكيد اعتماد السحب التجريبي" : "تأكيد رفض الطلب وإعادة المبلغ إلى رصيد اللاعب"}</strong>
        {row.mode === "live" && decision === "approved" && <label className="adm-activity-payout-reference">مرجع التحويل
          <input value={payoutReference} onChange={event => setPayoutReference(event.target.value)} dir="ltr" minLength={3} maxLength={250} required disabled={busy} placeholder="TXID" />
        </label>}
        <footer>
          <button type="button" className="adm-activity-button" onClick={() => { setDecision(null); setError(""); }} disabled={busy}>رجوع</button>
          <button type="button" className="adm-activity-button" data-variant={decision === "approved" ? "gold" : "danger"} onClick={() => void submit()} disabled={busy}>{busy ? "جارٍ الحفظ…" : "تأكيد القرار"}</button>
        </footer>
      </> : <footer>
        <button type="button" className="adm-activity-button" data-variant="gold" onClick={() => setDecision("approved")}>{row.mode === "live" ? "تسجيل تحويل تم تنفيذه يدوياً" : "اعتماد السحب التجريبي"}</button>
        <button type="button" className="adm-activity-button" data-variant="danger" onClick={() => setDecision("rejected")}>رفض الطلب</button>
      </footer>}
      {error && <p className="adm-activity-error" role="alert">{error}</p>}
    </div>}
  </Modal>;
}

export function AdminTransactions({ onWalletChange }: AdminProps) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [mode, setMode] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Activity | null>(null);
  const [notice, setNotice] = useState("");
  const searchParams = new URLSearchParams({ q: query, limit: String(PAGE_SIZE), offset: String(offset) });
  if (source) searchParams.set("source", source);
  if (status) searchParams.set("status", status);
  if (mode) searchParams.set("mode", mode);
  const { data, error, refresh } = useResource<ActivityPage>(`/api/admin/transactions?${searchParams}`);

  return <div className="adm-activity">
    <header className="adm-page-heading"><div><h1>الحركات المالية</h1><p>المحافظ والصندوق: + زيادة و− نقص للجهة المحددة. عمليات الدفع تعرض مبلغ الطلب وحالته. صافي إيراد اللعبة في النظرة العامة.</p></div></header>
    <form className="adm-activity-tools adm-activity-transaction-tools" role="search" aria-label="بحث المعاملات" onSubmit={event => { event.preventDefault(); setQuery(search.trim()); setOffset(0); }}>
      <SearchField value={search} onChange={setSearch} label="بحث معاملات المستخدم" />
      <button type="submit" className="adm-activity-button" data-variant="gold">بحث</button>
      <RefreshButton onClick={refresh} />
      <div className="adm-activity-filters">
        <select aria-label="مصدر السجل" value={source} onChange={event => { setSource(event.target.value); setOffset(0); }}>
          <option value="">كل مصادر السجل</option>
          {Object.entries(sourceNames).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
        </select>
        <select aria-label="حالة المعاملة" value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}>
          <option value="">كل الحالات</option>
          {Object.entries(statusNames).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
        </select>
        <select aria-label="بيئة المعاملة" value={mode} onChange={event => { setMode(event.target.value); setOffset(0); }}>
          <option value="">كل البيئات</option><option value="demo">تجريبية</option><option value="live">فعلية</option>
        </select>
      </div>
    </form>
    {notice && <p className="adm-activity-success" role="status">{notice}</p>}
    <section className="adm-activity-card" aria-label="سجل المعاملات">
      {!data ? <ResourceStatus error={error} onRetry={refresh} /> : <>
        {data.transactions.length > 0 ? <div className="adm-activity-table-scroll"><table className="adm-activity-table adm-activity-transactions">
          <caption className="sr-only">حركات محافظ اللاعبين وصندوق اللعبة وعمليات الدفع</caption>
          <thead><tr><th scope="col">العملية</th><th scope="col" className="adm-activity-secondary">الحساب المرتبط</th><th scope="col">المبلغ / الجهة</th><th scope="col">الحالة</th><th scope="col" className="adm-activity-secondary">التاريخ</th><th scope="col"><span className="sr-only">الإجراءات</span></th></tr></thead>
          <tbody>{data.transactions.map(row => <tr key={`${row.source}:${row.id}`}>
            <td><ActivitySummary row={row} /></td>
            <td className="adm-activity-contact adm-activity-secondary"><bdi>{row.display_name ?? (row.user_id ? "حساب اللاعب" : "صندوق اللعبة")}</bdi>{row.snk_id && <small><bdi>{row.snk_id}</bdi></small>}</td>
            <td><ActivityAmount row={row} /></td>
            <td><ActivityStatus row={row} /></td>
            <td className="adm-activity-secondary"><time dateTime={row.created_at}>{formatTime(row.created_at)}</time></td>
            <td><button type="button" className="adm-activity-button" aria-label={`تفاصيل ${describeAdminTransaction(row).title}`} onClick={() => setSelected(row)}>التفاصيل</button></td>
          </tr>)}</tbody>
        </table></div> : <p className="adm-activity-empty">لا توجد معاملات مطابقة.</p>}
        <Pager offset={offset} total={data.total} onChange={setOffset} />
      </>}
    </section>
    {selected && <TransactionDetails row={selected} onClose={() => setSelected(null)} onDecision={decision => {
      setSelected(null);
      setNotice(decision === "approved" ? selected.mode === "live" ? "تم تسجيل التحويل المنفذ واعتماد السحب." : "تم اعتماد طلب السحب التجريبي." : "تم رفض الطلب وإعادة المبلغ إلى رصيد اللاعب.");
      refresh();
      onWalletChange?.();
    }} />}
  </div>;
}
