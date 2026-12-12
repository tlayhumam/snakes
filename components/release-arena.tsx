"use client";

import { ArrowUpRight, Camera, ChartNoAxesColumn, Clock3, Coins, House, Magnet, Maximize, Minimize, Shield, Skull, Trophy, UserRound, Users, Zap } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  createArenaCoin, createArenaGlint, createSnakeArt,
  drawArenaBoostTrail, drawArenaPickup, drawArenaSnake,
} from "@/lib/arena-art";
import { vibrateOnCrash } from "@/lib/crash-vibration";
import { arenaSound, readAudioPreferences, setArenaMusic, unlockArenaAudio } from "@/lib/release-audio";
import { dollars, releaseSocket, type Account } from "@/lib/release-api";

type Point = [number, number];
type Power = "speed" | "magnet" | "camera";
type Pattern = "bands" | "dots" | "stars";
type Phase = "connecting" | "queue" | "running" | "complete" | "error";
type ArenaSnake = {
  id: string;
  name: string;
  body: Point[];
  x: number;
  y: number;
  size: number;
  color: string;
  accent: string;
  pattern: Pattern;
  alive: boolean;
  is_bot: boolean;
  round_score_micros: number;
  powers: Record<Power, boolean>;
};
type Pickup = { id: string; kind: "star" | "snk_coin"; x: number; y: number };
type Snapshot = { type: "snapshot"; snakes: ArenaSnake[]; pickups: Pickup[] };
type Standings = {
  participant_id: string;
  rank: number;
  name: string;
  is_bot: boolean;
  kills: number;
  round_score_micros: number;
  earnings_micros: number;
  refunded_bounty_micros?: number;
  collected_stars: number;
  collected_snk_coins: number;
  segments: number;
  size: number;
  survived: boolean;
};
type RoundResult = { type: "round_complete"; top_three: Standings[]; player: Standings | null };
type Queue = { type: "queue.status"; participant_id: string; players: number; capacity: number; starts_in: number };
type ArenaEvent = Queue | Snapshot | RoundResult
  | { type: "match.start"; participant_id: string; arena_width: number; arena_height: number; players: number; human_players: number }
  | { type: "elimination"; victim_id: string; victim_name: string; killer_id: string | null; killer_name: string | null; reason: string }
  | { type: "power.activated"; code: Power; consumed: boolean }
  | { type: "error"; code: string; message: string; power?: Power }
  | { type: "queue.cancelled" };
type RenderState = {
  before: Snapshot | null;
  latest: Snapshot | null;
  receivedAt: number;
  playerId: string;
  width: number;
  height: number;
  effects: Array<Pickup & { removeAt: number }>;
};

const arenaKeys: Record<string, Point> = {
  ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0],
};
const powers = [
  { code: "speed", label: "دَفعة السرعة", icon: Zap, inventory: "speed_boosts" },
  { code: "magnet", label: "المغناطيس", icon: Magnet, inventory: "magnets" },
  { code: "camera", label: "الرؤية الواسعة", icon: Camera, inventory: "cameras" },
] as const;
const notificationTime = 3_000;

function frameState(): RenderState {
  return { before: null, latest: null, receivedAt: 0, playerId: "", width: 1400, height: 900, effects: [] };
}

function interpolate(old: number, current: number, amount: number) {
  return old + (current - old) * amount;
}

function scoreText(micros: number) {
  return "SNK " + (micros / 1_000_000).toFixed(3);
}

function demoDollars(micros: number) {
  return "$" + (micros / 1_000_000).toFixed(micros % 10_000 ? 3 : 2);
}

function queueTime(seconds: number) {
  const remaining = Math.max(0, seconds);
  return [Math.floor(remaining / 3600), Math.floor(remaining / 60) % 60, remaining % 60]
    .map(unit => String(unit).padStart(2, "0")).join(":");
}

