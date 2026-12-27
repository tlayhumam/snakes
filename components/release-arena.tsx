"use client";

import { Camera, ChartNoAxesColumn, ChevronsLeft, Coins, House, Maximize, Minimize, Shield, Skull, Trophy, UserRound } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";

import {
  arenaFloorColor, createArenaCoin, createSnakeArt,
  drawArenaBoostTrail, drawArenaMinimap, drawArenaPickup, drawArenaSnake, paintArenaFloor,
} from "@/lib/arena-art";
import { ArenaBadgePlacement } from "@/lib/arena-badge";
import { readArenaPreferences } from "@/lib/arena-preferences";
import { LocalSnakePrediction } from "@/lib/arena-prediction";
import { arenaPlayerCounts, opponentLabels, playerPayoutExplanation, queuedPlayerCounts, roundFinancialSummary, roundOutcome } from "@/lib/arena-labels";
import { vibrateOnCrash } from "@/lib/crash-vibration";
import { arenaSound, readAudioPreferences, setArenaMusic, unlockArenaAudio } from "@/lib/release-audio";
import { dollars, money, releaseSocket, type BalanceMode } from "@/lib/release-api";
import type { SnakeDesign } from "@/lib/snake-design";
import type { ArenaEvent, ArenaSnake, CashoutOutcome, Pickup, Power, PowerPrices, Queue, RoundResult, Snapshot } from "@/lib/game-protocol";
import { splitRoundValue } from "@/lib/wallet-balances";
import { ReleaseVoice } from "./release-voice";
import type { VoiceBinding } from "@/lib/voice-session";

type Point = [number, number];
type Phase = "connecting" | "queue" | "running" | "complete" | "cashout-result" | "error";
type SteeringGesture = { id: number; center: Point; radius: number; turned: boolean };
type RenderState = {
  frames: Array<{ snapshot: Snapshot; at: number; receivedAt: number }>;
  streamOffset: number;
  playerId: string;
  playerDead: boolean;
  designs: Record<string, SnakeDesign>;
  width: number;
  height: number;
  effects: Array<Pickup & { startsAt: number }>;
};

const arenaKeys: Record<string, Point> = {
  ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0],
};
const powers = [
  { code: "speed", label: "دَفعة السرعة", text: "اندفاع" },
  { code: "magnet", label: "المغناطيس", text: "مغناطيس" },
  { code: "camera", label: "الرؤية الواسعة", text: "رؤية واسعة" },
] as const;
const inactivePowers: Record<Power, boolean> = { magnet: false, speed: false, camera: false };
const notificationTime = 3_000;
const playbackDelay = 135;

function frameState(): RenderState {
  return { frames: [], streamOffset: 0, playerId: "", playerDead: false, designs: {}, width: 0, height: 0, effects: [] };
}

function receiveSnapshot(scene: RenderState, snapshot: Snapshot, receivedAt: number) {
  const previous = scene.frames.at(-1);
  const serverInterval = (snapshot.server_time ?? 0) - (previous?.snapshot.server_time ?? 0);
  // Keep the server cadence even when two WebSocket messages arrive close together.
  const interval = serverInterval > 0 && serverInterval <= 2
    ? serverInterval * 1000 : Math.max(1, receivedAt - (previous?.receivedAt ?? receivedAt));
  const at = previous ? previous.at + interval : receivedAt;
  const drift = receivedAt - at - scene.streamOffset;
  // Follow faster arrivals quickly and filter out short-lived delays.
  scene.streamOffset += drift * (drift < 0 ? .35 : .035);
  scene.frames.push({ snapshot, at, receivedAt });
  if (scene.frames.length > 7) scene.frames.shift();
  return at;
}

function interpolate(old: number, current: number, amount: number) {
  return old + (current - old) * amount;
}

type VisibleSnake = {
  current: ArenaSnake;
  previous?: ArenaSnake;
  points: Point[];
  bounds: { left: number; top: number; right: number; bottom: number };
};

function prepareSnakes(snapshot: Snapshot, before: Snapshot | null, playerId: string): VisibleSnake[] {
  const previous = new Map(before?.snakes.map(snake => [snake.id, snake]));
  const snakes = snapshot.snakes.filter(snake => snake.alive && snake.body.length > 1);
  // Keep the local snake above overlapping artwork and labels.
  snakes.sort((left, right) => Number(left.id === playerId) - Number(right.id === playerId));
  return snakes.map(current => {
    const old = previous.get(current.id);
    const bounds = { left: current.x, top: current.y, right: current.x, bottom: current.y };
    for (const body of [current.body, old?.body]) {
      if (!body) continue;
      for (const [x, y] of body) {
        bounds.left = Math.min(bounds.left, x);
        bounds.top = Math.min(bounds.top, y);
        bounds.right = Math.max(bounds.right, x);
        bounds.bottom = Math.max(bounds.bottom, y);
      }
    }
    return { current, previous: old, points: current.body.map(([x, y]) => [x, y]), bounds };
  });
}

function paintOpponentBadge(context: CanvasRenderingContext2D, micros: number, bonusMicros: number, x: number, y: number, labels: ReturnType<typeof opponentLabels>) {
  const value = splitRoundValue(micros, bonusMicros);
  const cashText = money(value.cash) + " نقدي";
  const bonusText = value.bonus > 0 ? money(value.bonus) + " رصيد لعب" : "";
  context.save();
  context.font = "bold 11px Tahoma, sans-serif";
  const width = Math.max(60, context.measureText(cashText).width + 14, context.measureText(bonusText).width + 14);
  const height = bonusText ? 34 : 20;
  context.beginPath();
  context.roundRect(x - width / 2, y - height, width, height, 6);
  context.fillStyle = "#06130dec";
  context.fill();
  context.strokeStyle = "#76eaa7";
  context.lineWidth = 1;
  context.stroke();
  context.fillStyle = "#91ffad";
  context.textAlign = "center";
  context.direction = "rtl";
  context.fillText(cashText, x, y - height + 13);
  if (bonusText) {
    context.fillStyle = "#f4d28c";
    context.fillText(bonusText, x, y - 6);
  }
  if (labels.cashout) {
    context.font = "bold 11px Tahoma, sans-serif";
    const statusWidth = Math.max(width, context.measureText(labels.cashout).width + 16);
    context.beginPath();
    context.roundRect(x - statusWidth / 2, y - height - 24, statusWidth, 20, 6);
    context.fillStyle = "#2c2108f5";
    context.fill();
    context.strokeStyle = "#ffdc70";
    context.stroke();
    context.fillStyle = "#fff0ad";
    context.fillText(labels.cashout, x, y - height - 10);
  }
  if (labels.caption) {
    context.font = "9px Tahoma, sans-serif";
    context.fillStyle = "#c2cfdf";
    context.fillText(labels.caption, x, y + 10, 140);
  }
  context.restore();
}

function queueTime(seconds: number) {
  const remaining = Math.max(0, seconds);
  return [Math.floor(remaining / 3600), Math.floor(remaining / 60) % 60, remaining % 60]
    .map(unit => String(unit).padStart(2, "0")).join(":");
}

function roundTime(seconds: number) {
  return [Math.floor(seconds / 60), seconds % 60].map(unit => String(unit).padStart(2, "0")).join(":");
}

