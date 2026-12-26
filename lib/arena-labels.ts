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
