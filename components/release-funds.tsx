"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDownToLine, ArrowUpFromLine, Coins, History, Home, List, Wallet, WalletCards } from "lucide-react";
import { amountInCents, balanceNotice, dollars, operationKey, money, releaseRequest, requestMessage, type Account, type Operation, type WalletData } from "@/lib/release-api";
import { ledgerBalances, walletBalances } from "@/lib/wallet-balances";
import { payoutErrorMessage } from "@/lib/payout-display";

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
  mode?: "demo" | "live";
  min_withdrawal_cents?: number;
  withdrawal_fee_bps?: number;
  withdrawals_available?: boolean;
  withdrawal_methods?: Record<PaymentMethod, { available: boolean; mode: "demo" | "live" }>;
  deposits: DepositRow[];
  methods: Record<PaymentMethod, { available: boolean; mode: "demo" | "live" }>;
  min_deposit_cents: number;
  hosted_deposit_micros: number;
};
type LedgerRow = { id: string; kind: string; amount_micros: number; balance_type?: "cash" | "bonus" | "mixed"; bonus_amount_micros?: number; cash_amount_micros?: number; created_at: string };
type WalletHistory = { wallet: WalletData; entries: LedgerRow[] };
type WithdrawalRow = { automation?: boolean; provider_withdrawal_id?: string | null; payout_currency?: string | null; payout_amount?: string | null; provider_error?: string | null; id: string; amount_micros: number; status: string; mode: "demo" | "live"; method: PaymentMethod; destination: string | null; payout_reference: string | null; fee_micros?: number; payout_micros?: number; created_at: string };
type PayoutOptions = {
  automation_enabled: boolean;
  currencies: { code: string; name: string; network: string }[];
  min_withdrawal_cents: number;
  fee_bps: number;
};
type PayoutQuote = {
  id: string;
  amount_micros: number;
  fee_micros: number;
  currency: string;
  address: string;
  destination_tag: string | null;
  coin_amount: string;
  network_fee: string;
  receive_amount: string;
  expires_at: string;
  network_fee_paid_by: "receiver";
};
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
  round_winner_payout: "مكافأة الفوز بالجولة", coinpayments_deposit: "إيداع CoinPayments",
  withdrawal_refund: "إعادة طلب السحب",
};