function pickupSprite(color: string, playCredit = false) {
  const image = document.createElement("canvas");
  image.width = image.height = 56;
  const context = image.getContext("2d");
  if (!context) return image;
  const glow = context.createRadialGradient(28, 28, 3, 28, 28, 28);
  glow.addColorStop(0, color);
  glow.addColorStop(.30, color + "c0");
  glow.addColorStop(.58, color + "42");
  glow.addColorStop(1, color + "00");
  context.fillStyle = glow;
  context.fillRect(0, 0, 56, 56);
  const gleam = context.createLinearGradient(22, 18, 33, 38);
  gleam.addColorStop(0, playCredit ? "#e6fbff" : "#fff7ce");
  gleam.addColorStop(.53, playCredit ? "#65d8ff" : "#ffdf67");
  gleam.addColorStop(1, playCredit ? "#247fcb" : "#df8a15");
  context.fillStyle = gleam;
  context.strokeStyle = playCredit ? "#d7f7ff" : "#fff4bb";
  context.lineWidth = 1.5;
  context.beginPath();
  for (let point = 0; point < 10; point++) {
    const angle = point * Math.PI / 5 - Math.PI / 2;
    const radius = point % 2 ? 4.5 : 10;
    context.lineTo(28 + Math.cos(angle) * radius, 28 + Math.sin(angle) * radius);
  }
  context.closePath();
  context.fill();
  context.stroke();
  return image;
}

