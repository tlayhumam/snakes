"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDownToLine, ArrowUpFromLine, Coins, History, Home, List, Search, ShieldCheck, Users, Wallet, WalletCards } from "lucide-react";
import { dollars, money, releaseRequest, requestMessage, type Account, type WalletData } from "@/lib/release-api";

type ScreenProps = { account: Account; onHome: () => void };
type PaymentMethod = "coinpayments" | "shamcash" | "agent";
type DepositStatus = "creating" | "pending" | "completed" | "cancelled" | "expired" | "needs_review";
type DepositRow = {
  id: string;
  method: PaymentMethod;
  mode: "demo" | "live";
  status: DepositStatus;
  amount_micros: number;
  created_at: string;
  checkout_url?: string | null;
};
type DepositData = {
  deposits: DepositRow[];
  methods: Record<PaymentMethod, { available: boolean; mode: "demo" | "live" }>;
  min_deposit_cents: number;
  hosted_deposit_micros: number;
};
type LedgerRow = { id: string; kind: string; amount_micros: number; created_at: string };
type WalletHistory = { wallet: WalletData; entries: LedgerRow[] };
type AdminUser = Pick<Account, "id" | "snk_id" | "display_name" | "email" | "phone" | "role"> & {
  balance_micros: number;
  hosted_deposit_micros: number;
};
type AdminDeposit = DepositRow & { snk_id: string; display_name: string; provider_invoice_id: string | null };
type MatchmakingConfig = { min_round_players: number };
type Message = { text: string; tone?: "success" | "error" };
type Operation = { fingerprint: string; key: string };

const paymentMethods: PaymentMethod[] = ["coinpayments", "shamcash", "agent"];
const methodNames = { coinpayments: "CoinPayments", shamcash: "ShamCash", agent: "تحويل عبر وكيل" };
const statusNames: Record<DepositStatus, string> = {
  creating: "قيد التجهيز", pending: "بانتظار الدفع", completed: "مكتمل",
  cancelled: "ملغى", expired: "منتهي", needs_review: "يحتاج مراجعة",
};
const ledgerNames: Record<string, string> = {
  registration_bonus: "مكافأة التسجيل", round_entry: "دخول جولة", demo_deposit: "إيداع تجريبي",
  withdrawal_hold: "طلب سحب", kill_reward: "مكافأة إقصاء", bot_kill_reward: "مكافأة إقصاء",
  referral_commission: "عمولة إحالة", survivor_refund: "استرداد دخول الجولة",
  round_score_banked: "نقاط الجولة", roulette_reward: "مكافأة الروليت", store_purchase: "شراء من المتجر",
  arena_power_purchase: "شراء ميزة في الجولة", round_cashout: "سحب أرباح الجولة", admin_wallet_adjustment: "تعديل إداري للرصيد",
  round_winner_payout: "مكافأة الفوز بالجولة",
};

const dateTime = new Intl.DateTimeFormat("ar", { dateStyle: "medium", timeStyle: "short" });
const PAGE_SIZE = 10;

function amountInCents(value: string) {
  const normal = value.trim().replace(/[٠-٩۰-۹]/g, digit => String(digit.charCodeAt(0) % 16)).replace("٫", ".");
  const match = /^(\d{1,5})(?:\.(\d{1,2}))?$/.exec(normal);
  if (!match) return 0;
  const cents = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return cents <= 1_000_000 ? cents : 0;
}

function operationKey(current: Operation | null, fingerprint: string): Operation {
  return current?.fingerprint === fingerprint ? current : { key: crypto.randomUUID(), fingerprint };
}

function timestamp(value: string) {
  const date = new Date(value.includes("Z") || /[+-]\d\d:\d\d$/.test(value) ? value : value + "Z");
  return Number.isNaN(date.getTime()) ? "" : dateTime.format(date);
}

function signedMoney(value: number) {
  return (value > 0 ? "+" : value < 0 ? "−" : "") + money(Math.abs(value));
}

function Notice({ message }: { message: Message | null }) {
  if (!message) return null;
  return <p className={`funds-message ${message.tone ?? ""}`} role={message.tone === "error" ? "alert" : "status"}>{message.text}</p>;
}

