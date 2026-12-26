import type { ArenaSnake, Queue, Snapshot } from "./game-protocol";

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
