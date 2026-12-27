import type { BalanceMode } from "./release-api";
import type { SnakeDesign } from "./snake-design";

type Point = [number, number];

export type Power = "speed" | "magnet" | "camera";
export type PowerPrices = Record<Power, number>;
export type Pattern = "bands" | "dots" | "stars";
export type ArenaSnake = {
  id: string;
  name: string;
  body: Point[];
  x: number;
  y: number;
  size: number;
  angle: number;
  last_input_sequence?: number;
  speed?: number;
  color: string;
  accent: string;
  pattern: Pattern;
  alive: boolean;
  is_bot: boolean;
  round_score_micros: number;
  bonus_round_score_micros?: number;
  bounty_micros?: number;
  bonus_bounty_micros?: number;
  loot_value_micros?: number;
  cashout_value_micros?: number;
  cashout_remaining_seconds?: number | null;
  powers: Record<Power, boolean>;
};
export type Pickup = { id: string; kind: "star" | "snk_coin"; x: number; y: number; value_micros?: number; bonus_value_micros?: number };
export type Snapshot = {
  mode?: BalanceMode;
  type: "snapshot";
  server_time?: number;
  remaining: number;
  human_players?: number;
  bot_players?: number;
  snakes: ArenaSnake[];
  pickups: Pickup[];
  opening_grace_remaining_seconds?: number;
  collection_remaining_seconds?: number | null;
  cashout_available?: boolean;
};
export type Standings = {
  participant_id: string;
  rank: number;
  name: string;
  is_bot: boolean;
  kills: number;
  round_score_micros: number;
  bonus_round_score_micros?: number;
  earnings_micros: number;
  bonus_earnings_micros?: number;
  collected_stars: number;
  collected_snk_coins: number;
  segments: number;
  size: number;
  survived: boolean;
  is_winner?: boolean;
  death_reason?: string | null;
};
export type RoundResult = {
  mode?: BalanceMode;
  type: "round_complete";
  top_three: Standings[];
  player: Standings | null;
  end_reason: "last_survivor" | "time_limit" | "no_survivor" | "no_human_survivor";
  winner_id: string | null;
  winner_is_bot?: boolean;
  settlement?: {
    bounty_pool_micros: number;
    bonus_bounty_pool_micros: number;
    player_payouts_micros: number;
    bonus_player_payouts_micros: number;
    returned_to_fund_micros: number;
    bonus_returned_to_fund_micros: number;
  };
};
export type CashoutOutcome =
  | { type: "cashout.complete"; request_id: string; payout_micros: number; bonus_payout_micros?: number; balance_micros: number; bonus_balance_micros?: number }
  | { type: "cashout.failed"; request_id: string; reason: string };
export type Queue = {
  type: "queue.status";
  round_id?: string;
  participant_id: string;
  players: number;
  human_players: number;
  bot_players: number;
  expected_bot_players: number;
  bot_fill_enabled: boolean;
  capacity: number;
  minimum: number;
  starts_in: number | null;
};
export type ArenaEvent = Queue | Snapshot | RoundResult | CashoutOutcome
  | { type: "pong"; at: number }
  | { type: "match.start"; round_id?: string; participant_id: string; duration: number; arena_width: number; arena_height: number; players: number; human_players: number; bot_players: number; power_prices_micros?: PowerPrices; cash_star_rewards?: boolean; balance_micros?: number; bonus_balance_micros?: number; body_collision_grace_seconds?: number; snake_designs?: Record<string, SnakeDesign> }
  | { type: "elimination"; victim_id: string; victim_name: string; killer_id: string | null; killer_name: string | null; reason: string }
  | { type: "power.activated"; code: Power; request_id: string; consumed: boolean; price_micros: number; balance_micros: number | null; bonus_balance_micros?: number | null }
  | { type: "cashout.started"; request_id: string; duration_seconds: number; remaining_seconds: number }
  | { type: "error"; code: string; message: string; power?: Power; request_id?: string }
  | { type: "queue.cancelled" };
