"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDownToLine, ArrowUpFromLine, Coins, History, Home, List, Wallet, WalletCards } from "lucide-react";
import { amountInCents, dollars, operationKey, money, releaseRequest, requestMessage, type Account, type Operation, type WalletData } from "@/lib/release-api";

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
type Message = { text: string; tone?: "success" | "error" };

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