function FundsHeader({ title, badge, onHome }: { title: string; badge?: string; onHome: () => void }) {
  return <header className="funds-header">
    <button className="funds-action dark funds-back" type="button" onClick={onHome} aria-label="العودة إلى الرئيسية"><Home /></button>
    <h1>{title}</h1>
    {badge && <span>{badge}</span>}
  </header>;
}

function AmountInput({ value, onChange, children, disabled }: { value: string; onChange: (value: string) => void; children: ReactNode; disabled?: boolean }) {
  return <label className="funds-field">
    {children}
    <input required dir="ltr" inputMode="decimal" maxLength={8} placeholder="0.00" disabled={disabled} value={value} onChange={event => onChange(event.target.value)} />
  </label>;
}

function LedgerList({ rows }: { rows: LedgerRow[] }) {
  if (!rows.length) return <p className="funds-message">لا توجد حركات في المحفظة بعد.</p>;
  return <ul className="funds-list">{rows.map(row => <li className="funds-record" key={row.id}>
    {row.amount_micros < 0 ? <ArrowUpFromLine aria-hidden="true" /> : <ArrowDownToLine aria-hidden="true" />}
    <div><strong>{ledgerNames[row.kind] ?? "حركة في المحفظة"}</strong><time dateTime={row.created_at}>{timestamp(row.created_at)}</time></div>
    <bdi className={row.amount_micros < 0 ? "negative" : undefined}>{signedMoney(row.amount_micros)}</bdi>
  </li>)}</ul>;
}

function DepositList({ rows }: { rows: DepositRow[] }) {
  if (!rows.length) return <p className="funds-message">لا توجد إيداعات بعد.</p>;
  return <ul className="funds-list">{rows.map(row => <li className="funds-record" key={row.id}>
    <Coins aria-hidden="true" />
    <div>
      <strong>{methodNames[row.method] ?? row.method}</strong>
      <small>{row.mode === "live" ? "إيداع حقيقي" : "تجريبي"} · {statusNames[row.status]} · <time dateTime={row.created_at}>{timestamp(row.created_at)}</time></small>
    </div>
    <bdi>{money(row.amount_micros)}</bdi>
    {row.checkout_url && <a className="funds-action dark" href={row.checkout_url} target="_blank" rel="noopener noreferrer">فتح الفاتورة</a>}
  </li>)}</ul>;
}

