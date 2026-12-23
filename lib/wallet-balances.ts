/** Cash is withdrawable. Promotional play credit can only be spent in-game. */
export type WalletBalances = { balance_micros: number; bonus_balance_micros?: number; playable_balance_micros?: number };
export type BalanceType = "cash" | "bonus";

function nonnegative(value: number | undefined) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : 0;
}

export function walletBalances(wallet: WalletBalances) {
  const cash = nonnegative(wallet.balance_micros);
  const bonus = nonnegative(wallet.bonus_balance_micros);
  return { cash, bonus, playable: cash + bonus };
}

/** Round scores/payouts are totals; the bonus component never becomes cash. */
export function splitRoundValue(totalMicros: number, bonusMicros = 0) {
  const total = nonnegative(totalMicros);
  const bonus = Math.min(total, nonnegative(bonusMicros));
  return { cash: total - bonus, bonus, total };
}

export const balanceLabels = { cash: "نقدي قابل للسحب", bonus: "رصيد لعب غير قابل للسحب", playable: "متاح للعب" } as const;

export type LedgerBalances = {
  amount_micros: number;
  bonus_amount_micros?: number;
  cash_amount_micros?: number;
  balance_type?: BalanceType | "mixed";
};

export function ledgerBalances(entry: LedgerBalances) {
  const bonusMicros = entry.bonus_amount_micros ?? (entry.balance_type === "bonus" ? entry.amount_micros : 0);
  const sign = entry.amount_micros < 0 ? -1 : 1;
  const parts = splitRoundValue(Math.abs(entry.amount_micros), Math.abs(bonusMicros));
  return { cash: parts.cash * sign, bonus: parts.bonus * sign };
}
