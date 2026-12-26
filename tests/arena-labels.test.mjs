import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/arena-labels.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { opponentLabels, arenaPlayerCounts, queuedPlayerCounts, roundOutcome, roundFinancialSummary, playerPayoutExplanation } = await import(
  "data:text/javascript;base64," + Buffer.from(javascript).toString("base64")
);
const apiSource = await readFile(new URL("../lib/release-api.ts", import.meta.url), "utf8");
const apiJavascript = ts.transpileModule(apiSource, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { money } = await import("data:text/javascript;base64," + Buffer.from(apiJavascript).toString("base64"));

test("bots remain disclosed and their server cash-out countdown stays visible with names hidden", () => {
  const bot = { name: "Falcon", is_bot: true, alive: true, cashout_remaining_seconds: 4.1 };
  assert.deepEqual(opponentLabels(bot, false), { caption: "آلي", cashout: "جارٍ السحب · 5 ث" });
  assert.deepEqual(opponentLabels(bot, true), { caption: "آلي · Falcon", cashout: "جارٍ السحب · 5 ث" });
  assert.equal(opponentLabels({ ...bot, name: "آلي 7" }, true).caption, "آلي 7");
  assert.equal(opponentLabels({ ...bot, is_bot: false }, false).caption, "");
});

test("cash-out display uses only the latest authoritative field and clears after cancellation, death or exit", () => {
  const bot = { name: "Falcon", is_bot: true, alive: true, cashout_remaining_seconds: 0 };
  assert.equal(opponentLabels(bot, false).cashout, "جارٍ السحب · 0 ث");
  assert.equal(opponentLabels({ ...bot, cashout_remaining_seconds: null }, false).cashout, "");
  assert.equal(opponentLabels({ ...bot, cashout_remaining_seconds: undefined }, false).cashout, "");
  assert.equal(opponentLabels({ ...bot, cashout_remaining_seconds: Number.NaN }, false).cashout, "");
  assert.deepEqual(opponentLabels({ ...bot, alive: false }, false), { caption: "", cashout: "" });
});

test("queue disclosure never counts planned bots as joined humans or actual bots", () => {
  assert.deepEqual(queuedPlayerCounts({ players: 1, human_players: 1, bot_players: 0, expected_bot_players: 4, bot_fill_enabled: true }), {
    humans: 1, bots: 0, expectedBots: 4,
  });
  assert.deepEqual(queuedPlayerCounts({ players: 5, human_players: 5, bot_players: 0, expected_bot_players: 0, bot_fill_enabled: true }), {
    humans: 5, bots: 0, expectedBots: 0,
  });
  assert.deepEqual(queuedPlayerCounts({ players: 3, bot_fill_enabled: false, expected_bot_players: 2 }), {
    humans: 3, bots: 0, expectedBots: 0,
  });
  assert.deepEqual(queuedPlayerCounts(null), { humans: 0, bots: 0, expectedBots: 0 });
});

test("live counts distinguish humans from bots and exclude dead seats in legacy snapshot fallback", () => {
  const snakes = [
    { is_bot: false, alive: true }, { is_bot: true, alive: true },
    { is_bot: false, alive: false }, { is_bot: true, alive: false },
  ];
  assert.deepEqual(arenaPlayerCounts({ human_players: 2, bot_players: 4, snakes }), { humans: 2, bots: 4 });
  assert.deepEqual(arenaPlayerCounts({ snakes }), { humans: 1, bots: 1 });
  assert.deepEqual(arenaPlayerCounts({ human_players: 0, bot_players: 0, snakes: [] }), { humans: 0, bots: 0 });
});

const human = { participant_id: "human-1", name: "Player", rank: 2, is_bot: false, earnings_micros: 5_000 };
const bot = { participant_id: "bot-1", name: "آلي 01", rank: 1, is_bot: true, earnings_micros: 0 };

test("sole surviving bot is explicitly the winner while its prize stays in the fund", () => {
  const outcome = roundOutcome({ end_reason: "last_survivor", winner_id: bot.participant_id, winner_is_bot: true, top_three: [bot, human], player: human });
  assert.equal(outcome.winner.name, "آلي 01");
  assert.equal(outcome.winnerIsBot, true);
  assert.equal(outcome.winner.earnings_micros, 0);
  assert(outcome.detail.includes("صندوق اللعبة"));
  assert(outcome.detail.includes("لا يملك محفظة"));
});

test("human winner is selected by authoritative winner ID, not rank or another seat's stale winner flag", () => {
  const outcome = roundOutcome({ end_reason: "last_survivor", winner_id: human.participant_id, winner_is_bot: false, top_three: [{ ...bot, is_winner: true }, human], player: human });
  assert.equal(outcome.winner.participant_id, human.participant_id);
  assert.equal(outcome.winnerIsBot, false);
  assert(outcome.detail.includes("محفظته"));
});

test("several remaining bots close without declaring rank one an individual winner", () => {
  const outcome = roundOutcome({ end_reason: "no_human_survivor", winner_id: null, winner_is_bot: false, top_three: [{ ...bot, is_winner: true }, { ...bot, participant_id: "bot-2", rank: 2 }], player: human });
  assert.equal(outcome.winner, null);
  assert.equal(outcome.winnerIsBot, false);
  assert.equal(outcome.headline, "لا فائز فردي في الجولة");
  assert(outcome.detail.includes("أكثر من لاعب آلي"));
});

test("deadline and all-dead endings have distinct summaries and preserve completed cash-outs", () => {
  const base = { winner_id: null, top_three: [bot, human], player: human };
  const timeout = roundOutcome({ ...base, end_reason: "time_limit" });
  const noSurvivor = roundOutcome({ ...base, end_reason: "no_survivor" });
  assert.equal(timeout.winner, null);
  assert.equal(timeout.title, "انتهى وقت الجولة");
  assert.equal(timeout.headline, "انتهى الوقت دون فائز");
  assert.equal(noSurvivor.winner, null);
  assert.equal(noSurvivor.headline, "لم يبقَ أي ناجٍ");
  assert(timeout.detail.includes("السحوبات المكتملة محفوظة"));
  assert(noSurvivor.detail.includes("السحوبات المكتملة محفوظة"));
});

test("missing declared winner never falls back to the first ranked participant", () => {
  const outcome = roundOutcome({ end_reason: "last_survivor", winner_id: null, top_three: [{ ...bot, is_winner: true }], player: human });
  assert.equal(outcome.winner, null);
  assert.equal(outcome.headline, "لم يُعلن فائز في الجولة");
});

const settlement = {
  bounty_pool_micros: 15_000, bonus_bounty_pool_micros: 0,
  player_payouts_micros: 9_375, bonus_player_payouts_micros: 0,
  returned_to_fund_micros: 5_625, bonus_returned_to_fund_micros: 0,
};

test("settled star-pool receipts distinguish exact wallet payouts from returned fund money", () => {
  const receipt = Object.freeze({ ...settlement });
  const cards = roundFinancialSummary({ settlement: receipt });
  assert.deepEqual(cards.map(card => [card.key, card.title, money(card.totalMicros)]), [
    ["pool", "إجمالي جوائز الجولة", "$0.015"],
    ["paid", "أرباح حُوّلت للمحافظ", "$0.009375"],
    ["fund", "المتبقي لصندوق اللعبة", "$0.005625"],
  ]);
  assert.deepEqual(receipt, settlement);
  assert.equal(money(1), "$0.000001");
});

test("zero wallet payouts still show the full pool returned after a bot victory", () => {
  const cards = roundFinancialSummary({ settlement: { ...settlement, player_payouts_micros: 0, returned_to_fund_micros: 15_000 } });
  assert.equal(cards.find(card => card.key === "paid").totalMicros, 0);
  assert.equal(cards.find(card => card.key === "fund").totalMicros, 15_000);
  assert.equal(roundFinancialSummary({ top_three: [bot, human] }), null);
  assert.equal(roundFinancialSummary({ settlement: {} }), null);
  assert.equal(roundFinancialSummary({ settlement: { ...settlement, returned_to_fund_micros: 5_624 } }), null);
});

test("legacy promotional components remain separate without rounding or converting them into cash", () => {
  const cards = roundFinancialSummary({ settlement: {
    ...settlement, bonus_bounty_pool_micros: 1_000,
    bonus_player_payouts_micros: 625, bonus_returned_to_fund_micros: 375,
  } });
  assert.deepEqual(cards.map(card => [money(card.totalMicros - card.bonusMicros), money(card.bonusMicros)]), [
    ["$0.014", "$0.001"], ["$0.00875", "$0.000625"], ["$0.00525", "$0.000375"],
  ]);
  assert.equal(roundFinancialSummary({ settlement: { ...settlement, bonus_player_payouts_micros: 10_000 } }), null);
  assert.equal(roundFinancialSummary({ settlement: { ...settlement, bonus_bounty_pool_micros: 1_000 } }), null);
});

test("personal explanations distinguish lost stars, expiry and completed wallet credit", () => {
  const base = { winner_id: null, player: { ...human, earnings_micros: 0, survived: false }, end_reason: "no_survivor" };
  const eliminated = playerPayoutExplanation(base);
  assert(eliminated.includes("أُقصيت"));
  assert(eliminated.includes("الإقصاءات وحدها لا تضيف مالاً"));
  const timeout = playerPayoutExplanation({ ...base, end_reason: "time_limit", player: { ...base.player, survived: true } });
  assert(timeout.includes("انتهى الوقت"));
  assert(timeout.includes("صندوق اللعبة"));
  const paid = playerPayoutExplanation({ ...base, end_reason: "time_limit", player: { ...base.player, earnings_micros: 9_375, survived: true } });
  assert(paid.includes("أُضيف بالفعل إلى محفظتك"));
  assert(!paid.includes("عادت إلى صندوق اللعبة"));
  assert.equal(playerPayoutExplanation({ ...base, player: null }), "");
});