export function ReleaseWallet({ account, onHome }: ScreenProps) {
  const [history, setHistory] = useState<WalletHistory | null>(null);
  const [deposits, setDeposits] = useState<DepositData | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [panel, setPanel] = useState<"overview" | "deposit" | "history" | "withdraw">("overview");
  const [method, setMethod] = useState<PaymentMethod>("coinpayments");
  const [depositAmount, setDepositAmount] = useState("");
  const [withdrawAmount, setWithdrawAmount] = useState("");
  const [activity, setActivity] = useState<"deposit" | "withdraw" | null>(null);
  const [message, setMessage] = useState<Message | null>(null);
  const [checkout, setCheckout] = useState<string | null>(null);
  const depositOperation = useRef<Operation | null>(null);

  useEffect(() => {
    const request = new AbortController();
    void Promise.allSettled([
      releaseRequest<WalletHistory>("/api/wallet", { signal: request.signal }),
      releaseRequest<DepositData>("/api/deposits", { signal: request.signal }),
    ]).then(([walletResult, depositResult]) => {
      if (request.signal.aborted) return;
      if (walletResult.status === "fulfilled") setHistory(walletResult.value);
      else setHistory(null);
      if (depositResult.status === "fulfilled") setDeposits(depositResult.value);
      else setDeposits(null);
      const error = walletResult.status === "rejected" ? walletResult.reason : depositResult.status === "rejected" ? depositResult.reason : null;
      setLoadError(error ? requestMessage(error) : "");
      setLoading(false);
    });
    return () => request.abort();
  }, [account.id, reload]);

  const refresh = () => { setLoading(true); setReload(current => current + 1); };
  const minimum = deposits?.min_deposit_cents ?? 1000;
  const availableMethods = paymentMethods.filter(item => deposits?.methods[item].available);
  const selectedMethod = availableMethods.includes(method) ? method : availableMethods[0];
  const live = deposits?.methods.coinpayments.mode === "live";
  const demo = deposits?.methods.coinpayments.mode === "demo";
  const balance = history?.wallet.balance_micros ?? account.wallet.balance_micros;

  const startDeposit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cents = amountInCents(depositAmount);
    if (activity || loading || !selectedMethod) return;
    setCheckout(null);
    if (cents < minimum) {
      setMessage({ text: `أدخل مبلغاً صالحاً يبدأ من ${dollars(minimum)}.`, tone: "error" });
      return;
    }
    setActivity("deposit");
    setMessage(null);
    try {
      if (live) {
        depositOperation.current = operationKey(depositOperation.current, `${account.id}:${cents}`);
        const row = await releaseRequest<DepositRow>("/api/deposits/coinpayments", {
          method: "POST",
          body: JSON.stringify({ amount_cents: cents, idempotency_key: depositOperation.current.key }),
        });
        setCheckout(row.checkout_url ?? null);
        if (row.checkout_url) setMessage({ text: "الفاتورة جاهزة. أكمل الدفع في CoinPayments.", tone: "success" });
        else setMessage({ text: `حالة الإيداع ${statusNames[row.status]}. يمكنك متابعته من السجل.` });
        if (row.status === "creating" || row.status === "needs_review") return;
      } else {
        await releaseRequest("/api/deposits/demo", {
          method: "POST", body: JSON.stringify({ amount_cents: cents, method: selectedMethod }),
        });
        setMessage({ text: "تم الإيداع التجريبي وتحديث رصيد المحفظة.", tone: "success" });
      }
      depositOperation.current = null;
      setDepositAmount("");
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      setActivity(null);
      refresh();
    }
  };

  const startWithdrawal = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cents = amountInCents(withdrawAmount);
    if (!demo || activity || loading || !selectedMethod) return;
    if (cents < 500) {
      setMessage({ text: "أدخل مبلغاً يبدأ من $5.00.", tone: "error" });
      return;
    }
    setActivity("withdraw");
    setMessage(null);
    try {
      await releaseRequest("/api/withdrawals", { method: "POST", body: JSON.stringify({ amount_cents: cents, method: selectedMethod }) });
      setMessage({ text: "أُرسل طلب السحب التجريبي للمراجعة.", tone: "success" });
      setWithdrawAmount("");
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      setActivity(null);
      refresh();
    }
  };

  const openPanel = (next: typeof panel) => { setPanel(next); setMessage(null); };
  const methodPicker = <label className="funds-field">طريقة الدفع
    <select value={selectedMethod ?? ""} onChange={event => setMethod(event.target.value as PaymentMethod)} disabled={!selectedMethod || loading || !!activity}>
      {!selectedMethod && <option value="">{loading ? "جارٍ تحميل الطرق…" : "لا توجد طرق متاحة"}</option>}
      {availableMethods.map(item => <option key={item} value={item}>{methodNames[item]}</option>)}
    </select>
  </label>;

  return <section className="funds-view funds-wallet" dir="rtl" data-panel={panel}>
    <header className="funds-wallet-header">
      <button className="funds-action dark funds-back" type="button" onClick={onHome} aria-label="العودة إلى الرئيسية"><Home /></button>
      <h1>محفظتي</h1>
      <span className="funds-wallet-header-coin" aria-hidden="true"><Coins /></span>
    </header>
    <div className="funds-grid">
      <div className="funds-stack funds-wallet-summary">
        <div className="funds-wallet-hero">
          <div className="funds-wallet-balance">
            <strong><bdi dir="ltr"><span className="funds-wallet-currency">$</span>{money(balance).slice(1)}</bdi></strong>
            <span className="funds-wallet-caption">الرصيد الحالي</span>
          </div>
          <div className="funds-wallet-coin-pile left" aria-hidden="true" />
          <div className="funds-wallet-coin-pile right" aria-hidden="true" />
        </div>
        <div className="funds-shortcuts" aria-label="إجراءات المحفظة">
          <button type="button" className={`funds-action blue ${panel === "history" ? "selected" : ""}`} aria-pressed={panel === "history"} onClick={() => openPanel("history")}><List aria-hidden="true" /> سجل المعاملات</button>
          <button type="button" className={`funds-action green ${panel === "withdraw" ? "selected" : ""}`} aria-pressed={panel === "withdraw"} onClick={() => openPanel("withdraw")}><Wallet aria-hidden="true" /> سحب الرصيد</button>
        </div>
        <div className="funds-wallet-foot">
          <p className="funds-wallet-disclaimer">رصيد تجريبي — بلا قيمة نقدية</p>
          <button type="button" className="funds-action dark" aria-pressed={panel === "deposit"} onClick={() => openPanel("deposit")}><ArrowDownToLine /> الإيداع</button>
          <p className="funds-wallet-score">نقاط الجولات <bdi>{((history?.wallet ?? account.wallet).permanent_score_micros / 1_000_000).toFixed(3)} SNK</bdi></p>
        </div>
        {(live || (deposits?.hosted_deposit_micros ?? 0) > 0) && <section className="funds-card">
          <h2><WalletCards /> إيداعات CoinPayments</h2>
          <bdi>{money(deposits?.hosted_deposit_micros ?? 0)}</bdi>
          <p className="funds-message">رصيد منفصل عن رصيد اللعب. يتحدّث بعد تأكيد الدفع.</p>
        </section>}
        {panel === "overview" && loadError && <div className="funds-stack"><Notice message={{ text: loadError, tone: "error" }} /><button type="button" className="funds-action dark" onClick={refresh} disabled={loading}>إعادة التحميل</button></div>}
      </div>
      {panel !== "overview" && <div className="funds-stack funds-wallet-details">
        <button type="button" className="funds-text-button" onClick={() => openPanel("overview")}>نظرة عامة على المحفظة</button>
        {loadError && <div className="funds-stack"><Notice message={{ text: loadError, tone: "error" }} /><button type="button" className="funds-action dark" onClick={refresh} disabled={loading}>إعادة التحميل</button></div>}
        {panel === "deposit" && <section className="funds-card">
          <h2><ArrowDownToLine /> {live ? "الإيداع عبر CoinPayments" : "الإيداع"}</h2>
          <form className="funds-form" onSubmit={startDeposit}>
            {methodPicker}
            <AmountInput value={depositAmount} onChange={setDepositAmount} disabled={!!activity}>المبلغ بالدولار</AmountInput>
            <p className="funds-message">الحد الأدنى <bdi>{dollars(minimum)}</bdi>. {demo && "عمليات الإيداع الحالية تجريبية."}</p>
            <button type="submit" className="funds-action" disabled={loading || !selectedMethod || !!activity}>{activity === "deposit" ? "جارٍ الإعداد…" : live ? "إنشاء فاتورة الدفع" : "إيداع تجريبي"}</button>
          </form>
          {checkout && <a className="funds-action green funds-checkout" href={checkout} target="_blank" rel="noopener noreferrer">المتابعة إلى CoinPayments</a>}
        </section>}
        {panel === "withdraw" && <section className="funds-card">
          <h2><ArrowUpFromLine /> السحب</h2>
          {loading && <p className="funds-message" role="status">جارٍ تحميل الطرق…</p>}
          {live && <p className="funds-message">السحب الحقيقي غير متاح حالياً.</p>}
          {demo && <form className="funds-form" onSubmit={startWithdrawal}>
            {methodPicker}
            <AmountInput value={withdrawAmount} onChange={setWithdrawAmount} disabled={!!activity}>المبلغ بالدولار</AmountInput>
            <p className="funds-message">الحد الأدنى <bdi>$5.00</bdi>. طلب تجريبي يخضع للمراجعة.</p>
            <button type="submit" className="funds-action green" disabled={loading || !selectedMethod || !!activity}>{activity === "withdraw" ? "جارٍ الإرسال…" : "إرسال طلب سحب تجريبي"}</button>
          </form>}
        </section>}
        <Notice message={message} />
        {panel === "history" && <>
          <section className="funds-card">
            <h2><History /> سجل الرصيد التجريبي</h2>
            {history ? <LedgerList rows={history.entries} /> : loading && <p className="funds-message" role="status">جارٍ التحميل…</p>}
          </section>
          <section className="funds-card">
            <h2><Coins /> سجل الإيداعات</h2>
            {deposits && <DepositList rows={deposits.deposits} />}
            <button type="button" className="funds-action dark" disabled={loading} onClick={refresh}>تحديث السجل</button>
          </section>
        </>}
      </div>}
    </div>
  </section>;
}

