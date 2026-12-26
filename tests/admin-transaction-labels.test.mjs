import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/admin-transaction-labels.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { describeAdminTransaction: describe } = await import(
  "data:text/javascript;base64," + Buffer.from(javascript).toString("base64")
);
const entry = { source: "ledger", kind: "round_entry", status: "completed", mode: "live", user_id: "player", amount_micros: -10_000, bonus_amount_micros: 0 };

test("deposit wording follows confirmation and does not treat reversal review as an uncredited request", () => {
  const request = { ...entry, source: "deposit", kind: "hosted_deposit", amount_micros: 10_000_000, method: "coinpayments" };
  const pending = describe({ ...request, status: "pending" });
  const completed = describe({ ...request, status: "completed" });
  const review = describe({ ...request, status: "needs_review" });
  assert(pending.title.includes("طلب"));
  assert(pending.description.includes("ينتظر تأكيد"));
  assert(completed.description.includes("أُضيف"));
  assert(review.title.includes("مراجعة"));
  assert(!review.description.includes("ينتظر تأكيد الدفع قبل إضافته"));
  assert.equal(pending.scope, "عملية دفع");
});

test("external withdrawals, manual deductions and in-round banking are distinct operations", () => {
  const withdrawal = describe({ ...entry, source: "withdrawal", kind: "withdrawal", status: "pending" });
  const manual = describe({ ...entry, kind: "admin_wallet_adjustment" });
  const banked = describe({ ...entry, kind: "round_cashout", amount_micros: 7_500 });
  assert.equal(new Set([withdrawal.title, manual.title, banked.title]).size, 3);
  assert(withdrawal.description.includes("محجوزاً"));
  assert(!manual.title.includes("سحب"));
  assert(banked.description.includes("النجوم"));
  assert.equal(manual.scope, "محفظة اللاعب");
  assert.equal(banked.scope, "محفظة اللاعب");
  const rejected = describe({ ...entry, source: "withdrawal", kind: "withdrawal", status: "rejected" });
  assert(rejected.description.includes("ليس خصماً جديداً"));
});

test("fund sponsorship and returned star values identify the fund without implying a wallet payout or pure profit", () => {
  const sponsored = describe({ ...entry, user_id: null, kind: "bot_bounty_funding", amount_micros: -5_000 });
  const returned = describe({ ...entry, user_id: null, kind: "round_fund", amount_micros: 5_000 });
  assert.equal(sponsored.scope, "صندوق اللعبة");
  assert.equal(returned.scope, "صندوق اللعبة");
  assert(sponsored.title.includes("تخصيص"));
  assert(returned.description.includes("سبق تخصيصها"));
  assert(!returned.title.includes("ربح"));
});

test("play credit and mixed adjustments keep their original funding classification and signed data", () => {
  const bonus = { ...entry, kind: "admin_wallet_adjustment", bonus_amount_micros: -10_000 };
  const mixed = { ...bonus, bonus_amount_micros: -6_000 };
  const before = structuredClone([bonus, mixed]);
  assert(describe(bonus).title.includes("رصيد اللعب"));
  assert(describe(bonus).description.includes("غير قابل للسحب"));
  assert(describe(mixed).description.includes("كل جزء على حدة"));
  assert.deepEqual([bonus, mixed], before);
  assert(!describe({ ...bonus, amount_micros: 10_000, bonus_amount_micros: 10_000 }).title.includes("إيداع"));
});

test("void refunds include returned power purchases and do not claim a new deposit", () => {
  const refund = describe({ ...entry, kind: "round_void_refund", amount_micros: 50_000 });
  assert(refund.description.includes("المزايا"));
  assert(refund.description.includes("نوع الرصيد الأصلي"));
  assert(!refund.title.includes("إيداع"));
});

test("historical cash rewards retain cash wording while newer bonus rewards are clearly play-only", () => {
  const cash = describe({ ...entry, kind: "roulette_reward", amount_micros: 100_000 });
  const bonus = describe({ ...entry, kind: "roulette_reward", amount_micros: 100_000, bonus_amount_micros: 100_000 });
  assert(!cash.description.includes("غير قابل للسحب"));
  assert(bonus.description.includes("غير قابل للسحب"));
});

test("unknown and prototype-named kinds use a neutral label without inventing their meaning", () => {
  for (const kind of ["future_kind", "toString", "constructor"]) {
    const result = describe({ ...entry, kind, user_id: null, amount_micros: 10_000 });
    assert.equal(result.title, "حركة داخلية لصندوق اللعبة");
    assert(result.description.includes("الرمز الداخلي"));
    assert(!result.title.includes("إيراد"));
  }
});
