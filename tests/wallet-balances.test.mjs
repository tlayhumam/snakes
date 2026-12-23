import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/wallet-balances.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { walletBalances, splitRoundValue, ledgerBalances } = await import(
  "data:text/javascript;base64," + Buffer.from(javascript).toString("base64")
);

test("play-only funds increase spending power without increasing cash available for withdrawal", () => {
  assert.deepEqual(walletBalances({ balance_micros: 0, bonus_balance_micros: 2_000_000 }), {
    cash: 0, bonus: 2_000_000, playable: 2_000_000,
  });
  assert.deepEqual(walletBalances({ balance_micros: 10_000_000, bonus_balance_micros: 3_000_000 }), {
    cash: 10_000_000, bonus: 3_000_000, playable: 13_000_000,
  });
});

test("historical mixed round earnings retain their original cash and promotional components", () => {
  assert.deepEqual(splitRoundValue(1_500_000, 1_000_000), { cash: 500_000, bonus: 1_000_000, total: 1_500_000 });
  assert.deepEqual(splitRoundValue(625, 375), { cash: 250, bonus: 375, total: 625 });
  assert.deepEqual(splitRoundValue(2_000_000, 2_000_000), { cash: 0, bonus: 2_000_000, total: 2_000_000 });
});

test("mixed entry and purchase debits do not get labelled as entirely cash", () => {
  assert.deepEqual(ledgerBalances({ amount_micros: -1_000_000, bonus_amount_micros: -600_000, balance_type: "mixed" }), {
    cash: -400_000, bonus: -600_000,
  });
  assert.deepEqual(ledgerBalances({ amount_micros: 2_000_000, balance_type: "bonus" }), { cash: 0, bonus: 2_000_000 });
  assert.deepEqual(ledgerBalances({ amount_micros: 10_000_000, balance_type: "cash" }), { cash: 10_000_000, bonus: 0 });
});

test("legacy cash records stay compatible and invalid promotional components cannot inflate displayed cash", () => {
  assert.deepEqual(walletBalances({ balance_micros: 5_000_000 }), { cash: 5_000_000, bonus: 0, playable: 5_000_000 });
  assert.deepEqual(splitRoundValue(1_000, 2_000), { cash: 0, bonus: 1_000, total: 1_000 });
  assert.equal(walletBalances({ balance_micros: Number.NaN, bonus_balance_micros: 50_000 }).cash, 0);
});

// The entry source does not change the classification of an earned cash-star reward.
test("new cash-star winnings are cash while the wallet's unspent play credit stays separate", () => {
  assert.deepEqual(splitRoundValue(26_875, 0), { cash: 26_875, bonus: 0, total: 26_875 });
  assert.deepEqual(walletBalances({ balance_micros: 26_875, bonus_balance_micros: 2_000_000 }), {
    cash: 26_875, bonus: 2_000_000, playable: 2_026_875,
  });
});