function pickupSprite(color: string) {
  const image = document.createElement("canvas");
  image.width = image.height = 56;
  const context = image.getContext("2d");
  if (!context) return image;
  const glow = context.createRadialGradient(28, 28, 3, 28, 28, 28);
  glow.addColorStop(0, color);
  glow.addColorStop(.28, color + "b5");
  glow.addColorStop(1, color + "00");
  context.fillStyle = glow;
  context.fillRect(0, 0, 56, 56);
  context.fillStyle = "#fff5ce";
  context.beginPath();
  for (let point = 0; point < 10; point++) {
    const angle = point * Math.PI / 5 - Math.PI / 2;
    const radius = point % 2 ? 4.5 : 10;
    context.lineTo(28 + Math.cos(angle) * radius, 28 + Math.sin(angle) * radius);
  }
  context.closePath();
  context.fill();
  return image;
}

export function ReleaseArena({ tier, account, onHome }: { tier: number; account: Account; onHome: () => void }) {
  const [phase, setPhase] = useState<Phase>("connecting");
  const [attempt, setAttempt] = useState(0);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [result, setResult] = useState<RoundResult | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [notice, setNotice] = useState<{ text: string; elimination: boolean; at: number } | null>(null);
  const [feedback, setFeedback] = useState("");
  const [dead, setDead] = useState(false);
  const [inventory, setInventory] = useState(account.wallet.inventory);
  const [active, setActive] = useState<Record<Power, boolean>>({ magnet: false, speed: false, camera: false });
  const [boostHeld, setBoostHeld] = useState(false);
  const [knob, setKnob] = useState<Point>([0, 0]);
  const hostRef = useRef<HTMLElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const radarRef = useRef<HTMLCanvasElement>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const homeRef = useRef(onHome);
  const sceneRef = useRef<RenderState>(frameState());
  const pendingRef = useRef(new Set<Power>());
  const angleRef = useRef<number | null>(null);
  const steeringPointer = useRef<number | null>(null);
  const boostPointer = useRef<number | null>(null);
  const keyboardBoost = useRef(false);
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

  const announce = useCallback((message: string, elimination = false) => {
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    setNotice({ text: message, elimination, at: performance.now() });
    noticeTimer.current = setTimeout(() => setNotice(null), notificationTime);
  }, []);

  useEffect(() => {
    let disposed = false;
    let finished = false;
    let failure = false;
    sceneRef.current = frameState();
    pendingRef.current.clear();
    angleRef.current = null;
    setArenaMusic("loading");
    const socket = releaseSocket(tier);
    socketRef.current = socket;
    const reportFailure = (message: string) => {
      if (disposed || finished || failure) return;
      failure = true;
      setFeedback(message);
      setPhase("error");
      setArenaMusic(null);
    };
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
        case "queue.status":
          scene.playerId = payload.participant_id;
          setQueue(payload);
          setPhase("queue");
          break;
        case "queue.cancelled":
          finished = true;
          homeRef.current();
          break;
        case "match.start":
          scene.playerId = payload.participant_id;
          scene.width = payload.arena_width;
          scene.height = payload.arena_height;
          setPhase("running");
          setArenaMusic(null);
          arenaSound("start");
          break;
        case "snapshot": {
          const now = performance.now();
          const player = payload.snakes.find(snake => snake.id === scene.playerId);
          if (scene.latest && player?.alive) {
            const remainingPickups = new Set(payload.pickups.map(pickup => pickup.id));
            const collected = scene.latest.pickups.filter(pickup => (
              !remainingPickups.has(pickup.id) && Math.hypot(pickup.x - player.x, pickup.y - player.y) < 38
            ));
            scene.effects.push(...collected.map(pickup => ({ ...pickup, removeAt: now + 240 })));
          }
          scene.before = scene.latest;
          scene.latest = payload;
          scene.receivedAt = now;
          if (player) {
            setActive(current => (
              current.magnet === player.powers.magnet && current.camera === player.powers.camera &&
              current.speed === player.powers.speed ? current : player.powers
            ));
          }
          break;
        }
        case "elimination":
          if (payload.victim_id === scene.playerId) {
            setDead(true);
            announce(payload.reason === "wall" ? "اصطدمت بحافة الساحة" : "أُقصيت من الجولة. يمكنك مواصلة المشاهدة.", true);
            arenaSound("crash");
            vibrateOnCrash();
          } else if (payload.killer_id === scene.playerId) {
            announce("تم القضاء على " + payload.victim_name, true);
            arenaSound("kill");
          } else if (payload.killer_name && readAudioPreferences().notifications) {
            announce(payload.killer_name + " أقصى " + payload.victim_name, true);
          }
          break;
        case "power.activated": {
          if (!pendingRef.current.delete(payload.code)) break;
          if (!payload.consumed) break;
          const power = powers.find(item => item.code === payload.code);
          if (power) setInventory(current => ({ ...current, [power.inventory]: Math.max(0, current[power.inventory] - 1) }));
          break;
        }
        case "round_complete":
          finished = true;
          setResult(payload);
          setPhase("complete");
          if (payload.player?.survived) arenaSound("win");
          break;
        case "error":
          if (payload.code === "power_unavailable") {
            if (payload.power) pendingRef.current.delete(payload.power);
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
      if (noticeTimer.current) clearTimeout(noticeTimer.current);
      socket.close();
      socketRef.current = null;
      setArenaMusic(null);
    };
  }, [announce, attempt, tier]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context || phase !== "running") return;
    const coin = createArenaCoin();
    const star = pickupSprite("#ffc844");
    const art = new Map<string, ReturnType<typeof createSnakeArt>>();
    const floor = new Image();
    const face = new Image();
    let terrain: CanvasPattern | null = null;
    floor.onload = () => { terrain = context.createPattern(floor, "repeat"); };
    face.onload = () => art.clear();
    floor.src = "/snickz-arena-floor.webp";
    face.src = "/snickz-arena-head.webp";
    const radar = radarRef.current?.getContext("2d");
    let lastRadar: Snapshot | null = null;
    const particles = ["#4bedff", "#ef4eeb", "#ffcb46", "#7d86ff", "#70ff88"].map((color, band) => ({
      color,
      sprite: createArenaGlint(color),
      dots: Array.from({ length: 51 }, (_, i) => ({
        x: ((i * 371 + band * 137 + 51) % 1400) / 1400,
        y: ((i * 173 + band * 83 + 77) % 900) / 900,
        size: i % 4 === 0 ? 17 + (i % 7) * 2.8 : 1 + (i % 3) * .32,
        shimmer: (i * 2.399 + band * 1.51) % (Math.PI * 2),
      })),
    }));
    let frame = 0;
    let animation = 0;
    let nextInputAt = 0;
    let lastAngle: number | null = null;
    let sequence = 0;
    let camera: Point | null = null;
    let width = 0, height = 0, dpr = 1;
    let lighting: CanvasGradient | null = null;
    let mist: CanvasGradient | null = null;
    const resize = () => {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      lighting = context.createRadialGradient(width * .44, height * .42, 0, width * .49, height * .49, Math.max(width, height) * .69);
      lighting.addColorStop(0, "#1769aa44");
      lighting.addColorStop(.42, "#07102500");
      lighting.addColorStop(1, "#020409e0");
      mist = context.createRadialGradient(width * .78, height * .23, 0, width * .78, height * .23, Math.max(width, height) * .58);
      mist.addColorStop(0, "#9726d039");
      mist.addColorStop(.58, "#451d7420");
      mist.addColorStop(1, "#28134a00");
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    const render = (now: number) => {
      animation = requestAnimationFrame(render);
      if (!width || !height) return;
      const angle = angleRef.current;
      if (angle !== null && angle !== lastAngle && now >= nextInputAt) {
        transmit({ type: "input", angle, sequence: ++sequence });
        lastAngle = angle;
        nextInputAt = now + 35;
      }
      const scene = sceneRef.current;
      const state = scene.latest;
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      context.fillStyle = "#0e1020";
      context.fillRect(0, 0, width, height);
      if (!state) return;
      if (radar && lastRadar !== state) {
        lastRadar = state;
        radar.clearRect(0, 0, 144, 144);
        for (const snake of state.snakes) {
          if (!snake.alive) continue;
          const isPlayer = snake.id === scene.playerId;
          const x = 72 + (snake.x / scene.width - .5) * 98;
          const y = 72 + (snake.y / scene.height - .5) * 98;
          radar.beginPath();
          radar.fillStyle = isPlayer ? "#fff3a3" : snake.color;
          radar.arc(x, y, isPlayer ? 4.7 : 2.65, 0, Math.PI * 2);
          radar.fill();
        }
      }
      const amount = Math.min(1, (now - scene.receivedAt) / 100);
      const previous = new Map(scene.before?.snakes.map(snake => [snake.id, snake]));
      const player = state.snakes.find(snake => snake.id === scene.playerId);
      const anchor = player?.alive ? player : state.snakes.find(snake => snake.alive) ?? player;
      const oldAnchor = anchor && previous.get(anchor.id);
      const focusX = anchor ? interpolate(oldAnchor?.x ?? anchor.x, anchor.x, amount) : scene.width / 2;
      const focusY = anchor ? interpolate(oldAnchor?.y ?? anchor.y, anchor.y, amount) : scene.height / 2;
      const zoom = Math.max(.58, Math.min(1.48, height / (player?.powers.camera ? 600 : 435)));
      const viewW = width / zoom, viewH = height / zoom;
      const targetX = viewW < scene.width
        ? Math.max(0, Math.min(scene.width - viewW, focusX - viewW / 2)) : (scene.width - viewW) / 2;
      const targetY = viewH < scene.height
        ? Math.max(0, Math.min(scene.height - viewH, focusY - viewH / 2)) : (scene.height - viewH) / 2;
      camera ??= [targetX, targetY];
      camera[0] = interpolate(camera[0], targetX, .14);
      camera[1] = interpolate(camera[1], targetY, .14);
      const worldScale = zoom * dpr;
      const cameraX = -camera[0] * worldScale;
      const cameraY = -camera[1] * worldScale;
      context.setTransform(worldScale, 0, 0, worldScale, cameraX, cameraY);
      context.fillStyle = terrain ?? "#0b1020";
      context.fillRect(0, 0, scene.width, scene.height);
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (lighting) {
        context.fillStyle = lighting;
        context.fillRect(0, 0, width, height);
      }
      if (mist) {
        context.fillStyle = mist;
        context.fillRect(0, 0, width, height);
      }
      context.setTransform(worldScale, 0, 0, worldScale, cameraX, cameraY);

      for (const { color, dots, sprite } of particles) {
        context.fillStyle = color;
        for (const dot of dots) {
          const x = dot.x * scene.width, y = dot.y * scene.height;
          if (x < camera[0] - 18 || x > camera[0] + viewW + 18 ||
            y < camera[1] - 18 || y > camera[1] + viewH + 18) continue;
          if (dot.size <= 2) {
            context.globalAlpha = .54;
            context.fillRect(x, y, dot.size, dot.size);
            context.globalAlpha = 1;
          } else {
            const pulse = .72 + Math.sin(now * .0035 + dot.shimmer) * .28;
            context.globalAlpha = pulse;
            context.drawImage(sprite, x - dot.size / 2, y - dot.size / 2, dot.size, dot.size);
            context.globalAlpha = 1;
          }
        }
      }
      context.strokeStyle = "#f4a74733";
      context.lineWidth = 9;
      context.strokeRect(4, 4, scene.width - 8, scene.height - 8);
      context.strokeStyle = "#eca945ba";
      context.lineWidth = 1.5;
      context.strokeRect(8, 8, scene.width - 16, scene.height - 16);
      for (const pickup of state.pickups) {
        const sprite = pickup.kind === "snk_coin" ? coin : star;
        context.drawImage(sprite, pickup.x - 19, pickup.y - 19, 38, 38);
      }
      scene.effects = scene.effects.filter(effect => effect.removeAt > now);
      scene.effects.forEach(effect => {
        drawArenaPickup(context, effect.x, effect.y, "#c4ff97", 1 - (effect.removeAt - now) / 240);
      });

      for (const snake of state.snakes) {
        if (!snake.alive || !snake.body.length || snake.x < camera[0] - 270 ||
          snake.x > camera[0] + viewW + 270 || snake.y < camera[1] - 270 ||
          snake.y > camera[1] + viewH + 270) continue;
        const old = previous.get(snake.id);
        const body: Point[] = old?.body.length === snake.body.length
          ? snake.body.map(([x, y], i) => [interpolate(old.body[i][0], x, amount), interpolate(old.body[i][1], y, amount)])
          : snake.body;
        const isPlayer = snake.id === scene.playerId;
        const artKey = [snake.color, snake.accent, snake.pattern].join("/");
        let artVariant = art.get(artKey);
        if (!artVariant) {
          artVariant = createSnakeArt(snake.color, snake.accent, snake.pattern, face);
          art.set(artKey, artVariant);
        }
        if (snake.powers.speed) drawArenaBoostTrail(context, body, frame, snake.size);
        drawArenaSnake(context, body, artVariant, snake.size, isPlayer);
        if (isPlayer || snake.is_bot) {
          const [headX, headY] = body[body.length - 1];
          context.font = isPlayer ? "bold 12px Tahoma, sans-serif" : "10px Tahoma, sans-serif";
          context.textAlign = "center";
          const badge = isPlayer ? scoreText(snake.round_score_micros) : "آلي";
          const labelY = headY - snake.size * (isPlayer ? 2.03 : 1);
          context.lineWidth = 3;
          context.strokeStyle = "#070910";
          context.lineJoin = "round";
          context.strokeText(badge, headX, labelY);
          context.fillStyle = isPlayer ? "#fff3bb" : "#c2cfdf";
          context.fillText(badge, headX, labelY);
        }
      }
      frame++;
    };
    animation = requestAnimationFrame(render);
    return () => {
      cancelAnimationFrame(animation);
      observer.disconnect();
      floor.onload = null;
      face.onload = null;
    };
  }, [phase, transmit]);

  const tryPower = useCallback((code: Power) => {
    if (phase !== "running" || dead || pendingRef.current.has(code)) return;
    const power = powers.find(item => item.code === code);
    if (!power || inventory[power.inventory] < 1) {
      announce("الميزة غير متاحة في مخزونك");
      return;
    }
    if (transmit({ type: "power.activate", code })) pendingRef.current.add(code);
  }, [announce, dead, inventory, phase, transmit]);

  const releaseBoost = useCallback(() => {
    if (boostPointer.current === null && !keyboardBoost.current) {
      setBoostHeld(false);
      transmit({ type: "power.release", code: "speed" });
    }
  }, [transmit]);

  useEffect(() => {
    if (phase !== "running") return;
    const held = heldArrows.current;
    const updateAngle = () => {
      let x = 0, y = 0;
      held.forEach(key => { x += arenaKeys[key][0]; y += arenaKeys[key][1]; });
      if (x || y) angleRef.current = Math.atan2(y, x);
    };
    const down = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLElement && (event.target.matches("input,textarea,select") || event.target.isContentEditable)) return;
      if (arenaKeys[event.key]) {
        event.preventDefault();
        held.add(event.key);
        updateAngle();
      } else if (event.code === "Space" && !(event.target instanceof HTMLElement && event.target.closest("button"))) {
        event.preventDefault();
        if (!keyboardBoost.current) {
          keyboardBoost.current = true;
          setBoostHeld(true);
          tryPower("speed");
        }
      }
    };
    const up = (event: KeyboardEvent) => {
      if (held.delete(event.key)) updateAngle();
      if (event.code === "Space") {
        keyboardBoost.current = false;
        releaseBoost();
      }
    };
    const blur = () => {
      held.clear();
      keyboardBoost.current = false;
      boostPointer.current = null;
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
  }, [phase, releaseBoost, tryPower]);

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
    const stick = event.currentTarget;
    const bounds = stick.getBoundingClientRect();
    const screenX = event.clientX - bounds.left - bounds.width / 2;
    const screenY = event.clientY - bounds.top - bounds.height / 2;
    const turned = getComputedStyle(stick).getPropertyValue("--release-turn").trim() === "90deg";
    const [x, y] = turned ? [screenY, -screenX] : [screenX, screenY];
    const magnitude = Math.hypot(x, y);
    const radius = stick.clientWidth * .28;
    const scale = Math.min(1, radius / Math.max(1, magnitude));
    setKnob([x * scale, y * scale]);
    if (magnitude > 5) angleRef.current = Math.atan2(y, x);
  };

  const stopSteering = (event: React.PointerEvent<HTMLDivElement>) => {
    if (steeringPointer.current !== event.pointerId) return;
    steeringPointer.current = null;
    setKnob([0, 0]);
  };

  const stopBoost = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (boostPointer.current !== event.pointerId) return;
    boostPointer.current = null;
    releaseBoost();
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
    setFeedback("");
    setQueue(null);
    setResult(null);
    setCancelling(false);
    setDead(false);
    setNotice(null);
    setPhase("connecting");
    setAttempt(value => value + 1);
  };

  const joining = phase === "connecting" || phase === "queue";
  const queueCapacity = queue?.capacity ?? 0;
  const queuePlayers = queue?.players ?? 0;
  const visibleSeats = Math.min(7, queueCapacity);
  return <section className={expanded ? "rel-arena fullscreen" : "rel-arena"} ref={hostRef} aria-label="حلبة سنيكز"
    onPointerDown={() => void unlockArenaAudio()}>
    {phase === "running" && <>
      <canvas ref={canvasRef} className="rel-arena-canvas" aria-label="ميدان اللعب" />
      <canvas ref={radarRef} className="rel-arena-radar" width={144} height={144} aria-label="خريطة مواقع اللاعبين" />
      <div className="rel-arena-top" dir="ltr">
        <button type="button" onClick={onHome} aria-label="مغادرة الجولة"><House /></button>
        <div className="rel-arena-powers" dir="ltr">
          {powers.map(({ code, label, icon: Icon, inventory: slot }) => code === "speed"
            ? <button type="button" key={code} data-power={code} aria-label={label} aria-pressed={active.speed}
              disabled={dead || (!inventory[slot] && !active.speed && !boostHeld)}
              onPointerDown={event => {
                if (boostPointer.current !== null) return;
                event.preventDefault();
                boostPointer.current = event.pointerId;
                setBoostHeld(true);
                event.currentTarget.setPointerCapture(event.pointerId);
                tryPower("speed");
              }} onPointerUp={stopBoost} onPointerCancel={stopBoost} onLostPointerCapture={stopBoost}
              onKeyDown={event => {
                if (!event.repeat && (event.code === "Space" || event.key === "Enter")) {
                  event.preventDefault();
                  keyboardBoost.current = true;
                  setBoostHeld(true);
                  tryPower("speed");
                }
              }} onKeyUp={event => {
                if (event.code === "Space" || event.key === "Enter") {
                  keyboardBoost.current = false;
                  releaseBoost();
                }
              }}><Icon aria-hidden="true" /><span>اندفاع</span><small>{inventory[slot]}</small></button>
            : <button type="button" key={code} data-power={code} aria-label={label} aria-pressed={active[code]}
              disabled={dead || (code === "magnet" && active.magnet) || (!inventory[slot] && !active[code])}
              onClick={() => code === "camera" && active.camera
                ? transmit({ type: "power.release", code }) : tryPower(code)}>
              <Icon aria-hidden="true" />{code === "magnet" && <span>مغناطيس</span>}<small>{inventory[slot]}</small>
            </button>
          )}
          <button type="button" disabled data-power="shield" aria-label="الدرع غير متاح"><Shield aria-hidden="true" /><span>درع</span></button>
          <button type="button" disabled data-power="growth" aria-label="تعزيز النمو غير متاح"><ArrowUpRight aria-hidden="true" /><span>زيادة الحجم</span></button>
          <button type="button" data-arena-tool="fullscreen" onClick={() => void toggleFullscreen()} aria-label={expanded ? "إنهاء ملء الشاشة" : "ملء الشاشة"}>
            {expanded ? <Minimize /> : <Maximize />}
          </button>
        </div>
      </div>
      <div className="rel-arena-dock" dir="ltr">
        <div className="rel-arena-stick" aria-label="عصا التوجيه" role="group" aria-disabled={dead}
          onPointerDown={event => {
            if (dead || steeringPointer.current !== null) return;
            event.preventDefault();
            steeringPointer.current = event.pointerId;
            event.currentTarget.setPointerCapture(event.pointerId);
            steer(event);
          }}
          onPointerMove={event => { if (!dead && steeringPointer.current === event.pointerId) steer(event); }}
          onPointerUp={stopSteering} onPointerCancel={stopSteering} onLostPointerCapture={stopSteering}>
          <div className="rel-arena-knob" style={{ transform: `translate(calc(-50% + ${knob[0]}px), calc(-50% + ${knob[1]}px))` }} />
        </div>
      </div>
      {notice && <div key={notice.at} className="rel-arena-banner" data-elimination={notice.elimination} role="status">{notice.elimination && <Skull aria-hidden="true" />}<span>{notice.text}</span></div>}
    </>}
    {joining && <section className="rel-arena-queue" aria-labelledby="arena-queue-title">
      <header className="rel-arena-queue-header">
        <h1 id="arena-queue-title">جولة جديدة</h1>
        <dl className="rel-arena-queue-metrics" dir="ltr">
          <div><dt>لاعب في الانتظار</dt><dd><Users aria-hidden="true" /><bdi>{queueCapacity ? queuePlayers + " / " + queueCapacity : "—"}</bdi></dd></div>
          <div className="rel-arena-queue-clock"><dt>{queue ? "بدء الجولة خلال" : "جارٍ الاتصال…"}</dt><dd><Clock3 aria-hidden="true" /><bdi>{queue ? queueTime(queue.starts_in) : "—:—:—"}</bdi></dd></div>
          <div><dt>قيمة الدخول التجريبية</dt><dd><Coins aria-hidden="true" /><bdi>{dollars(tier)}</bdi></dd></div>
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
        <p role="status">{notice?.text || "تُستكمل المقاعد الشاغرة بلاعبين آليين."}</p>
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
    {phase === "complete" && result && <section className="rel-arena-result rel-arena-result-podium" aria-labelledby="arena-result-title">
      <header className="rel-arena-ribbon"><Trophy aria-hidden="true" /><h1 id="arena-result-title">انتهت الجولة</h1></header>
      <ol className="rel-arena-podium" data-finalists={result.top_three.length} aria-label="المراكز الأولى">
        {result.top_three.map(player => <li key={player.participant_id} data-rank={player.rank}>
          <div className="rel-arena-podium-portrait" aria-hidden="true" />
          <div className="rel-arena-podium-plaque">
            <span className="rel-arena-medal" aria-label={`المركز ${player.rank}`}>{player.rank}</span>
            <strong><bdi>{player.name}</bdi>{player.is_bot && <small>آلي</small>}</strong>
            <bdi>{scoreText(player.round_score_micros)}</bdi>
            <span className="rel-arena-podium-reward"><bdi>{demoDollars(player.earnings_micros)}</bdi> تجريبي</span>
          </div>
        </li>)}
      </ol>
      {result.player && <dl className="rel-arena-stats">
        <div><dt><Coins aria-hidden="true" /> أرباحك التجريبية</dt><dd><bdi>{demoDollars(result.player.earnings_micros)}</bdi></dd>
          {!!result.player.refunded_bounty_micros && <small>استرداد <bdi>{demoDollars(result.player.refunded_bounty_micros)}</bdi></small>}</div>
        <div><dt><Trophy aria-hidden="true" /> ترتيبك</dt><dd>#{result.player.rank}</dd></div>
        <div><dt><Zap aria-hidden="true" /> نقاط الجولة</dt><dd><bdi>{scoreText(result.player.round_score_micros)}</bdi></dd></div>
        <div><dt><ChartNoAxesColumn aria-hidden="true" /> حجم الثعبان</dt><dd>{result.player.segments} جزءاً</dd></div>
        <div><dt><Skull aria-hidden="true" /> الإقصاءات</dt><dd>{result.player.kills}</dd></div>
      </dl>}
      <div className="rel-arena-actions">
        <button type="button" onClick={onHome}>العودة إلى الرئيسية</button>
      </div>
    </section>}
  </section>;
}