export function ReleaseArena({ tier, mode = "demo", onHome }: { tier: number; mode?: BalanceMode; onHome: () => void }) {
  const live = mode === "live";
  const [preferences] = useState(readArenaPreferences);
  const [prediction] = useState(() => new LocalSnakePrediction());
  const [phase, setPhase] = useState<Phase>("connecting");
  const [attempt, setAttempt] = useState(0);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [result, setResult] = useState<RoundResult | null>(null);
  const [cashoutOutcome, setCashoutOutcome] = useState<CashoutOutcome | null>(null);
  const [cashoutValue, setCashoutValue] = useState<number | null>(null);
  const [cashoutBonus, setCashoutBonus] = useState(0);
  const [cashStarRewards, setCashStarRewards] = useState(false);
  const [cashoutAvailable, setCashoutAvailable] = useState(false);
  const [cashoutPending, setCashoutPending] = useState(false);
  const [cashoutRemaining, setCashoutRemaining] = useState<number | null>(null);
  const [openingGrace, setOpeningGrace] = useState(0);
  const [roundRemaining, setRoundRemaining] = useState<number | null>(null);
  const [collectionRemaining, setCollectionRemaining] = useState<number | null>(null);
  const [playerCounts, setPlayerCounts] = useState<{ humans: number; bots: number } | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [notice, setNotice] = useState<{ text: string; elimination: boolean; at: number; subject?: string } | null>(null);
  const [feedback, setFeedback] = useState("");
  const [dead, setDead] = useState(false);
  const [voiceBinding, setVoiceBinding] = useState<VoiceBinding | null>(null);
  const [prices, setPrices] = useState<PowerPrices | null>(null);
  const [balance, setBalance] = useState<number | null>(null);
  const [bonusBalance, setBonusBalance] = useState(0);
  const [active, setActive] = useState(inactivePowers);
  const [pending, setPending] = useState<Power[]>([]);
  const hostRef = useRef<HTMLElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const minimapRef = useRef<HTMLCanvasElement>(null);
  const timeHudRef = useRef<HTMLDivElement>(null);
  const knobRef = useRef<HTMLDivElement>(null);
  const cashoutBadgeRef = useRef<HTMLDivElement>(null);
  const cashoutRequestRef = useRef<string | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const homeRef = useRef(onHome);
  const sceneRef = useRef<RenderState>(frameState());
  const pendingRef = useRef(new Map<Power, string>());
  const angleRef = useRef<number | null>(null);
  const sendSteeringRef = useRef<(() => void) | null>(null);
  const roundTripRef = useRef(0);
  const steeringPointer = useRef<SteeringGesture | null>(null);
  const keyboardBoost = useRef<string | null>(null);
  const heldArrows = useRef(new Set<string>());
  const nativeFullscreen = useRef(false);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => { homeRef.current = onHome; }, [onHome]);

  const transmit = useCallback((message: Record<string, unknown>) => {
    const socket = socketRef.current;
    if (socket?.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify(message));
    return true;
  }, []);

  const announce = useCallback((message: string, elimination = false, subject?: string) => {
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    setNotice({ text: message, elimination, at: performance.now(), subject });
    noticeTimer.current = setTimeout(() => setNotice(null), notificationTime);
  }, []);

  useEffect(() => {
    let disposed = false;
    let finished = false;
    let failure = false;
    let playing = false;
    let lastAngle: number | null = null;
    let lastInputAt = -Infinity;
    let lastPingAt: number | null = null;
    let sequence = 0;
    prediction.reset();
    roundTripRef.current = 0;
    sceneRef.current = frameState();
    pendingRef.current.clear();
    cashoutRequestRef.current = null;
    keyboardBoost.current = null;
    angleRef.current = null;
    steeringPointer.current = null;
    heldArrows.current.clear();
    setArenaMusic("loading");
    const socket = releaseSocket(tier);
    socketRef.current = socket;
    // Keep steering independent of canvas rendering and number turns for this connection.
    const sendSteering = () => {
      const angle = angleRef.current;
      const now = performance.now();
      if (!playing || finished || failure || angle === null || angle === lastAngle ||
        now - lastInputAt < 25 || socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 0) return;
      socket.send(JSON.stringify({ type: "input", angle, sequence: ++sequence }));
      prediction.recordInput({ sequence, angle, at: now });
      lastAngle = angle;
      lastInputAt = now;
    };
    sendSteeringRef.current = sendSteering;
    const steeringTimer = setInterval(sendSteering, 35);
    const ping = () => {
      if (finished || failure || socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 0) return;
      lastPingAt = performance.now();
      socket.send(JSON.stringify({ type: "ping", at: lastPingAt }));
    };
    socket.onopen = ping;
    const pingTimer = setInterval(ping, 2_000);
    const reportFailure = (message: string) => {
      if (disposed || finished || failure) return;
      failure = true;
      setFeedback(message);
      setCollectionRemaining(null);
      setPhase("error");
      setVoiceBinding(null);
      setArenaMusic(null);
    };
    let lastRemoteElimination = -Infinity;
    const openTimeout = setTimeout(() => {
      reportFailure("تعذّر الاتصال بساحة اللعب.");
      socket.close();
    }, 8_000);
    socket.onmessage = ({ data }) => {
      if (disposed) return;
      let payload: ArenaEvent;
      try { payload = JSON.parse(data); } catch { return; }
      clearTimeout(openTimeout);
      const scene = sceneRef.current;
      switch (payload.type) {
        case "pong": {
          if (payload.at !== lastPingAt) break;
          const sample = performance.now() - payload.at;
          if (sample >= 0 && sample <= 10_000) {
            roundTripRef.current = roundTripRef.current ? roundTripRef.current * .7 + sample * .3 : sample;
          }
          break;
        }
        case "queue.status":
          scene.playerId = payload.participant_id;
          setQueue(payload);
          if (payload.round_id) setVoiceBinding(current => current?.round_id === payload.round_id && current?.participant_id === payload.participant_id ? current : { round_id: payload.round_id!, participant_id: payload.participant_id });
          setCollectionRemaining(null);
          setPhase("queue");
          break;
        case "queue.cancelled":
          setVoiceBinding(null);
          finished = true;
          homeRef.current();
          break;
        case "match.start":
          playing = true;
          prediction.reset();
          prediction.setArena(payload.arena_width, payload.arena_height);
          scene.playerId = payload.participant_id;
          if (payload.round_id) setVoiceBinding(current => current?.round_id === payload.round_id && current?.participant_id === payload.participant_id ? current : { round_id: payload.round_id!, participant_id: payload.participant_id });
          scene.width = payload.arena_width;
          scene.height = payload.arena_height;
          scene.designs = payload.snake_designs ?? {};
          setPrices(payload.power_prices_micros ?? null);
          setCashStarRewards(payload.cash_star_rewards === true);
          setBalance(payload.balance_micros ?? null);
          setBonusBalance(payload.bonus_balance_micros ?? 0);
          setOpeningGrace(payload.body_collision_grace_seconds ?? 0);
          setRoundRemaining(payload.duration);
          setPlayerCounts({ humans: payload.human_players, bots: payload.bot_players ?? 0 });
          setCollectionRemaining(null);
          setPhase("running");
          setArenaMusic(null);
          arenaSound("start");
          break;
        case "snapshot": {
          const now = performance.now();
          const player = payload.snakes.find(snake => snake.id === scene.playerId);
          const previous = scene.frames.at(-1)?.snapshot;
          const startsAt = receiveSnapshot(scene, payload, now);
          if (player) prediction.receive(player, now, roundTripRef.current);
          if (previous?.pickups.length && player?.alive) {
            const remainingPickups = new Set(payload.pickups.map(pickup => pickup.id));
            for (const pickup of previous.pickups) {
              if (!remainingPickups.has(pickup.id) && Math.hypot(pickup.x - player.x, pickup.y - player.y) < 38) {
                scene.effects.push({ ...pickup, startsAt });
              }
            }
          }
          setOpeningGrace(payload.opening_grace_remaining_seconds ?? 0);
          setRoundRemaining(payload.remaining);
          const counts = arenaPlayerCounts(payload);
          setPlayerCounts(current => current?.humans === counts.humans && current.bots === counts.bots ? current : counts);
          setCollectionRemaining(payload.collection_remaining_seconds ?? null);
          setCashoutAvailable(payload.cashout_available === true);
          if (player) {
            if (!player.alive) {
              scene.playerDead = true;
              if (cashoutBadgeRef.current) cashoutBadgeRef.current.style.visibility = "hidden";
              setDead(true);
            }
            setCashoutValue(player.alive ? player.cashout_value_micros ?? null : null);
            setCashoutBonus(player.alive ? player.bonus_round_score_micros ?? 0 : 0);
            if (player.cashout_remaining_seconds != null) {
              setCashoutRemaining(Math.ceil(player.cashout_remaining_seconds));
            }
            setActive(current => (
              current.magnet === player.powers.magnet && current.camera === player.powers.camera &&
              current.speed === player.powers.speed ? current : player.powers
            ));
          }
          break;
        }
        case "elimination":
          if (payload.victim_id === scene.playerId) {
            scene.playerDead = true;
            prediction.reset();
            if (cashoutBadgeRef.current) cashoutBadgeRef.current.style.visibility = "hidden";
            setDead(true);
            if (!cashoutRequestRef.current) {
              announce(payload.reason === "wall" ? "اصطدمت بحافة الساحة" : "أُقصيت من الجولة. يمكنك مواصلة المشاهدة.", true);
            }
            arenaSound("crash");
            vibrateOnCrash();
          } else if (payload.killer_id === scene.playerId) {
            announce("تم القضاء على", true, payload.victim_name);
            arenaSound("kill");
          } else if (payload.killer_name && performance.now() - lastRemoteElimination >= 1_000 && readAudioPreferences().notifications) {
            lastRemoteElimination = performance.now();
            announce(payload.killer_name + " أقصى", true, payload.victim_name);
          }
          break;
        case "power.activated": {
          if (pendingRef.current.get(payload.code) !== payload.request_id) break;
          pendingRef.current.delete(payload.code);
          setPending([...pendingRef.current.keys()]);
          if (payload.balance_micros !== null) setBalance(payload.balance_micros);
          if (typeof payload.bonus_balance_micros === "number") setBonusBalance(payload.bonus_balance_micros);
          if (payload.consumed) announce("خُصم " + money(payload.price_micros) + " من رصيدك");
          break;
        }
        case "cashout.started":
          if (payload.request_id !== cashoutRequestRef.current) break;
          prediction.reset();
          setCashoutPending(false);
          setCashoutRemaining(Math.ceil(payload.remaining_seconds));
          break;
        case "cashout.complete":
        case "cashout.failed":
          if (payload.request_id !== cashoutRequestRef.current) break;
          finished = true;
          cashoutRequestRef.current = null;
          setCashoutOutcome(payload);
          setCollectionRemaining(null);
          setPhase("cashout-result");
          if (payload.type === "cashout.complete") arenaSound("win");
          socket.close();
          break;
        case "round_complete":
          if (finished) break;
          finished = true;
          setResult(payload);
          setCollectionRemaining(null);
          setPhase("complete");
          if (payload.winner_id === payload.player?.participant_id) arenaSound("win");
          break;
        case "error":
          if (payload.code === "power_unavailable") {
            if (payload.power && pendingRef.current.get(payload.power) === payload.request_id) {
              pendingRef.current.delete(payload.power);
              setPending([...pendingRef.current.keys()]);
            }
            announce(payload.message);
          } else if (payload.code === "cashout_unavailable") {
            if (payload.request_id === cashoutRequestRef.current) {
              cashoutRequestRef.current = null;
              setCashoutPending(false);
              setCashoutRemaining(null);
            }
            announce(payload.message);
          } else if (payload.code === "queue_closed") {
            setCancelling(false);
            announce(payload.message);
          } else {
            reportFailure(payload.message);
          }
          break;
      }
    };
    socket.onerror = () => reportFailure("تعذّر الاتصال بساحة اللعب.");
    socket.onclose = () => reportFailure("انقطع اتصال الساحة. يمكنك إعادة المحاولة.");
    return () => {
      disposed = true;
      clearTimeout(openTimeout);
      clearInterval(steeringTimer);
      clearInterval(pingTimer);
      if (sendSteeringRef.current === sendSteering) sendSteeringRef.current = null;
      prediction.reset();
      if (noticeTimer.current) clearTimeout(noticeTimer.current);
      socket.close();
      socketRef.current = null;
      setArenaMusic(null);
    };
  }, [announce, attempt, prediction, tier]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d", { alpha: false });
    if (!canvas || !context || phase !== "running") return;
    const map = minimapRef.current;
    const mapContext = map?.getContext("2d");
    const coin = createArenaCoin();
    const star = pickupSprite("#ffc844");
    const creditStar = pickupSprite("#65cfff", true);
    const art = new Map<string, ReturnType<typeof createSnakeArt>>();
    const face = new Image();
    const ground = document.createElement("canvas");
    const groundPadding = 144;
    const groundScale = .72;
    const groundContext = ground.getContext("2d", { alpha: false });
    let groundReady = false;
    let faceReady = false;
    face.onload = () => { faceReady = true; art.clear(); };
    face.src = "/snickz-arena-head.webp";

    const bakeGround = (arenaWidth: number, arenaHeight: number) => {
      if (!groundContext) return;
      const paddedWidth = arenaWidth + 2 * groundPadding;
      const paddedHeight = arenaHeight + 2 * groundPadding;
      ground.width = Math.ceil(paddedWidth * groundScale);
      ground.height = Math.ceil(paddedHeight * groundScale);
      groundContext.setTransform(groundScale, 0, 0, groundScale, groundPadding * groundScale, groundPadding * groundScale);
      paintArenaFloor(groundContext, arenaWidth, arenaHeight, groundPadding);
      groundContext.fillStyle = "#50101bc0";
      groundContext.fillRect(-groundPadding, -groundPadding, paddedWidth, groundPadding);
      groundContext.fillRect(-groundPadding, arenaHeight, paddedWidth, groundPadding);
      groundContext.fillRect(-groundPadding, 0, groundPadding, arenaHeight);
      groundContext.fillRect(arenaWidth, 0, groundPadding, arenaHeight);
      groundContext.strokeStyle = "#ff556548";
      groundContext.lineWidth = 13;
      groundContext.strokeRect(1, 1, arenaWidth - 2, arenaHeight - 2);
      groundContext.strokeStyle = "#ff8576";
      groundContext.lineWidth = 2.5;
      groundContext.strokeRect(1, 1, arenaWidth - 2, arenaHeight - 2);
      groundReady = true;
    };

    let animation = 0;
    let lastFrameAt = 0;
    let nextMapAt = 0;
    let playAt = 0;
    let camera: Point | null = null;
    let zoom = 0;
    let width = 0, height = 0, dpr = 1;
    let snapshot: Snapshot | null = null;
    let previousSnapshot: Snapshot | null = null;
    let snakes: VisibleSnake[] = [];
    let player: ArenaSnake | undefined;
    let anchor: VisibleSnake | undefined;
    let controlsRight = 0;
    let safeTop = 0, safeRight = 0, safeBottom = 0;
    let hudLeft = 0, hudBottom = 0;
    let timerLeft = 0, timerRight = 0, timerBottom = 0;
    let badgeWidth = 0, badgeHeight = 0;
    const controls = canvas.parentElement?.querySelector<HTMLElement>(".rel-arena-top");
    const dock = canvas.parentElement?.querySelector<HTMLElement>(".rel-arena-dock");
    const rightHud = canvas.parentElement?.querySelector<HTMLElement>(".rel-arena-right-hud");
    const timeHud = timeHudRef.current;
    const cashoutBadge = cashoutBadgeRef.current;
    const badgePlacement = new ArenaBadgePlacement();

    const resize = () => {
      const nextWidth = canvas.clientWidth, nextHeight = canvas.clientHeight;
      if (!nextWidth || !nextHeight) return;
      controlsRight = Math.max(controls ? controls.offsetLeft + controls.offsetWidth : 0, dock ? dock.offsetLeft + dock.offsetWidth : 0);
      safeTop = controls?.offsetTop ?? 6;
      hudLeft = rightHud?.offsetLeft ?? nextWidth;
      hudBottom = rightHud ? rightHud.offsetTop + rightHud.offsetHeight + 6 : safeTop;
      safeRight = rightHud ? nextWidth - hudLeft - rightHud.offsetWidth : 6;
      const timerWidth = timeHud?.offsetWidth ?? 0;
      timerLeft = (timeHud?.offsetLeft ?? 0) - timerWidth / 2;
      timerRight = timerLeft + timerWidth;
      timerBottom = timeHud ? timeHud.offsetTop + timeHud.offsetHeight + 6 : safeTop;
      safeBottom = dock ? nextHeight - dock.offsetTop - dock.offsetHeight : 6;
      badgeWidth = cashoutBadge?.offsetWidth ?? 0;
      badgeHeight = cashoutBadge?.offsetHeight ?? 0;
      if (map) {
        const mapSize = Math.round(map.clientWidth * Math.min(window.devicePixelRatio || 1, 2));
        if (mapSize > 0 && map.width !== mapSize) map.width = map.height = mapSize;
      }
      const scale = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(1_000_000 / (nextWidth * nextHeight)));
      if (width === nextWidth && height === nextHeight && dpr === scale) return;
      width = nextWidth;
      height = nextHeight;
      dpr = scale;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    if (controls) observer.observe(controls);
    if (dock) observer.observe(dock);
    if (cashoutBadge) observer.observe(cashoutBadge);
    if (rightHud) observer.observe(rightHud);
    if (timeHud) observer.observe(timeHud);
    resize();

    const render = (now: number) => {
      animation = requestAnimationFrame(render);
      if (!width || !height) return;
      const scene = sceneRef.current;
      const { frames } = scene;
      if (!frames.length || !scene.width || !scene.height) return;
      playAt = Math.max(playAt, now - scene.streamOffset - playbackDelay);
      const next = frames.findIndex(frame => frame.at >= playAt);
      const index = next === -1 ? frames.length - 1 : next;
      const current = frames[index];
      const prior = frames[index - 1];
      const state = current.snapshot;
      const before = prior?.snapshot ?? null;
      if (snapshot !== state || previousSnapshot !== before) {
        snapshot = state;
        previousSnapshot = before;
        snakes = prepareSnakes(state, before, scene.playerId);
        player = state.snakes.find(snake => snake.id === scene.playerId);
        anchor = snakes.find(snake => snake.current.id === scene.playerId) ?? snakes[0];
        if (cashoutBadge) cashoutBadge.style.visibility = !scene.playerDead && player?.alive && player.cashout_value_micros != null ? "visible" : "hidden";
      }
      const amount = prior ? Math.max(0, Math.min(1, (playAt - prior.at) / (current.at - prior.at))) : 1;
      const predicted = scene.playerDead || cashoutRequestRef.current ? null : prediction.sample(now, angleRef.current ?? undefined);
      const focusX = predicted?.active ? predicted.x : anchor ? interpolate(anchor.previous?.x ?? anchor.current.x, anchor.current.x, amount) : player?.x ?? scene.width / 2;
      const focusY = predicted?.active ? predicted.y : anchor ? interpolate(anchor.previous?.y ?? anchor.current.y, anchor.current.y, amount) : player?.y ?? scene.height / 2;
      const wideView = player?.powers.camera;
      const targetZoom = Math.max(wideView ? .34 : .42, Math.min(1.48, height / (wideView ? 885 : 680)));
      const dt = Math.min(100, now - (lastFrameAt || now));
      zoom = zoom ? interpolate(zoom, targetZoom, 1 - Math.exp(-dt / 145)) : targetZoom;
      const viewW = width / zoom, viewH = height / zoom;
      const sideMargin = player?.alive ? Math.min(108, viewW * .14) : 0;
      const verticalMargin = player?.alive ? Math.min(32, viewH * .075) : 0;
      const targetX = viewW < scene.width
        ? Math.max(-sideMargin, Math.min(scene.width - viewW + sideMargin, focusX - viewW / 2)) : (scene.width - viewW) / 2;
      const targetY = viewH < scene.height
        ? Math.max(-verticalMargin, Math.min(scene.height - viewH + verticalMargin, focusY - viewH / 2)) : (scene.height - viewH) / 2;
      camera ??= [targetX, targetY];
      const ease = 1 - Math.exp(-dt / 72);
      lastFrameAt = now;
      camera[0] = interpolate(camera[0], targetX, ease);
      camera[1] = interpolate(camera[1], targetY, ease);
      const [left, top] = camera;
      const right = left + viewW, bottom = top + viewH;
      const worldScale = zoom * dpr;
      const cameraX = -left * worldScale, cameraY = -top * worldScale;
      if (!groundReady) bakeGround(scene.width, scene.height);

      if (!groundReady || left < -groundPadding || top < -groundPadding ||
          right > scene.width + groundPadding || bottom > scene.height + groundPadding) {
        context.setTransform(dpr, 0, 0, dpr, 0, 0);
        context.fillStyle = arenaFloorColor;
        context.fillRect(0, 0, width, height);
      }
      context.setTransform(worldScale, 0, 0, worldScale, cameraX, cameraY);
      if (groundReady) {
        const x = Math.max(-groundPadding, Math.floor(left)), y = Math.max(-groundPadding, Math.floor(top));
        const w = Math.min(scene.width + groundPadding, Math.ceil(right)) - x;
        const h = Math.min(scene.height + groundPadding, Math.ceil(bottom)) - y;
        if (w > 0 && h > 0) context.drawImage(ground, (x + groundPadding) * groundScale, (y + groundPadding) * groundScale,
          w * groundScale, h * groundScale, x, y, w, h);
      }

      const pickupFrame = amount < 1 ? before ?? state : state;
      for (const pickup of preferences.showPickups ? pickupFrame.pickups : []) {
        if (pickup.x < left - 19 || pickup.x > right + 19 || pickup.y < top - 19 || pickup.y > bottom + 19) continue;
        const bonus = pickup.bonus_value_micros ?? 0;
        const promotional = pickup.kind === "star" && bonus > 0 && bonus === pickup.value_micros;
        const mixed = pickup.kind === "star" && bonus > 0 && !promotional;
        const sprite = pickup.kind === "snk_coin" ? coin : promotional ? creditStar : star;
        context.drawImage(sprite, pickup.x - 19, pickup.y - 19, 38, 38);
        if (mixed) {
          context.beginPath();
          context.arc(pickup.x, pickup.y, 15, Math.PI / 4, Math.PI * 1.25);
          context.strokeStyle = "#7bdaff";
          context.lineWidth = 2.5;
          context.stroke();
        }
      }
      if (scene.effects.length) {
        scene.effects = scene.effects.filter(effect => playAt < effect.startsAt + 240);
        if (preferences.showPickups) {
          for (const effect of scene.effects) drawArenaPickup(context, effect.x, effect.y, (effect.bonus_value_micros ?? 0) > 0 ? "#7bdaff" : "#c4ff97", (playAt - effect.startsAt) / 240);
        }
      }

      for (const { current: snake, previous: old, points, bounds } of snakes) {
        const isPlayer = snake.id === scene.playerId;
        if (isPlayer && scene.playerDead) continue;
        if (bounds.right < left - 50 || bounds.left > right + 50 || bounds.bottom < top - 50 || bounds.top > bottom + 50) continue;
        const offset = (old?.body.length ?? 0) - snake.body.length;
        for (let i = 0; i < points.length; i++) {
          const [x, y] = snake.body[i];
          const previous = old?.body[Math.max(0, i + offset)];
          points[i][0] = interpolate(previous?.[0] ?? x, x, amount);
          points[i][1] = interpolate(previous?.[1] ?? y, y, amount);
        }
        const drawnPoints = isPlayer && predicted?.active ? predicted.points : points;
        const design = scene.designs[snake.id];
        const artKey = design ? snake.id : [snake.color, snake.accent, snake.pattern].join("/");
        let artVariant = art.get(artKey);
        if (!artVariant) {
          artVariant = createSnakeArt(snake.color, snake.accent, snake.pattern, faceReady ? face : undefined, design);
          art.set(artKey, artVariant);
        }
        const size = interpolate(old?.size ?? snake.size, snake.size, amount);
        if (snake.powers.speed) drawArenaBoostTrail(context, drawnPoints, now / 16.67, size);
        const priorAngle = old?.angle ?? snake.angle;
        const turn = Math.atan2(Math.sin(snake.angle - priorAngle), Math.cos(snake.angle - priorAngle));
        drawArenaSnake(context, drawnPoints, artVariant, size, isPlayer, isPlayer && predicted?.active ? predicted.angle : priorAngle + turn * amount);

        const [headX, headY] = drawnPoints[drawnPoints.length - 1];
        const headScreenX = (headX - left) * zoom;
        const badgeEdge = (headY - top - snake.size * 1.75) * zoom;
        if (isPlayer && cashoutBadge) {
          const maxX = width - safeRight - badgeWidth;
          const tagX = Math.min(maxX, Math.max(Math.min(controlsRight + 6, maxX), headScreenX - badgeWidth / 2));
          const above = badgeEdge - badgeHeight;
          const tagTop = Math.max(safeTop,
            tagX + badgeWidth > hudLeft ? hudBottom : 0,
            tagX < timerRight && tagX + badgeWidth > timerLeft ? timerBottom : 0);
          const tag = badgePlacement.place({ x: tagX, aboveY: above,
            belowY: (headY - top + snake.size * 1.7) * zoom,
            minY: tagTop, maxY: height - safeBottom - badgeHeight, now });
          cashoutBadge.style.transform = `translate3d(${Math.round(tag.x)}px, ${Math.round(tag.y)}px, 0)`;
        } else if ((snake.cashout_value_micros != null || snake.is_bot) && headScreenX >= 0 && headScreenX <= width && badgeEdge >= -15 && badgeEdge <= height + 10) {
          context.setTransform(dpr, 0, 0, dpr, 0, 0);
          const labels = opponentLabels(snake, preferences.showNames);
          const minimumY = (snake.bonus_round_score_micros ? 35 : 21) + (labels.cashout ? 24 : 0);
          paintOpponentBadge(context, snake.cashout_value_micros ?? snake.round_score_micros, snake.bonus_round_score_micros ?? 0, headScreenX, Math.max(minimumY, badgeEdge - (labels.caption ? 7 : 0)), labels);
          context.setTransform(worldScale, 0, 0, worldScale, cameraX, cameraY);
        }
      }
      if (mapContext && map && now >= nextMapAt) {
        drawArenaMinimap(mapContext, map.width, scene.width, scene.height, snakes, scene.playerId, amount, left, top, viewW, viewH);
        nextMapAt = now + 30;
      }
    };
    animation = requestAnimationFrame(render);
    return () => {
      cancelAnimationFrame(animation);
      observer.disconnect();
      face.onload = null;
    };
  }, [phase, prediction, preferences]);

  const controlsLocked = dead || cashoutPending || cashoutRemaining !== null;

  const startCashout = () => {
    if (controlsLocked || cashoutRequestRef.current || !cashoutAvailable || !cashoutValue) return;
    const requestId = crypto.randomUUID();
    if (!transmit({ type: "cashout.request", request_id: requestId })) return;
    cashoutRequestRef.current = requestId;
    prediction.reset();
    angleRef.current = null;
    heldArrows.current.clear();
    keyboardBoost.current = null;
    steeringPointer.current = null;
    knobRef.current?.style.removeProperty("transform");
    setCashoutPending(true);
  };

  const tryPower = useCallback((code: Power, held = false) => {
    if (phase !== "running" || controlsLocked || collectionRemaining !== null || cashoutRequestRef.current || !prices || active[code] || pendingRef.current.has(code)) return;
    const requestId = crypto.randomUUID();
    if (!transmit({ type: "power.activate", code, request_id: requestId, held })) return;
    pendingRef.current.set(code, requestId);
    setPending([...pendingRef.current.keys()]);
    return requestId;
  }, [active, collectionRemaining, controlsLocked, phase, prices, transmit]);

  const releaseBoost = useCallback(() => {
    if (!keyboardBoost.current) return;
    transmit({ type: "power.release", code: "speed", request_id: keyboardBoost.current });
    keyboardBoost.current = null;
  }, [transmit]);

  useEffect(() => {
    if (phase !== "running") return;
    const held = heldArrows.current;
    const updateAngle = () => {
      let x = 0, y = 0;
      held.forEach(key => { x += arenaKeys[key][0]; y += arenaKeys[key][1]; });
      if (x || y) {
        angleRef.current = Math.atan2(y, x);
        sendSteeringRef.current?.();
      }
    };
    const down = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLElement && (event.target.matches("input,textarea,select") || event.target.isContentEditable)) return;
      if (arenaKeys[event.key]) {
        event.preventDefault();
        if (controlsLocked || cashoutRequestRef.current) return;
        held.add(event.key);
        updateAngle();
      } else if (event.code === "Space" && !(event.target instanceof HTMLElement && event.target.closest("button"))) {
        event.preventDefault();
        if (!event.repeat && !keyboardBoost.current) keyboardBoost.current = tryPower("speed", true) ?? null;
      }
    };
    const up = (event: KeyboardEvent) => {
      if (held.delete(event.key)) updateAngle();
      if (event.code === "Space") releaseBoost();
    };
    const blur = () => {
      held.clear();
      releaseBoost();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, [controlsLocked, phase, releaseBoost, tryPower]);

  useEffect(() => {
    const fullscreenRoot = hostRef.current?.closest(".release");
    if (!fullscreenRoot) return;
    const update = () => {
      const entered = document.fullscreenElement === fullscreenRoot;
      if (entered || nativeFullscreen.current) setExpanded(entered);
      nativeFullscreen.current = entered;
    };
    document.addEventListener("fullscreenchange", update);
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !nativeFullscreen.current) setExpanded(false);
    };
    window.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("fullscreenchange", update);
      window.removeEventListener("keydown", escape);
      if (document.fullscreenElement === fullscreenRoot) void document.exitFullscreen().catch(() => undefined);
    };
  }, []);

  const toggleFullscreen = async () => {
    const fullscreenRoot = hostRef.current?.closest(".release");
    if (expanded) {
      if (fullscreenRoot && document.fullscreenElement === fullscreenRoot) await document.exitFullscreen().catch(() => undefined);
      setExpanded(false);
      return;
    }
    setExpanded(true);
    try { await fullscreenRoot?.requestFullscreen?.(); } catch {}
  };

  const steer = (event: React.PointerEvent<HTMLDivElement>) => {
    const gesture = steeringPointer.current;
    if (!gesture || gesture.id !== event.pointerId) return;
    const screenX = event.clientX - gesture.center[0];
    const screenY = event.clientY - gesture.center[1];
    const [x, y] = gesture.turned ? [screenY, -screenX] : [screenX, screenY];
    const magnitude = Math.hypot(x, y);
    const scale = Math.min(1, gesture.radius / Math.max(1, magnitude));
    if (knobRef.current) {
      knobRef.current.style.transform = `translate3d(calc(-50% + ${x * scale}px), calc(-50% + ${y * scale}px), 0)`;
    }
    if (magnitude > 5) {
      angleRef.current = Math.atan2(y, x);
      sendSteeringRef.current?.();
    }
  };

  const stopSteering = (event: React.PointerEvent<HTMLDivElement>) => {
    if (steeringPointer.current?.id !== event.pointerId) return;
    steeringPointer.current = null;
    knobRef.current?.style.removeProperty("transform");
  };

  const cancel = () => {
    if (phase === "connecting" || !transmit({ type: "queue.cancel" })) {
      socketRef.current?.close();
      onHome();
      return;
    }
    setCancelling(true);
  };

  const retry = () => {
    setVoiceBinding(null);
    setFeedback("");
    setQueue(null);
    setResult(null);
    setCancelling(false);
    setDead(false);
    setNotice(null);
    setPending([]);
    setPrices(null);
    setBalance(null);
    setBonusBalance(0);
    setCashoutBonus(0);
    setCashStarRewards(false);
    setActive(inactivePowers);
    setCashoutValue(null);
    setCashoutAvailable(false);
    setCashoutPending(false);
    setCashoutRemaining(null);
    setCashoutOutcome(null);
    setOpeningGrace(0);
    setRoundRemaining(null);
    setCollectionRemaining(null);
    setPlayerCounts(null);
    setPhase("connecting");
    setAttempt(value => value + 1);
  };

  const joining = phase === "connecting" || phase === "queue";
  const queueCapacity = queue?.capacity ?? 0;
  const queueMinimum = queue?.minimum ?? queueCapacity;
  const queuedCounts = queuedPlayerCounts(queue);
  const queuePlayers = queuedCounts.humans;
  const botFillEnabled = queue?.bot_fill_enabled === true;
  const startsIn = queue?.starts_in ?? null;
  const waitingForPlayers = queue !== null && startsIn === null;
  const visibleSeats = Math.min(7, queueCapacity);
  const collecting = collectionRemaining !== null;
  const finalCountdown = !collecting && roundRemaining !== null && roundRemaining <= 15;
  const collected = splitRoundValue(cashoutValue ?? 0, cashoutBonus);
  const outcome = result ? roundOutcome(result) : null;
  const settlement = result ? roundFinancialSummary(result) : null;
  const cashoutPrompt = cashoutPending || cashoutRemaining !== null ? "جارٍ السحب…"
    : roundRemaining !== null && roundRemaining <= 5 ? "أُغلق السحب"
    : !dead && cashoutAvailable && cashoutValue ? "اسحب الآن" : "نهاية الجولة";
  return <section className={expanded ? "rel-arena fullscreen" : "rel-arena"} ref={hostRef} aria-label="حلبة سنيكز"
    style={{ "--arena-joystick-scale": preferences.joystickScale / 100, "--arena-hud-opacity": preferences.hudOpacity / 100 } as CSSProperties}
    onPointerDown={() => void unlockArenaAudio()}>
    {voiceBinding && !dead && !cancelling && (phase === "queue" || phase === "running") && <ReleaseVoice key={voiceBinding.round_id + ":" + voiceBinding.participant_id} binding={voiceBinding} waiting={phase === "queue"} />}
    {phase === "running" && <>
      <canvas ref={canvasRef} className="rel-arena-canvas" aria-label="ميدان اللعب" />
      <div className="rel-snake-cashout" ref={cashoutBadgeRef} dir="ltr">
        <div className="rel-snake-money" aria-label={cashStarRewards ? "مكاسب النجوم النقدية، تُحفظ عند الفوز كآخر ناجٍ أو إتمام السحب" : "مكاسب الثعبان: النقد ورصيد اللعب منفصلان"}>
          <span>أنت</span><div><span>نقدي</span> <bdi>{cashoutValue === null ? "—" : money(collected.cash)}</bdi></div>
          {(!cashStarRewards || collected.bonus > 0) && <div className="rel-bonus-value"><span>رصيد لعب</span> <bdi>{cashoutValue === null ? "—" : money(collected.bonus)}</bdi></div>}
        </div>
        <button type="button" dir="rtl" disabled={controlsLocked || !cashoutAvailable || !cashoutValue}
          aria-label={live ? "سحب قيمة الثعبان إلى المحفظة" : "سحب قيمة الثعبان إلى المحفظة التجريبية"} aria-busy={cashoutPending || cashoutRemaining !== null}
          onPointerDown={event => event.currentTarget.setPointerCapture(event.pointerId)} onClick={startCashout}>
          {cashoutRemaining !== null && cashoutRemaining > 0 ? `سحب · ${cashoutRemaining} ث` : cashoutPending || cashoutRemaining !== null ? "جارٍ السحب…" : "سحب"}
        </button>
      </div>
      <div className="rel-arena-time-hud" ref={timeHudRef}>
        {(collecting || roundRemaining !== null) && <div className="rel-arena-clock" data-urgent={finalCountdown} data-collection={collecting}
          role="timer" aria-label={collecting ? "الوقت المتبقي لجمع النجوم" : "الوقت المتبقي للجولة"}>
          <bdi>{collecting ? collectionRemaining : roundTime(roundRemaining ?? 0)}</bdi>
          {collecting ? <span>{dead ? "الناجي الأخير يجمع النجوم" : "أنت آخر ناجٍ — اجمع النجوم"}</span>
            : finalCountdown && <span>{cashoutPrompt}</span>}
        </div>}
        {openingGrace > 0 && <div className="rel-arena-grace" role="timer" aria-label="حماية بداية الجولة">
          <Shield aria-hidden="true" /><span>حماية البداية</span><bdi>{openingGrace}</bdi>
        </div>}
      </div>
      <div className="rel-arena-top" dir="ltr">
        <div className="rel-arena-powers" role="group" aria-label="أدوات الجولة">
          {powers.map(({ code, label, text }) => {
            const price = prices ? money(prices[code]) : "";
            const stoppingCamera = code === "camera" && active.camera;
            const purchasing = pending.includes(code);
            return <button type="button" key={code} data-power={code}
              aria-label={stoppingCamera ? "إيقاف الرؤية الواسعة" : `${label}${price ? ` · ${price} من ${live ? "المحفظة" : "الرصيد التجريبي"}` : ""}`}
              aria-pressed={active[code]} aria-busy={purchasing}
              disabled={controlsLocked || !prices || purchasing || (collecting && !stoppingCamera) || (active[code] && !stoppingCamera)}
              onClick={() => stoppingCamera ? transmit({ type: "power.release", code }) : tryPower(code)}>
              {code === "camera" ? <Camera aria-hidden="true" /> : <span className="rel-arena-power-art" aria-hidden="true" />}
              <span className="rel-arena-power-copy"><span>{text}</span><bdi>{purchasing ? "…" : stoppingCamera ? "إيقاف" : price}</bdi></span>
            </button>;
          })}
          <button type="button" disabled data-power="shield" aria-label="الدرع غير متاح"><span className="rel-arena-power-art" aria-hidden="true" /><span>درع</span></button>
          <button type="button" disabled data-power="growth" aria-label="تعزيز النمو غير متاح"><span className="rel-arena-power-art" aria-hidden="true" /><span>نمو</span></button>
          <button type="button" data-arena-tool="fullscreen" onClick={() => void toggleFullscreen()} aria-label={expanded ? "إنهاء ملء الشاشة" : "ملء الشاشة"}>
            {expanded ? <Minimize /> : <Maximize />}
          </button>
        </div>
        <button type="button" onClick={onHome} aria-label="مغادرة الجولة"><House /></button>
      </div>
      <div className="rel-arena-right-hud" dir="ltr">
        <div className="rel-arena-status" dir="rtl">
          {balance !== null && <div className="rel-arena-wallet" aria-label={live ? "رصيد المحفظة" : "رصيد المحفظة التجريبي"}>
            <Coins aria-hidden="true" /><div><span>نقدي <bdi>{money(balance)}</bdi></span><span className="rel-bonus-value">رصيد لعب <bdi>{money(bonusBalance)}</bdi></span></div>
          </div>}
          {playerCounts && <div className="rel-arena-player-counts" aria-label="اللاعبون الباقون في الجولة">
            <span>حقيقيون <bdi>{playerCounts.humans}</bdi></span><span>آليون <bdi>{playerCounts.bots}</bdi></span>
          </div>}
        </div>
        <div className="rel-arena-money-legend" data-cash-stars={cashStarRewards} aria-label={cashStarRewards ? "النجوم الذهبية مكاسب نقدية تُحفظ عند الفوز كآخر ناجٍ أو إتمام السحب" : "النجوم: الذهبي نقدي، الأزرق رصيد لعب، واللونان مختلط"}>
          <span><i data-fund="cash" aria-hidden="true" />{cashStarRewards ? "نجوم نقدية" : "نقدي"}</span>
          {cashStarRewards ? <small>تُحفظ بالفوز أو السحب</small> : <><span><i data-fund="bonus" aria-hidden="true" />رصيد لعب</span><span><i data-fund="mixed" aria-hidden="true" />مختلط</span></>}
        </div>
        <canvas ref={minimapRef} className="rel-arena-mini" role="img" aria-label="خريطة الساحة · موقعك بالنقطة البيضاء" />
      </div>
      <div className="rel-arena-dock" dir="ltr">
        <div className="rel-arena-stick" aria-label="عصا التوجيه" role="group" aria-disabled={controlsLocked}
          onPointerDown={event => {
            if (controlsLocked || cashoutRequestRef.current || steeringPointer.current !== null) return;
            event.preventDefault();
            const stick = event.currentTarget;
            const bounds = stick.getBoundingClientRect();
            steeringPointer.current = {
              id: event.pointerId,
              center: [bounds.left + bounds.width / 2, bounds.top + bounds.height / 2],
              turned: getComputedStyle(stick).getPropertyValue("--release-turn").trim() === "90deg",
              radius: stick.clientWidth * .28,
            };
            event.currentTarget.setPointerCapture(event.pointerId);
            steer(event);
          }}
          onPointerMove={event => { if (!controlsLocked && !cashoutRequestRef.current) steer(event); }}
          onPointerUp={stopSteering} onPointerCancel={stopSteering} onLostPointerCapture={stopSteering}>
          <div className="rel-arena-knob" ref={knobRef} />
        </div>
      </div>
      {notice && <div key={notice.at} className="rel-arena-banner" data-elimination={notice.elimination} role="status">
        {notice.elimination && <Skull aria-hidden="true" />}
        <div className="rel-arena-banner-copy"><span dir="auto">{notice.text}</span>{notice.subject && <bdi>{notice.subject}</bdi>}</div>
      </div>}
    </>}
    {joining && <section className="rel-arena-queue" aria-labelledby="arena-queue-title">
      <header className="rel-arena-queue-header">
        <h1 id="arena-queue-title">جولة جديدة</h1>
        <dl className="rel-arena-queue-metrics" dir="ltr">
          <div><dt>{botFillEnabled ? "لاعب حقيقي في الانتظار" : waitingForPlayers ? "لاعب حقيقي لبدء الجولة" : "لاعب حقيقي في الانتظار"}</dt><dd><bdi>{queueCapacity ? queuePlayers + "/" + (waitingForPlayers && !botFillEnabled ? queueMinimum : queueCapacity) : "—"}</bdi></dd></div>
          <div className="rel-arena-queue-clock"><dt>{!queue ? "جارٍ الاتصال…" : waitingForPlayers ? "بانتظار اكتمال العدد" : "بدء الجولة خلال"}</dt><dd><bdi>{startsIn === null ? "—:—:—" : queueTime(startsIn)}</bdi></dd></div>
          <div><dt>{live ? "قيمة الدخول" : "قيمة الدخول التجريبية"}</dt><dd><bdi>{dollars(tier)}</bdi></dd></div>
        </dl>
      </header>
      <div className="rel-arena-stadium" aria-hidden="true" />
      <div className="rel-arena-queue-roster">
        <h2>استعدّ للمنافسة!</h2>
        <div className="rel-arena-queue-seats" aria-hidden="true" dir="ltr">
          {Array.from({ length: visibleSeats }, (_, index) => <span key={index} data-seat={index === 0 && queuePlayers > 0 ? "you" : index < queuePlayers ? "occupied" : "open"}>
            {index === 0 && queuePlayers > 0 ? <span className="rel-arena-seat-avatar" /> : index < queuePlayers ? <UserRound /> : "?"}
          </span>)}
          {queueCapacity > visibleSeats && <span className="rel-arena-seat-more">···</span>}
        </div>
        {botFillEnabled && <p className="rel-arena-queue-bots">حقيقيون: <bdi>{queuedCounts.humans}</bdi> · آليون متوقعون عند البدء: <bdi>{queuedCounts.expectedBots}</bdi>{queuedCounts.bots > 0 && <> · آليون انضموا: <bdi>{queuedCounts.bots}</bdi></>}</p>}
        <p role="status">{notice?.text || (queueMinimum ? botFillEnabled
          ? `مهلة الانضمام 15 ثانية من أول لاعب حقيقي. يُستكمل العدد إلى ${queueMinimum} بآليين عند الحاجة، وتُخصم الرسوم عند البدء.`
          : `الحد الأدنى ${queueMinimum} لاعبين حقيقيين، وتُخصم التذكرة أو الرسوم عند بدء الجولة.` : "يجري الاتصال بالحلبة.")}</p>
      </div>
      <div className="rel-arena-actions">
        <button type="button" onClick={cancel} disabled={cancelling}>{cancelling ? "جارٍ الإلغاء…" : "إلغاء الانتظار"}</button>
      </div>
    </section>}
    {phase === "error" && <div className="rel-arena-result" role="alert">
      <h1>تعذّر دخول الحلبة</h1>
      <p>{feedback}</p>
      <div className="rel-arena-actions">
        <button type="button" onClick={retry}>أعد المحاولة</button>
        <button type="button" onClick={onHome}>الرئيسية</button>
      </div>
    </div>}
    {phase === "cashout-result" && cashoutOutcome && <section className="rel-arena-result rel-cashout-result" aria-labelledby="cashout-result-title">
      <div className="rel-cashout-result-icon" aria-hidden="true">{cashoutOutcome.type === "cashout.complete" ? <Coins /> : <Skull />}</div>
      <h1 id="cashout-result-title">{cashoutOutcome.type === "cashout.complete" ? "تم السحب بنجاح" : "انتهت محاولة السحب"}</h1>
      {cashoutOutcome.type === "cashout.complete"
        ? <div className="rel-cashout-balance-split"><p>أُضيف نقدي <bdi>{money(splitRoundValue(cashoutOutcome.payout_micros, cashoutOutcome.bonus_payout_micros).cash)}</bdi> {(cashoutOutcome.bonus_payout_micros ?? 0) > 0 && <> ورصيد لعب <bdi>{money(cashoutOutcome.bonus_payout_micros ?? 0)}</bdi></>}.</p><p>رصيدك النقدي <bdi>{money(cashoutOutcome.balance_micros)}</bdi> · رصيد اللعب <bdi>{money(cashoutOutcome.bonus_balance_micros ?? 0)}</bdi>.</p><small>{cashStarRewards ? "مكاسب النجوم أُضيفت إلى رصيدك النقدي. رصيد اللعب نفسه يبقى مخصصاً للجولات والمزايا." : "رصيد اللعب مخصص للجولات والمزايا ولا يمكن سحبه نقداً."}</small></div>
        : <p>{cashoutOutcome.reason === "wall" ? "اصطدمت بحافة الساحة أثناء السحب." : cashoutOutcome.reason === "disconnect" ? "انقطع الاتصال أثناء السحب." : cashoutOutcome.reason === "time_limit" ? "انتهى وقت الجولة أثناء السحب." : "أُقصيت أثناء السحب."} قيمة السحب <bdi>{money(0)}</bdi>.</p>}
      <div className="rel-arena-actions"><button type="button" onClick={onHome}>العودة إلى الرئيسية</button></div>
    </section>}
    {phase === "complete" && result && outcome && <section className="rel-arena-result rel-arena-result-podium" aria-labelledby="arena-result-title">
      <div className="rel-arena-result-heading">
        <header className="rel-arena-ribbon"><Trophy aria-hidden="true" /><h1 id="arena-result-title">{outcome.title}</h1></header>
        <div className="rel-arena-outcome" data-bot-winner={outcome.winnerIsBot} role="status">
          <p><strong>{outcome.headline}{outcome.winner && <>: <bdi>{outcome.winner.name}</bdi>{outcome.winnerIsBot && <small>لاعب آلي</small>}</>}</strong></p>
          <p>{outcome.detail}</p>
        </div>
      </div>
      <ol className="rel-arena-podium" data-finalists={result.top_three.length} aria-label="ترتيب أداء اللاعبين في الجولة">
        {result.top_three.map(player => <li key={player.participant_id} data-rank={player.rank} data-winner={outcome.winner?.participant_id === player.participant_id}>
          <div className="rel-arena-podium-portrait" aria-hidden="true" />
          <div className="rel-arena-podium-plaque">
            <span className="rel-arena-medal" aria-label={`المركز ${player.rank}`}>{player.rank}</span>
            <strong><bdi>{player.name}</bdi>{player.is_bot && !player.name.startsWith("آلي ") && <small>آلي</small>}</strong>
            {outcome.winner?.participant_id === player.participant_id && <span className="rel-arena-winner-label">الفائز</span>}
            <span className="rel-arena-podium-value"><small>قيمة النجوم المتبقية</small><bdi>{money(player.round_score_micros)}</bdi>{(player.bonus_round_score_micros ?? 0) > 0 && <small className="rel-bonus-value">منها رصيد لعب <bdi>{money(player.bonus_round_score_micros ?? 0)}</bdi></small>}</span>
            <span className="rel-arena-podium-reward"><small>حُوّل للمحفظة</small><bdi>{money(splitRoundValue(player.earnings_micros, player.bonus_earnings_micros).cash)}</bdi> نقدي{player.is_bot && <small>لاعب آلي · بلا محفظة</small>}{(player.bonus_earnings_micros ?? 0) > 0 && <small className="rel-bonus-value">رصيد لعب <bdi>{money(player.bonus_earnings_micros ?? 0)}</bdi></small>}</span>
          </div>
        </li>)}
      </ol>
      {settlement && <section className="rel-arena-settlement" aria-labelledby="arena-settlement-title">
        <h2 id="arena-settlement-title">توزيع قيمة النجوم</h2>
        <p>هذه قيمة جوائز النجوم، وليست مجموع رسوم دخول الجولة.</p>
        <dl>{settlement.map(card => {
          const value = splitRoundValue(card.totalMicros, card.bonusMicros);
          return <div key={card.key} data-settlement={card.key}>
            <dt>{card.title}</dt>
            <dd><bdi>{money(value.cash)}</bdi><span> نقدي</span></dd>
            {value.bonus > 0 && <small className="rel-bonus-value">رصيد لعب <bdi>{money(value.bonus)}</bdi></small>}
          </div>;
        })}</dl>
      </section>}
      {result.player && <dl className="rel-arena-stats">
        <div><dt><Coins aria-hidden="true" /> حُوّل إلى محفظتك نقداً</dt><dd><bdi>{money(splitRoundValue(result.player.earnings_micros, result.player.bonus_earnings_micros).cash)}</bdi></dd>{(result.player.bonus_earnings_micros ?? 0) > 0 && <small className="rel-bonus-value">رصيد لعب غير قابل للسحب <bdi>{money(result.player.bonus_earnings_micros ?? 0)}</bdi></small>}</div>
        <div><dt><Trophy aria-hidden="true" /> ترتيبك</dt><dd>#{result.player.rank}</dd><small>النجوم المتبقية <bdi>{money(result.player.round_score_micros)}</bdi></small>{(result.player.bonus_round_score_micros ?? 0) > 0 && <small className="rel-bonus-value">منها رصيد لعب <bdi>{money(result.player.bonus_round_score_micros ?? 0)}</bdi></small>}</div>
        <div><dt><ChartNoAxesColumn aria-hidden="true" /> حجم الثعبان</dt><dd>{result.player.segments} جزءاً</dd></div>
        <div><dt><Skull aria-hidden="true" /> الإقصاءات</dt><dd>{result.player.kills}</dd></div>
      </dl>}
      <div className="rel-arena-result-footer">
        {result.player && <p className="rel-arena-payout-explanation">{playerPayoutExplanation(result)}</p>}
        <div className="rel-arena-actions">
        <button type="button" onClick={onHome}>العودة إلى الرئيسية <ChevronsLeft aria-hidden="true" /></button>
        </div>
      </div>
    </section>}
  </section>;
}