function Pagination({ offset, total, onChange }: { offset: number; total: number; onChange: (value: number) => void }) {
  if (total <= PAGE_SIZE) return null;
  return <div className="funds-admin-actions" aria-label="صفحات النتائج">
    <button type="button" className="funds-action dark" disabled={offset === 0} onClick={() => onChange(Math.max(offset - PAGE_SIZE, 0))}>السابق</button>
    <span className="funds-details"><bdi>{`${offset + 1}–${Math.min(offset + PAGE_SIZE, total)} / ${total}`}</bdi></span>
    <button type="button" className="funds-action dark" disabled={offset + PAGE_SIZE >= total} onClick={() => onChange(offset + PAGE_SIZE)}>التالي</button>
  </div>;
}

function AdminMatchmaking() {
  const [minimum, setMinimum] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<Message | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    void releaseRequest<MatchmakingConfig>("/api/admin/config/matchmaking", { signal: request.signal }).then(config => {
      if (request.signal.aborted) return;
      setMinimum(config.min_round_players);
      setDraft(String(config.min_round_players));
    }).catch(error => {
      if (!request.signal.aborted) setMessage({ text: requestMessage(error), tone: "error" });
    });
    return () => request.abort();
  }, [attempt]);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (minimum === null || saving) return;
    const players = Number(draft);
    if (!Number.isInteger(players) || players < 2 || players > 30) {
      setMessage({ text: "أدخل عدداً صحيحاً من ٢ إلى ٣٠.", tone: "error" });
      return;
    }
    if (players === minimum) return;

    setSaving(true);
    setMessage(null);
    try {
      const config = await releaseRequest<MatchmakingConfig>("/api/admin/config/matchmaking", {
        method: "PATCH",
        body: JSON.stringify({ min_round_players: players }),
      });
      setMinimum(config.min_round_players);
      setDraft(String(config.min_round_players));
      setMessage({ text: "تم حفظ الحد الأدنى.", tone: "success" });
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      setSaving(false);
    }
  };

  return <section className="funds-card funds-matchmaking" aria-labelledby="admin-matchmaking-title">
    <div>
      <h2 id="admin-matchmaking-title"><Users aria-hidden="true" /> بدء الجولات</h2>
      <p className="funds-message" id="admin-matchmaking-hint">تنتظر الجولة انضمام هذا العدد من اللاعبين الحقيقيين قبل أن تبدأ.</p>
    </div>
    {minimum !== null ? <form className="funds-inline-form" onSubmit={save} aria-busy={saving} noValidate>
      <label className="funds-field">الحد الأدنى للاعبين الحقيقيين
        <input type="number" min={2} max={30} step={1} required inputMode="numeric" dir="ltr"
          value={draft} aria-describedby="admin-matchmaking-hint" disabled={saving}
          onChange={event => { setDraft(event.target.value); setMessage(null); }} />
      </label>
      <button className="funds-action" type="submit" disabled={saving || Number(draft) === minimum}>{saving ? "جارٍ الحفظ…" : "حفظ العدد"}</button>
    </form> : message ? <button className="funds-action dark funds-matchmaking-retry" type="button" onClick={() => {
      setMessage(null);
      setAttempt(current => current + 1);
    }}>إعادة التحميل</button> : <p className="funds-message" role="status">جارٍ تحميل الإعداد…</p>}
    <Notice message={message} />
  </section>;
}

