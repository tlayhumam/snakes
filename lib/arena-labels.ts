import type { ArenaSnake, Queue, RoundResult, Snapshot } from "./game-protocol";

type Opponent = Pick<ArenaSnake, "name" | "is_bot" | "alive" | "cashout_remaining_seconds">;

export function opponentLabels(snake: Opponent, showNames: boolean) {
  if (!snake.alive) return { caption: "", cashout: "" };
  const caption = snake.is_bot
    ? showNames && snake.name.startsWith("آلي") ? snake.name : "آلي" + (showNames && snake.name ? " · " + snake.name : "")
    : showNames ? snake.name : "";
  const remaining = snake.cashout_remaining_seconds;
  const cashout = remaining != null && Number.isFinite(remaining)
    ? `جارٍ السحب · ${Math.max(0, Math.ceil(remaining))} ث` : "";
  return { caption, cashout };
}

function count(value: number | undefined, fallback: number) {
  return value != null && Number.isFinite(value) ? Math.max(0, Math.floor(value)) : fallback;
}

export function arenaPlayerCounts(snapshot: Pick<Snapshot, "human_players" | "bot_players" | "snakes">) {
  const alive = snapshot.snakes.filter(snake => snake.alive);
  return {
    humans: count(snapshot.human_players, alive.filter(snake => !snake.is_bot).length),
    bots: count(snapshot.bot_players, alive.filter(snake => snake.is_bot).length),
  };
}

export function queuedPlayerCounts(queue: Queue | null) {
  return {
    humans: count(queue?.human_players, count(queue?.players, 0)),
    bots: count(queue?.bot_players, 0),
    expectedBots: queue?.bot_fill_enabled ? count(queue.expected_bot_players, 0) : 0,
  };
}

export function roundOutcome(result: RoundResult) {
  const winner = result.end_reason === "last_survivor" && result.winner_id
    ? result.top_three.find(player => player.participant_id === result.winner_id)
      ?? (result.player?.participant_id === result.winner_id ? result.player : null)
    : null;
  const winnerIsBot = Boolean(winner && (winner.is_bot || result.winner_is_bot));
  const title = result.end_reason === "time_limit" ? "انتهى وقت الجولة" : "انتهت الجولة";
  if (winner) return {
    title, winner, winnerIsBot, headline: "الفائز بالجولة",
    detail: winnerIsBot
      ? "اللاعب الآلي هو الناجي الأخير. قيمته تبقى في صندوق اللعبة؛ لا يملك محفظة ولا يتلقى دفعة نقدية."
      : "الناجي الأخير هو الفائز. أُضيفت مكاسب النجوم المحصّلة إلى محفظته.",
  };
  const summaries = {
    time_limit: {
      headline: "انتهى الوقت دون فائز",
      detail: "القيم غير المسحوبة تعود إلى صندوق اللعبة؛ السحوبات المكتملة محفوظة.",
    },
    no_human_survivor: {
      headline: "لا فائز فردي في الجولة",
      detail: "خرج جميع اللاعبين الحقيقيين وبقي أكثر من لاعب آلي. القيمة المتبقية لصندوق اللعبة.",
    },
    no_survivor: {
      headline: "لم يبقَ أي ناجٍ",
      detail: "لم يبقَ أي ثعبان في الحلبة. القيم غير المسحوبة لصندوق اللعبة؛ السحوبات المكتملة محفوظة.",
    },
    last_survivor: {
      headline: "لم يُعلن فائز في الجولة",
      detail: "المراكز المعروضة توضّح ترتيب أداء اللاعبين في الجولة.",
    },
  };
  return { title, winner: null, winnerIsBot: false, ...summaries[result.end_reason] };
}

/** Use the settled round totals, never infer money from rank or kills. */
export function roundFinancialSummary(result: Pick<RoundResult, "settlement">) {
  const settlement = result.settlement;
  if (!settlement) return null;
  const cards = [
    { key: "pool", title: "إجمالي جوائز الجولة", totalMicros: settlement.bounty_pool_micros, bonusMicros: settlement.bonus_bounty_pool_micros },
    { key: "paid", title: "أرباح حُوّلت للمحافظ", totalMicros: settlement.player_payouts_micros, bonusMicros: settlement.bonus_player_payouts_micros },
    { key: "fund", title: "المتبقي لصندوق اللعبة", totalMicros: settlement.returned_to_fund_micros, bonusMicros: settlement.bonus_returned_to_fund_micros },
  ] as const;
  // Older backends omit this receipt. An incomplete receipt is not a zero-valued round.
  return cards.every(card => Number.isSafeInteger(card.totalMicros) && card.totalMicros >= 0
    && Number.isSafeInteger(card.bonusMicros) && card.bonusMicros >= 0 && card.bonusMicros <= card.totalMicros)
    && settlement.bounty_pool_micros === settlement.player_payouts_micros + settlement.returned_to_fund_micros
    && settlement.bonus_bounty_pool_micros === settlement.bonus_player_payouts_micros + settlement.bonus_returned_to_fund_micros
    ? cards : null;
}

export function playerPayoutExplanation(result: RoundResult) {
  const player = result.player;
  if (!player) return "";
  if (player.earnings_micros > 0) return "المبلغ الموضح أُضيف بالفعل إلى محفظتك؛ لا يشمل رسماً للدخول أو نجوماً لم تجمعها.";
  if (!player.survived) return "أُقصيت قبل إتمام السحب. النجوم التي جمعتها تعود للحلبة، والإقصاءات وحدها لا تضيف مالاً إلى المحفظة.";
  if (result.end_reason === "time_limit") return "انتهى الوقت قبل إتمام السحب؛ قيمة النجوم غير المسحوبة عادت إلى صندوق اللعبة.";
  if (result.winner_id === player.participant_id) return "أنت الناجي الأخير، لكنك لم تجمع نجوماً لإضافتها إلى المحفظة. الإقصاء وحده لا يمنح قيمة النجوم.";
  return "لم تُسجّل أرباح محوّلة إلى محفظتك في هذه الجولة. يلزم جمع النجوم ثم النجاة كآخر لاعب أو إتمام السحب.";
}