const withdrawalStatusNames: Record<string, string> = {
  pending: "قيد المراجعة", queued: "في انتظار التنفيذ الآلي", submitting: "جارٍ إرسال التحويل",
  submitted: "جارٍ تأكيد التحويل", needs_review: "تتحقق الإدارة من حالة التحويل",
  approved: "تم السحب", rejected: "أُعيد المبلغ إلى رصيدك",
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
  return <ul className="funds-list">{rows.map(row => {
    const value = ledgerBalances(row);
    return <li className="funds-record" key={row.id}>
      {row.amount_micros < 0 ? <ArrowUpFromLine aria-hidden="true" /> : <ArrowDownToLine aria-hidden="true" />}
      <div><strong>{ledgerNames[row.kind] ?? "حركة في المحفظة"}</strong><time dateTime={row.created_at}>{timestamp(row.created_at)}</time></div>
      <div className="funds-record-balances"><span>نقدي <bdi className={value.cash < 0 ? "negative" : undefined}>{signedMoney(value.cash)}</bdi></span>{value.bonus !== 0 && <small>رصيد لعب <bdi>{signedMoney(value.bonus)}</bdi></small>}</div>
    </li>;
  })}</ul>;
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
  const [withdrawals, setWithdrawals] = useState<WithdrawalRow[]>([]);
  const [payoutOptions, setPayoutOptions] = useState<PayoutOptions | null>(null);
  const [payoutOptionsError, setPayoutOptionsError] = useState("");
  const [currency, setCurrency] = useState("");
  const [payoutAddress, setPayoutAddress] = useState("");
  const [destinationTag, setDestinationTag] = useState("");
  const [quote, setQuote] = useState<PayoutQuote | null>(null);
  const [quoteClock, setQuoteClock] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [panel, setPanel] = useState<"overview" | "deposit" | "history" | "withdraw">("overview");
  const [method, setMethod] = useState<PaymentMethod>("coinpayments");
  const [depositAmount, setDepositAmount] = useState("");
  const [withdrawAmount, setWithdrawAmount] = useState("");
  const [destination, setDestination] = useState("");
  const [activity, setActivity] = useState<"deposit" | "withdraw" | "quote" | null>(null);
  const [message, setMessage] = useState<Message | null>(null);
  const [checkout, setCheckout] = useState<string | null>(null);
  const depositOperation = useRef<Operation | null>(null);
  const withdrawalOperation = useRef<Operation | null>(null);
  const withdrawalPending = useRef(false);
  const quoteFormRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    const request = new AbortController();
    void Promise.allSettled([
      releaseRequest<WalletHistory>("/api/wallet", { signal: request.signal }),
      releaseRequest<DepositData>("/api/deposits", { signal: request.signal }),
      releaseRequest<{ withdrawals: WithdrawalRow[] }>("/api/withdrawals", { signal: request.signal }),
      releaseRequest<PayoutOptions>("/api/withdrawals/options", { signal: request.signal }),
    ]).then(([walletResult, depositResult, withdrawalResult, optionsResult]) => {
      if (request.signal.aborted) return;
      if (walletResult.status === "fulfilled") setHistory(walletResult.value);
      else setHistory(null);
      if (depositResult.status === "fulfilled") setDeposits(depositResult.value);
      else setDeposits(null);
      if (withdrawalResult.status === "fulfilled") setWithdrawals(withdrawalResult.value.withdrawals);
      if (optionsResult.status === "fulfilled") {
        setPayoutOptions(optionsResult.value);
        setPayoutOptionsError("");
      } else {
        setPayoutOptions(null);
        setPayoutOptionsError(requestMessage(optionsResult.reason));
      }
      const error = walletResult.status === "rejected" ? walletResult.reason : depositResult.status === "rejected" ? depositResult.reason : null;
      setLoadError(error ? requestMessage(error) : "");
      setLoading(false);
    });
    return () => request.abort();
  }, [account.id, reload]);

  const refresh = () => { setLoading(true); setReload(current => current + 1); };
  const minimum = deposits?.min_deposit_cents ?? 1000;
  const live = (deposits?.mode ?? account.mode ?? deposits?.methods.coinpayments.mode) === "live";
  const demo = !live;
  const automatic = live && payoutOptions?.automation_enabled === true;
  const withdrawalReady = (!live || payoutOptions !== null) && deposits?.withdrawals_available !== false;
  const payoutCurrencies = payoutOptions?.currencies ?? [];
  const selectedCurrency = payoutCurrencies.some(item => item.code === currency) ? currency : payoutCurrencies[0]?.code ?? "";
  const quoteExpires = quote ? Date.parse(quote.expires_at) : 0;
  const quoteSeconds = Math.max(0, Math.ceil((quoteExpires - quoteClock) / 1000));
  const quoteExpired = quote !== null && (!Number.isFinite(quoteExpires) || quoteSeconds === 0);
  const quoteMatchesInputs = quote !== null && quote.currency === selectedCurrency
    && quote.address === payoutAddress.trim() && (quote.destination_tag ?? "") === destinationTag.trim();
  const withdrawalMinimum = payoutOptions?.min_withdrawal_cents ?? deposits?.min_withdrawal_cents ?? 500;
  const feeBps = payoutOptions?.fee_bps ?? deposits?.withdrawal_fee_bps ?? 0;
  const withdrawalGross = amountInCents(withdrawAmount) * 10_000;
  const withdrawalFee = Math.floor(withdrawalGross * feeBps / 10_000);
  const methods = panel === "withdraw" ? deposits?.withdrawal_methods ?? deposits?.methods : deposits?.methods;
  const availableMethods = paymentMethods.filter(item => methods?.[item].available);
  const selectedMethod = availableMethods.includes(method) ? method : availableMethods[0];
  const balances = walletBalances(history?.wallet ?? account.wallet);
  const balance = balances.cash;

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

  useEffect(() => {
    if (!quote) return;
    quoteFormRef.current?.focus({ preventScroll: true });
    quoteFormRef.current?.scrollIntoView({ block: "nearest" });
    const timer = window.setInterval(() => setQuoteClock(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [quote]);

  const clearQuote = () => { setQuote(null); setMessage(null); };
  const reviewWithdrawal = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cents = amountInCents(withdrawAmount);
    if (!automatic || withdrawalPending.current || activity || loading || !selectedCurrency) return;
    if (cents < withdrawalMinimum || cents * 10_000 > balance) {
      setMessage({ text: cents * 10_000 > balance ? "المبلغ أكبر من الرصيد النقدي القابل للسحب." : `أدخل مبلغاً يبدأ من ${dollars(withdrawalMinimum)}.`, tone: "error" });
      return;
    }
    if (payoutAddress.trim().length < 8) {
      setMessage({ text: "أدخل عنوان المحفظة على الشبكة المحددة.", tone: "error" });
      return;
    }
    withdrawalPending.current = true;
    setActivity("quote");
    setMessage(null);
    setQuote(null);
    try {
      const result = await releaseRequest<PayoutQuote>("/api/withdrawals/quote", {
        method: "POST",
        body: JSON.stringify({ amount_cents: cents, currency: selectedCurrency, address: payoutAddress.trim(), ...(destinationTag.trim() ? { destination_tag: destinationTag.trim() } : {}) }),
      });
      setQuote(result);
      setQuoteClock(Date.now());
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      withdrawalPending.current = false;
      setActivity(null);
    }
  };

  const startWithdrawal = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cents = amountInCents(withdrawAmount);
    if (withdrawalPending.current || activity || loading || !selectedMethod || !withdrawalReady) return;
    if (cents < withdrawalMinimum) {
      setMessage({ text: `أدخل مبلغاً يبدأ من ${dollars(withdrawalMinimum)}.`, tone: "error" });
      return;
    }
    if (cents * 10_000 > balance) {
      setMessage({ text: "المبلغ أكبر من الرصيد النقدي القابل للسحب.", tone: "error" });
      return;
    }
    if (automatic && (!quote || quoteExpired || !quoteMatchesInputs || quote.amount_micros !== cents * 10_000)) {
      setMessage({ text: "راجع تفاصيل التحويل للحصول على عرض صالح قبل التأكيد.", tone: "error" });
      return;
    }
    const payoutDestination = destination.trim();
    if (live && !automatic && payoutDestination.length < 10) {
      setMessage({ text: "أدخل عنوان محفظتك واسم العملة وشبكتها.", tone: "error" });
      return;
    }
    withdrawalPending.current = true;
    setActivity("withdraw");
    setMessage(null);
    try {
      withdrawalOperation.current = operationKey(withdrawalOperation.current, JSON.stringify([account.id, cents, selectedMethod, automatic ? quote?.id : payoutDestination]));
      await releaseRequest("/api/withdrawals", { method: "POST", body: JSON.stringify({
        amount_cents: cents, method: selectedMethod, idempotency_key: withdrawalOperation.current.key,
        ...(automatic ? { quote_id: quote!.id } : live ? { destination: payoutDestination } : {}),
      }) });
      withdrawalOperation.current = null;
      setMessage({ text: automatic ? "تم حجز المبلغ وإرسال طلب السحب الآلي. يمكنك متابعة التحويل من السجل." : live ? "أُرسل طلب السحب للمراجعة والتنفيذ اليدوي. يمكنك متابعة حالته من السجل." : "أُرسل طلب السحب التجريبي للمراجعة.", tone: "success" });
      setWithdrawAmount("");
      setDestination("");
      setPayoutAddress("");
      setDestinationTag("");
      setQuote(null);
    } catch (error) {
      setMessage({ text: requestMessage(error), tone: "error" });
    } finally {
      withdrawalPending.current = false;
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
            <span className="funds-wallet-caption">رصيد نقدي قابل للسحب</span>
          </div>
          <div className="funds-wallet-coin-pile left" aria-hidden="true" />
          <div className="funds-wallet-coin-pile right" aria-hidden="true" />
        </div>
        <dl className="funds-balance-split">
          <div><dt>رصيد لعب غير قابل للسحب</dt><dd><bdi>{money(balances.bonus)}</bdi></dd></div>
          <div><dt>إجمالي المتاح للعب</dt><dd><bdi>{money(balances.playable)}</bdi></dd></div>
        </dl>
        <p className="funds-credit-note">رصيد اللعب نفسه غير قابل للسحب ويُستخدم للدخول والمزايا. نجوم الجولات الجديدة تمنح مكاسب نقدية عند الفوز كآخر ناجٍ أو إتمام سحب الحلبة، حتى عند الدخول بتذكرة أو رصيد لعب. فتح الفئات الأعلى يتطلب إيداعاً فعلياً.</p>
        <div className="funds-shortcuts" aria-label="إجراءات المحفظة">
          <button type="button" className={`funds-action blue ${panel === "history" ? "selected" : ""}`} aria-pressed={panel === "history"} onClick={() => openPanel("history")}><List aria-hidden="true" /> سجل المعاملات</button>
          <button type="button" className={`funds-action green ${panel === "withdraw" ? "selected" : ""}`} aria-pressed={panel === "withdraw"} onClick={() => openPanel("withdraw")}><Wallet aria-hidden="true" /> سحب الرصيد</button>
        </div>
        <div className="funds-wallet-foot">
          <p className="funds-wallet-disclaimer">{balanceNotice(live ? "live" : "demo")}</p>
          <button type="button" className="funds-action dark" aria-pressed={panel === "deposit"} onClick={() => openPanel("deposit")}><ArrowDownToLine /> الإيداع</button>
          <p className="funds-wallet-score">نقاط الجولات <bdi>{((history?.wallet ?? account.wallet).permanent_score_micros / 1_000_000).toFixed(3)} SNK</bdi></p>
        </div>
        {(deposits?.hosted_deposit_micros ?? 0) > 0 && <section className="funds-card">
          <h2><WalletCards /> إيداعات CoinPayments</h2>
          <bdi>{money(deposits?.hosted_deposit_micros ?? 0)}</bdi>
          <p className="funds-message">إيداعات سابقة بانتظار تسوية الإدارة.</p>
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
          <h2><ArrowUpFromLine /> سحب الرصيد النقدي</h2>
          <p className="funds-message">القابل للسحب <bdi>{money(balance)}</bdi>. رصيد اللعب <bdi>{money(balances.bonus)}</bdi> غير قابل للسحب مباشرة. تُضاف مكاسب النجوم إلى النقد بعد حفظها في الحلبة.</p>
          {loading && <p className="funds-message" role="status">جارٍ تحميل الطرق…</p>}
          {live && payoutOptionsError && <div className="funds-stack">
            <p className="funds-message error" role="alert">{payoutOptionsError}</p>
            <button type="button" className="funds-action dark" onClick={refresh} disabled={loading}>إعادة تحميل خيارات السحب</button>
          </div>}
          <form className="funds-form" onSubmit={automatic ? reviewWithdrawal : startWithdrawal}>
            {methodPicker}
            <AmountInput value={withdrawAmount} onChange={value => { setWithdrawAmount(value); clearQuote(); }} disabled={!!activity}>المبلغ بالدولار</AmountInput>
            {automatic ? <>
              <label className="funds-field">العملة والشبكة
                <select value={selectedCurrency} onChange={event => { setCurrency(event.target.value); clearQuote(); }} disabled={!!activity || !selectedCurrency}>
                  {!selectedCurrency && <option value="">لا توجد عملات متاحة للسحب حالياً</option>}
                  {payoutCurrencies.map(item => <option key={item.code} value={item.code}>{item.name} · {item.network}</option>)}
                </select>
              </label>
              <label className="funds-field">عنوان المحفظة على الشبكة المحددة
                <input value={payoutAddress} onChange={event => { setPayoutAddress(event.target.value); clearQuote(); }} dir="ltr" minLength={8} maxLength={250} required disabled={!!activity} autoComplete="off" />
              </label>
              <label className="funds-field">وسم الوجهة أو المذكرة، عند الحاجة
                <input value={destinationTag} onChange={event => { setDestinationTag(event.target.value); clearQuote(); }} dir="ltr" maxLength={128} disabled={!!activity} autoComplete="off" />
              </label>
            </> : live && <label className="funds-field">عنوان المحفظة والعملة والشبكة
              <textarea value={destination} onChange={event => setDestination(event.target.value)} dir="ltr" minLength={10} maxLength={250} required rows={3} disabled={!!activity} placeholder="USDT · TRC20 · T…" />
            </label>}
            {!automatic && live && withdrawalFee > 0 && <p className="funds-message">رسوم السحب <bdi>{money(withdrawalFee)}</bdi> · صافي التحويل <bdi>{money(withdrawalGross - withdrawalFee)}</bdi></p>}
            <p className="funds-message">الحد الأدنى <bdi>{dollars(withdrawalMinimum)}</bdi>. {automatic ? "راجع العملة والشبكة والعنوان والمبلغ المستلم قبل تأكيد التحويل." : live ? "تراجع الإدارة الطلب وتنفذ التحويل يدوياً إلى العنوان المحدد." : "طلب تجريبي يخضع للمراجعة."}</p>
            <button type="submit" className="funds-action green" disabled={loading || !withdrawalReady || !selectedMethod || !!activity || balance < withdrawalMinimum * 10_000 || (automatic && !selectedCurrency)}>
              {activity === "quote" ? "جارٍ احتساب التحويل…" : activity === "withdraw" ? "جارٍ الإرسال…" : automatic ? quote ? "تحديث عرض التحويل" : "مراجعة التحويل" : live ? "إرسال طلب السحب" : "إرسال طلب سحب تجريبي"}
            </button>
          </form>
          {automatic && quote && <form ref={quoteFormRef} tabIndex={-1} className="funds-payout-quote" onSubmit={startWithdrawal} aria-label="تأكيد السحب الآلي">
            <h3>تفاصيل التحويل</h3>
            <dl>
              <div><dt>المبلغ المحجوز من الرصيد النقدي</dt><dd><bdi>{money(quote.amount_micros)}</bdi></dd></div>
              <div><dt>رسوم السحب</dt><dd><bdi>{money(quote.fee_micros)}</bdi></dd></div>
              <div><dt>العملة والشبكة</dt><dd><bdi>{payoutCurrencies.find(item => item.code === quote.currency)?.network ?? quote.currency} · {quote.currency}</bdi></dd></div>
              <div><dt>مبلغ العملة قبل رسوم الشبكة</dt><dd><bdi>{quote.coin_amount} {quote.currency}</bdi></dd></div>
              <div><dt>رسوم الشبكة</dt><dd><bdi>{quote.network_fee} {quote.currency}</bdi></dd></div>
              <div className="funds-payout-receive"><dt>المبلغ المتوقع استلامه</dt><dd><bdi>{quote.receive_amount} {quote.currency}</bdi></dd></div>
              <div><dt>عنوان الوجهة</dt><dd><bdi>{quote.address}</bdi></dd></div>
              {quote.destination_tag && <div><dt>وسم الوجهة</dt><dd><bdi>{quote.destination_tag}</bdi></dd></div>}
            </dl>
            <p className="funds-message" role="status">{quoteExpired ? "انتهت صلاحية العرض. حدّث العرض لمراجعة السعر والرسوم." : <>العرض صالح لمدة <bdi>{quoteSeconds}</bdi> ثانية.</>}</p>
            <button type="submit" className="funds-action" disabled={quoteExpired || !quoteMatchesInputs || !!activity || loading || !withdrawalReady}>
              {activity === "withdraw" ? "جارٍ إرسال الطلب…" : "تأكيد السحب الآلي"}
            </button>
          </form>}
        </section>}
        <Notice message={message} />
        {panel === "history" && <>
          {withdrawals.length > 0 && <section className="funds-card">
            <h2><ArrowUpFromLine /> طلبات السحب</h2>
            <ul className="funds-list">{withdrawals.map(row => <li className="funds-record" key={row.id}>
              <div><strong>{withdrawalStatusNames[row.status] ?? row.status}</strong>
                <small><time dateTime={row.created_at}>{timestamp(row.created_at)}</time></small>
                {row.automation && <small>تحويل آلي{row.payout_currency ? <> · <bdi>{row.payout_currency}</bdi></> : ""}</small>}
                {row.payout_amount && row.payout_currency && <small>مبلغ العملة <bdi>{row.payout_amount} {row.payout_currency}</bdi></small>}
                {!!row.fee_micros && <small>الرسوم <bdi>{money(row.fee_micros)}</bdi> · الصافي <bdi>{money(row.payout_micros ?? row.amount_micros - row.fee_micros)}</bdi></small>}
                {row.provider_error && <small>{payoutErrorMessage(row.provider_error)}</small>}
                {row.provider_withdrawal_id && <small>رقم عملية CoinPayments <bdi>{row.provider_withdrawal_id}</bdi></small>}
                {row.payout_reference && <small>مرجع التحويل <bdi>{row.payout_reference}</bdi></small>}
              </div><bdi>{money(row.amount_micros)}</bdi>
            </li>)}</ul>
          </section>}
          <section className="funds-card">
            <h2><History /> {live ? "سجل المحفظة" : "سجل الرصيد التجريبي"}</h2>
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