function AdminFunds({ onHome }: ScreenProps) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [userOffset, setUserOffset] = useState(0);
  const [depositOffset, setDepositOffset] = useState(0);
  const [depositStatus, setDepositStatus] = useState<DepositStatus | "">("");
  const [selected, setSelected] = useState<AdminUser | null>(null);
  const [userData, setUserData] = useState<{ users: AdminUser[]; total: number } | null>(null);
  const [depositData, setDepositData] = useState<{ deposits: AdminDeposit[]; total: number } | null>(null);
  const [userError, setUserError] = useState("");
  const [depositError, setDepositError] = useState("");
  const [reloadUsers, setReloadUsers] = useState(0);
  const [reloadDeposits, setReloadDeposits] = useState(0);
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [direction, setDirection] = useState<"credit" | "debit">("credit");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<Message | null>(null);
  const adjustmentOperation = useRef<Operation | null>(null);

  useEffect(() => {
    const request = new AbortController();
    const args = new URLSearchParams({ q: query, limit: String(PAGE_SIZE), offset: String(userOffset) });
    void releaseRequest<{ users: AdminUser[]; total: number }>(`/api/admin/users?${args}`, { signal: request.signal }).then(data => {
      if (request.signal.aborted) return;
      setUserData(data);
      setUserError("");
    }).catch(error => { if (!request.signal.aborted) setUserError(requestMessage(error)); });
    return () => request.abort();
  }, [query, userOffset, reloadUsers]);

  useEffect(() => {
    const request = new AbortController();
    const args = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(depositOffset) });
    if (depositStatus) args.set("status", depositStatus);
    void releaseRequest<{ deposits: AdminDeposit[]; total: number }>(`/api/admin/deposits?${args}`, { signal: request.signal }).then(data => {
      if (request.signal.aborted) return;
      setDepositData(data);
      setDepositError("");
    }).catch(error => { if (!request.signal.aborted) setDepositError(requestMessage(error)); });
    return () => request.abort();
  }, [depositStatus, depositOffset, reloadDeposits]);

  const changeUser = (user: AdminUser) => {
    setSelected(user);
    setAmount("");
    setReason("");
    setMessage(null);
  };

  const adjustWallet = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selected || busy) return;
    const cents = amountInCents(amount) * (direction === "credit" ? 1 : -1);
    if (!cents || reason.trim().length < 3) {
      setMessage({ text: "أدخل مبلغاً صالحاً وسبباً من ثلاثة أحرف على الأقل.", tone: "error" });
      return;
    }
    const cleanReason = reason.trim();
    const target = selected.id;
    setBusy(true);
    setMessage(null);
    try {
      adjustmentOperation.current = operationKey(adjustmentOperation.current, JSON.stringify([target, cents, cleanReason]));
      const result = await releaseRequest<{ balance_micros: number }>(`/api/admin/users/${encodeURIComponent(target)}/wallet/adjustments`, {
        method: "POST",
        body: JSON.stringify({ amount_cents: cents, reason: cleanReason, idempotency_key: adjustmentOperation.current.key }),
      });
      adjustmentOperation.current = null;
      setSelected(current => current?.id === target ? { ...current, balance_micros: result.balance_micros } : current);
      setAmount("");
      setReason("");
      setMessage({ text: `تم تسجيل التعديل. الرصيد التجريبي ${money(result.balance_micros)}.`, tone: "success" });
      setReloadUsers(current => current + 1);
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      setBusy(false);
    }
  };

  return <section className="funds-view" dir="rtl">
    <FundsHeader title="لوحة الإدارة" badge="صلاحية الإدارة" onHome={onHome} />
    <AdminMatchmaking />
    <div className="funds-grid funds-admin-grid">
      <div className="funds-stack">
        <section className="funds-card">
          <h2><Search /> حسابات اللاعبين</h2>
          <form className="funds-inline-form" onSubmit={event => {
            event.preventDefault(); setUserError(""); setUserData(null); setUserOffset(0); setQuery(search.trim()); setReloadUsers(current => current + 1);
          }}>
            <label className="funds-field">بحث
              <input value={search} onChange={event => setSearch(event.target.value)} maxLength={100} placeholder="الاسم أو رقم SNK أو بيانات الاتصال" />
            </label>
            <button type="submit" className="funds-action dark">بحث</button>
          </form>
          {userError && <Notice message={{ text: userError, tone: "error" }} />}
          {!userData && !userError && <p className="funds-message" role="status">جارٍ التحميل…</p>}
          {userData?.users.length === 0 && <p className="funds-message">لا توجد حسابات مطابقة.</p>}
          <ul className="funds-list">{userData?.users.map(user => <li key={user.id} className="funds-record">
            <div>
              <strong>{user.display_name} {user.role === "admin" && <span className="funds-status">مدير</span>}</strong>
              <small><bdi>{user.snk_id}</bdi> · <bdi>{user.email ?? user.phone}</bdi></small>
              <small>تجريبي <bdi>{money(user.balance_micros)}</bdi> · إيداعات <bdi>{money(user.hosted_deposit_micros)}</bdi></small>
            </div>
            <button type="button" className={`funds-action dark ${user.id === selected?.id ? "selected" : ""}`} aria-label={`تعديل رصيد ${user.display_name}`} aria-pressed={user.id === selected?.id} onClick={() => changeUser(user)} disabled={busy}>تعديل الرصيد</button>
          </li>)}</ul>
          {userData && <Pagination offset={userOffset} total={userData.total} onChange={value => { setUserData(null); setUserError(""); setUserOffset(value); }} />}
        </section>
        {selected && <section className="funds-card">
          <h2><WalletCards /> تعديل الرصيد التجريبي</h2>
          <p className="funds-message">{selected.display_name} · <bdi>{selected.snk_id}</bdi> · الرصيد <bdi>{money(selected.balance_micros)}</bdi></p>
          <form className="funds-form" onSubmit={adjustWallet}>
            <label className="funds-field">العملية
              <select value={direction} onChange={event => setDirection(event.target.value as typeof direction)} disabled={busy}>
                <option value="credit">إضافة إلى الرصيد</option><option value="debit">خصم من الرصيد</option>
              </select>
            </label>
            <AmountInput value={amount} onChange={setAmount} disabled={busy}>المبلغ بالدولار</AmountInput>
            <label className="funds-field">سبب التعديل
              <input value={reason} onChange={event => setReason(event.target.value)} required minLength={3} maxLength={400} disabled={busy} />
            </label>
            <button type="submit" className={`funds-action ${direction === "debit" ? "danger" : ""}`} disabled={busy}>{busy ? "جارٍ التسجيل…" : direction === "credit" ? "تسجيل الإضافة" : "تسجيل الخصم"}</button>
          </form>
          <Notice message={message} />
        </section>}
      </div>
      <section className="funds-card">
        <h2><Coins /> متابعة الإيداعات</h2>
        <div className="funds-inline-form">
          <label className="funds-field">الحالة
            <select value={depositStatus} onChange={event => {
              setDepositData(null); setDepositError(""); setDepositOffset(0); setDepositStatus(event.target.value as typeof depositStatus);
            }}>
              <option value="">كل الحالات</option>
              {Object.entries(statusNames).map(([status, name]) => <option key={status} value={status}>{name}</option>)}
            </select>
          </label>
          <button type="button" className="funds-action dark" onClick={() => { setDepositData(null); setDepositError(""); setReloadDeposits(current => current + 1); }}>تحديث</button>
        </div>
        {depositError && <Notice message={{ text: depositError, tone: "error" }} />}
        {!depositData && !depositError && <p className="funds-message" role="status">جارٍ التحميل…</p>}
        {depositData?.deposits.length === 0 && <p className="funds-message">لا توجد إيداعات في هذه القائمة.</p>}
        <ul className="funds-list">{depositData?.deposits.map(row => <li key={row.id} className="funds-record">
          <div>
            <strong>{row.display_name} · <bdi>{row.snk_id}</bdi></strong>
            <small>{methodNames[row.method] ?? row.method} · {row.mode === "live" ? "حقيقي" : "تجريبي"} · {statusNames[row.status]}</small>
            <small><time dateTime={row.created_at}>{timestamp(row.created_at)}</time>{row.provider_invoice_id && <> · <bdi>{row.provider_invoice_id}</bdi></>}</small>
          </div>
          <bdi>{money(row.amount_micros)}</bdi>
        </li>)}</ul>
        {depositData && <Pagination offset={depositOffset} total={depositData.total} onChange={value => { setDepositData(null); setDepositError(""); setDepositOffset(value); }} />}
      </section>
    </div>
  </section>;
}

export function ReleaseAdmin(props: ScreenProps) {
  if (props.account.role === "admin") return <AdminFunds {...props} />;
  return <section className="funds-view" dir="rtl">
    <FundsHeader title="لوحة الإدارة" onHome={props.onHome} />
    <div className="funds-card"><h2><ShieldCheck /> صلاحية الإدارة مطلوبة</h2></div>
  </section>;
}
