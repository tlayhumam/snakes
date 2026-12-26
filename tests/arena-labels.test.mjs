import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/arena-labels.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { opponentLabels, arenaPlayerCounts, queuedPlayerCounts } = await import(
  "data:text/javascript;base64," + Buffer.from(javascript).toString("base64")
);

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
