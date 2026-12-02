"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Activity, ArrowDownToLine, ArrowUpFromLine, ChevronLeft, CircleDollarSign,
  Bot, Camera, Check, Clipboard, Clock3, Coins, Crown, Crosshair, Gamepad2,
  Eye, Gift, Home, Magnet, Maximize2, Menu, Minimize2, PackageOpen, Palette,
  Play, Settings2, Share2, ShieldCheck, ShoppingBag, SlidersHorizontal,
  Sparkles, Star, Swords, Ticket, Trophy, Users, Video, Volume2,
  WalletCards, X, Zap,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { apiRequest } from "@/lib/api";
import { createArenaCoin, createSnakeArt, drawArenaBoostTrail, drawArenaPickup, drawArenaSnake } from "@/lib/arena-art";
import { isCrashVibrationEnabled, saveCrashVibration, vibrateOnCrash } from "@/lib/crash-vibration";

type View = "lobby" | "game" | "leaderboard" | "wallet" | "roulette" | "snake" | "referrals" | "settings" | "store" | "vs-plus" | "admin" | "login" | "register";
type SnakeStyle = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars" };
type ArenaStats = {
  kills: number; players: number; value: number; deathCause: "wall" | "snake" | null;
  roundScore: number; stars: number; snkCoins: number; coinDropActive: boolean;
};
type ArenaControls = { magnetUntil: number; speed: boolean; cameraWide: boolean; steering: boolean; steerX: number; steerY: number };
type TagBox = { left: number; top: number; right: number; bottom: number };
type ArenaTagLayout = { width: number; height: number; hudHeight: number; occupied: TagBox[] };

function Link({ href, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return <a {...props} href={href} />;
}

const leaders = [
  { name: "ليث", earnings: 140, kills: 12 }, { name: "نور", earnings: 95, kills: 14 },
  { name: "كريم", earnings: 80, kills: 8 }, { name: "سما", earnings: 55, kills: 9 },
  { name: "آدم", earnings: 40, kills: 4 },
];
const tiers = ["0.01", "0.10", "1.00"] as const;
const defaultSnake: SnakeStyle = { primary: "#a8bb42", secondary: "#ffc65c", pattern: "bands" };
const snakeStyleKey = "snakes-skin";
const primaryTabs = [
  { view: "lobby", href: "/", label: "الرئيسية", icon: Home },
  { view: "leaderboard", href: "/leaderboard", label: "الصدارة", icon: Trophy },
  { view: "store", href: "/store", label: "المتجر", icon: ShoppingBag },
] as const;
const botNames = ["برق", "نمر", "شبح", "صقر", "موج", "لهب", "ورد", "رعد", "نسر", "فهد", "نور", "سيف", "نجم", "قمر", "ذئب", "ريح", "شمس", "لؤلؤ", "شاهين", "كوبرا", "زمرّد", "عنبر", "مرجان", "ياسمين", "رمح", "أطلس", "وادي", "جبل", "بركان"];
const botPalette = [
  ["#acba44", "#fcd487"], ["#e7a03b", "#ffdf88"], ["#588dc5", "#f2d875"],
  ["#d65035", "#eaa759"], ["#b56698", "#ffbd81"], ["#428866", "#e7c660"],
];
const navItems: Array<{ view: View; href: string; label: string; icon: typeof Home }> = [
  { view: "roulette", href: "/roulette", label: "الروليت", icon: Gift },
  { view: "vs-plus", href: "/vs-plus", label: "تحديات VS+", icon: Swords },
  { view: "snake", href: "/snake", label: "تصميم الثعبان", icon: Palette },
  { view: "referrals", href: "/referrals", label: "الإحالات", icon: Users },
  { view: "wallet", href: "/wallet", label: "المحفظة", icon: WalletCards },
  { view: "settings", href: "/settings", label: "الإعدادات", icon: Settings2 },
  { view: "admin", href: "/admin", label: "دخول الإدارة", icon: ShieldCheck },
];

function drawValueTag(
  ctx: CanvasRenderingContext2D, x: number, y: number, value: number, caption: string,
  radius: number, layout: ArenaTagLayout, self = false,
) {
  ctx.save();
  const price = "$" + value.toFixed(2);
  ctx.font = self ? "bold 12px Tahoma, Arial" : "bold 10px Tahoma, Arial";
  const priceWidth = ctx.measureText(price).width;
  const captionWidth = ctx.measureText(caption).width;
  const height = self ? 23 : 17;
  const width = priceWidth + (caption ? captionWidth + 5 : 0) + (self ? 29 : 12);
  const left = Math.max(4, Math.min(layout.width - width - 4, x - width / 2));
  const hudEdge = layout.hudHeight + 4;
  const above = y - radius - height - 5;
  const top = self && above < hudEdge ? Math.max(hudEdge, y + radius + 5) : above;
  const box = { left, top, right: left + width, bottom: top + height };
  if (top < hudEdge || box.bottom > layout.height - 4 || (!self && layout.occupied.some(other =>
    box.left < other.right + 4 && box.right > other.left - 4 &&
    box.top < other.bottom + 3 && box.bottom > other.top - 3))) {
    ctx.restore();
    return false;
  }
  layout.occupied.push(box);
  ctx.beginPath();
  ctx.roundRect(left, top, width, height, height / 2);
  ctx.fillStyle = self ? "#2b1e10f5" : "#181910c9";
  ctx.fill();
  if (self) {
    ctx.strokeStyle = "#ffd273";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#f9cc66";
    const crown = left + 8;
    const base = top + 15;
    ctx.beginPath();
    ctx.moveTo(crown, base - 7);
    ctx.lineTo(crown + 3, base - 4);
    ctx.lineTo(crown + 5, base - 8);
    ctx.lineTo(crown + 8, base - 4);
    ctx.lineTo(crown + 11, base - 7);
    ctx.lineTo(crown + 9, base);
    ctx.lineTo(crown + 2, base);
    ctx.closePath();
    ctx.fill();
  }
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillStyle = self ? "#fff5ce" : "#dfd6bd";
  ctx.fillText(caption, left + (self ? 23 : 5), top + height / 2);
  ctx.fillStyle = "#ffdc86";
  ctx.fillText(price, left + width - priceWidth - 6, top + height / 2);
  ctx.restore();
  return true;
}

function VirtualJoystick({ onSteer, disabled }: { onSteer: (x: number, y: number, active: boolean) => void; disabled: boolean }) {
  const baseRef = useRef<HTMLDivElement>(null); const pointerId = useRef<number | null>(null); const [knob, setKnob] = useState({ x: 0, y: 0 }); const [active, setActive] = useState(false);
  const steer = (clientX: number, clientY: number) => { const rect = baseRef.current?.getBoundingClientRect(); if (!rect) return; const radius = rect.width * .31; const dx = clientX - (rect.left + rect.width / 2); const dy = clientY - (rect.top + rect.height / 2); const distance = Math.hypot(dx, dy); const scale = distance > radius ? radius / distance : 1; const x = dx * scale; const y = dy * scale; setKnob({ x, y }); setActive(true); onSteer(x / radius, y / radius, true); };
  const release = (target?: HTMLDivElement) => { if (target && pointerId.current !== null && target.hasPointerCapture(pointerId.current)) target.releasePointerCapture(pointerId.current); pointerId.current = null; setKnob({ x: 0, y: 0 }); setActive(false); onSteer(0, 0, false); };
  const keyDirection = (key: string) => ({ ArrowUp: [0, -1], w: [0, -1], W: [0, -1], ArrowDown: [0, 1], s: [0, 1], S: [0, 1], ArrowLeft: [-1, 0], a: [-1, 0], A: [-1, 0], ArrowRight: [1, 0], d: [1, 0], D: [1, 0] } as Record<string, [number, number]>)[key];
  return <div className={`virtual-joystick ${active ? "active" : ""} ${disabled ? "disabled" : ""}`} role="group" aria-label="عصا التحكم بالتوجيه" tabIndex={disabled ? -1 : 0}
    onPointerDown={event => { if (disabled) return; event.preventDefault(); pointerId.current = event.pointerId; event.currentTarget.setPointerCapture(event.pointerId); steer(event.clientX, event.clientY); }}
    onPointerMove={event => { if (!disabled && pointerId.current === event.pointerId) steer(event.clientX, event.clientY); }}
    onPointerUp={event => release(event.currentTarget)} onPointerCancel={event => release(event.currentTarget)}
    onKeyDown={event => { const direction = keyDirection(event.key); if (!direction || disabled) return; event.preventDefault(); const radius = baseRef.current?.getBoundingClientRect().width ? baseRef.current.getBoundingClientRect().width * .31 : 36; setKnob({ x: direction[0] * radius, y: direction[1] * radius }); setActive(true); onSteer(direction[0], direction[1], true); }}
    onKeyUp={event => { if (keyDirection(event.key)) release(); }} onBlur={() => release()}>
    <div className="joystick-base" ref={baseRef}><span className="joystick-ring inner" /><span className="joystick-axis horizontal" /><span className="joystick-axis vertical" /><span className="joystick-arrow north" /><span className="joystick-arrow east" /><span className="joystick-arrow south" /><span className="joystick-arrow west" /><span className="joystick-knob" style={{ transform: `translate3d(calc(-50% + ${knob.x}px),calc(-50% + ${knob.y}px),0)` }}><Crosshair /></span></div>
    <small>{active ? "توجيه" : "اسحب للتوجيه"}</small>
  </div>;
}

function Arena({ interactive = false, style, entryValue = .1, onStats, controls, challengeMode = false }: { interactive?: boolean; style?: SnakeStyle; entryValue?: number; onStats?: React.Dispatch<React.SetStateAction<ArenaStats>>; controls?: React.MutableRefObject<ArenaControls>; challengeMode?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fallbackControls = useRef<ArenaControls>({ magnetUntil: 0, speed: false, cameraWide: false, steering: false, steerX: 0, steerY: 0 });
  useEffect(() => {
    const canvas = canvasRef.current; const ctx = canvas?.getContext("2d"); if (!canvas || !ctx) return;
    const worldWidth = 4200; const worldHeight = 2800;
    const fieldFoodCount = 560;
    const controller = controls ?? fallbackControls;
    const touchPointer = window.matchMedia("(pointer: coarse)");
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const hud = canvas.parentElement?.querySelector<HTMLElement>(".arena-head");
    const playerSkin = style ?? defaultSnake;
    const playerArt = createSnakeArt(playerSkin.primary, playerSkin.secondary, playerSkin.pattern);
    const botArt = botPalette.map(([primary, accent], index) => createSnakeArt(primary, accent, index % 3 === 0 ? "bands" : "dots"));
    const rewardArt = challengeMode ? createSnakeArt("#d69b29", "#fff1a2", "stars") : null;
    const coinArt = createArenaCoin();
    const tiles = document.createElement("canvas");
    const tileSize = 32;
    tiles.width = tiles.height = tileSize * 4;
    const tileCtx = tiles.getContext("2d");
    let floor: CanvasPattern | null = null;
    if (tileCtx) {
      const stoneColors = ["#24261c", "#28291e", "#25271e", "#2b2c21", "#22251a"];
      for (let row = 0; row < 4; row++) {
        for (let column = 0; column < 4; column++) {
          const x = column * tileSize;
          const y = row * tileSize;
          tileCtx.fillStyle = "#1a1c14";
          tileCtx.fillRect(x, y, tileSize, tileSize);
          tileCtx.fillStyle = stoneColors[(row * 3 + column + (row + column) % 2) % stoneColors.length];
          tileCtx.fillRect(x + 1, y + 1, tileSize - 2, tileSize - 2);
          tileCtx.fillStyle = "#f7d9860a";
          tileCtx.fillRect(x + 2, y + 2, tileSize - 4, 1);
          tileCtx.fillRect(x + 2, y + 2, 1, tileSize - 4);
        }
      }
      floor = ctx.createPattern(tiles, "repeat");
    }
    let frame = 0; let animation = 0; let kills = 0; let bodyLimit = 54; let roundScore = 0; let collectedStars = 0; let snkCoins = 0; let lastReport = ""; let coinBatchSpawned = false;
    let deathCause: ArenaStats["deathCause"] = null;
    const player = { x: worldWidth / 2, y: worldHeight / 2, angle: 0, body: [] as Array<[number, number]>, initialized: false };
    const camera = { x: 0, y: 0, viewW: 0, viewH: 0 };
    const starPellets: Array<{ x: number; y: number; color: string; size: number; value: number }> = [];
    const goldCoins: Array<{ x: number; y: number; expiresAt: number }> = [];
    const pickups: Array<{ x: number; y: number; color: string; startedAt: number }> = [];
    const pickupDuration = 340;
    const foodColors = ["#ffc45a", "#ffda6a", "#ee9430", "#94d3aa", "#79a9ba"];
    const consumedFieldPellets = new Set<number>();
    const bots = botNames.map((name, index) => ({
      name, x: 0, y: 0, angle: (index * 1.87) % (Math.PI * 2), speed: 1.1 + (index % 5) * .11,
      turn: .0034 + (index % 4) * .0012, body: [] as Array<[number, number]>, initialized: false, alive: true,
      bodyLimit: 28 + index % 16, value: .05 + (index % 5) * .05, roundScore: (index % 4) * .005,
    }));
    const reportStats = () => {
      const players = bots.filter(bot => bot.alive).length + (deathCause ? 0 : 1);
      const value = entryValue + roundScore;
      const coinDropActive = coinBatchSpawned && goldCoins.length > 0;
      const key = `${kills}:${value}:${deathCause}:${players}:${collectedStars}:${snkCoins}:${coinDropActive}`;
      if (key === lastReport) return;
      lastReport = key;
      onStats?.({ kills, players, value, deathCause, roundScore, stars: collectedStars, snkCoins, coinDropActive });
    };
    const markPickup = (x: number, y: number, color: string, startedAt: number) => {
      if (reducedMotion.matches) return;
      if (pickups.length >= 12) pickups.shift();
      pickups.push({ x, y, color, startedAt });
    };
    const dropBot = (botIndex: number) => { const bot = bots[botIndex]; if (!bot.alive) return; bot.alive = false; const colors = botPalette[botIndex % botPalette.length]; const totalValue = bot.value + bot.roundScore; const valuePerStar = totalValue / 8; for (let starIndex = 0; starIndex < 8; starIndex++) { const segment = bot.body[Math.min(bot.body.length - 1, Math.floor((starIndex / 8) * bot.body.length))] ?? [bot.x, bot.y]; starPellets.push({ x: segment[0] + ((starIndex * 7) % 13 - 6), y: segment[1] + ((starIndex * 11) % 13 - 6), color: colors[0], size: 8, value: valuePerStar }); } };
    const draw = (now: number) => {
      const rect = canvas.getBoundingClientRect(); const dpr = Math.min(window.devicePixelRatio || 1, 2); const w = rect.width; const h = rect.height;
      if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) { canvas.width = Math.floor(w * dpr); canvas.height = Math.floor(h * dpr); }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = "#181910";
      ctx.fillRect(0, 0, w, h);
      if (interactive) {
        const compact = touchPointer.matches || w <= 560 || h <= 440;
        const normalZoom = compact ? .8 : 1.16;
        const wideZoom = compact ? .58 : .8;
        const zoom = Math.max(controller.current.cameraWide ? wideZoom : normalZoom, w / worldWidth, h / worldHeight);
        const viewW = w / zoom;
        const viewH = h / zoom;
        bots.forEach((bot, index) => {
          if (!bot.alive) return;
          if (!bot.initialized) {
            const columns = 7; const column = index % columns; const row = Math.floor(index / columns);
            bot.x = worldWidth / 2 + (column - 3) * 155 + ((index * 7) % 31 - 15); bot.y = worldHeight / 2 + (row - 2) * 125 + ((index * 11) % 29 - 14);
            const startDx = bot.x - worldWidth / 2; const startDy = bot.y - worldHeight / 2; const startDistance = Math.hypot(startDx, startDy); if (startDistance < 280) { const startAngle = startDistance < 1 ? index * .7 : Math.atan2(startDy, startDx); bot.x = worldWidth / 2 + Math.cos(startAngle) * 292; bot.y = worldHeight / 2 + Math.sin(startAngle) * 292; }
            if (index === 17) { bot.x = worldWidth / 2 + 25; bot.y = worldHeight / 2 - 70; bot.angle = Math.PI / 2; }
            const initialLength = bot.bodyLimit; for (let segment = initialLength; segment >= 0; segment--) bot.body.push([bot.x - Math.cos(bot.angle) * segment * 4.5, bot.y - Math.sin(bot.angle) * segment * 4.5]);
            bot.initialized = true;
          }
          bot.angle += Math.sin(frame / (70 + index % 9) + index * .74) * bot.turn;
          if (frame > 600 && (index === 5 || index === 21) && player.body.length > 24 && !deathCause) { const targetSegment = player.body[Math.max(0, player.body.length - 24 - index % 11)]; const trailAngle = Math.atan2(targetSegment[1] - bot.y, targetSegment[0] - bot.x); const trailDiff = ((trailAngle - bot.angle + Math.PI * 3) % (Math.PI * 2)) - Math.PI; bot.angle += Math.max(-.01, Math.min(.01, trailDiff)); }
          const margin = 42; if (bot.x < margin || bot.x > worldWidth - margin) bot.angle = Math.PI - bot.angle; if (bot.y < margin || bot.y > worldHeight - margin) bot.angle = -bot.angle;
          bot.x = Math.max(margin, Math.min(worldWidth - margin, bot.x + Math.cos(bot.angle) * bot.speed)); bot.y = Math.max(margin, Math.min(worldHeight - margin, bot.y + Math.sin(bot.angle) * bot.speed));
          bot.body.push([bot.x, bot.y]); if (bot.body.length > bot.bodyLimit) bot.body.shift();
        });
        if (!player.initialized) { for (let segment = bodyLimit; segment >= 0; segment--) player.body.push([player.x - segment * 4.7, player.y]); player.initialized = true; reportStats(); }
        if (camera.viewW !== viewW || camera.viewH !== viewH) {
          const centerX = camera.viewW ? camera.x + camera.viewW / 2 : player.x;
          const centerY = camera.viewH ? camera.y + camera.viewH / 2 : player.y;
          camera.x = Math.max(0, Math.min(worldWidth - viewW, centerX - viewW / 2));
          camera.y = Math.max(0, Math.min(worldHeight - viewH, centerY - viewH / 2));
          camera.viewW = viewW;
          camera.viewH = viewH;
        }
        if (!deathCause) { if (controller.current.steering && Math.hypot(controller.current.steerX, controller.current.steerY) > .12) { const wanted = Math.atan2(controller.current.steerY, controller.current.steerX); const diff = ((wanted - player.angle + Math.PI * 3) % (Math.PI * 2)) - Math.PI; player.angle += Math.max(-.062, Math.min(.062, diff)); } const playerSpeed = controller.current.speed ? 4.28 : 2.6; player.x += Math.cos(player.angle) * playerSpeed; player.y += Math.sin(player.angle) * playerSpeed; player.body.push([player.x, player.y]); if (player.body.length > bodyLimit) player.body.shift(); }

        if (frame > 45) bots.forEach((bot, index) => {
          if (!bot.alive || !bot.initialized) return;
          const playerWidth = 28 + Math.min(kills * 3, 14); const botWidth = 18 + index % 5; const playerTrail = player.body.slice(0, Math.max(0, player.body.length - 11));
          const hitPlayerBody = !deathCause && (index === 17 || frame > 600) && playerTrail.some((segment, segmentIndex) => segmentIndex % 2 === 0 && Math.hypot(bot.x - segment[0], bot.y - segment[1]) < (playerWidth + botWidth) * .48);
          if (hitPlayerBody) { dropBot(index); kills += 1; reportStats(); return; }
          const ownerIndex = frame > 1800 && index % 13 === 0 ? bots.findIndex((other, otherIndex) => otherIndex !== index && other.alive && other.body.slice(0, Math.max(0, other.body.length - 9)).some((segment, segmentIndex) => segmentIndex % 2 === 0 && Math.hypot(bot.x - segment[0], bot.y - segment[1]) < (botWidth + 18 + otherIndex % 5) * .46)) : -1;
          if (ownerIndex >= 0) { dropBot(index); bots[ownerIndex].bodyLimit = Math.min(70, bots[ownerIndex].bodyLimit + 5); reportStats(); }
        });
        if (!deathCause && frame > 1200) {
          const playerWidth = 28 + Math.min(collectedStars * .6, 14);
          const hitWall = player.x < 34 || player.x > worldWidth - 34 || player.y < 34 || player.y > worldHeight - 34;
          const crashedIntoBot = !hitWall && bots.some((bot, index) => bot.alive &&
            bot.body.slice(0, Math.max(0, bot.body.length - 9)).some((segment, segmentIndex) =>
              segmentIndex % 2 === 0 && Math.hypot(player.x - segment[0], player.y - segment[1]) < (playerWidth + 18 + index % 5) * .46));
          if (hitWall || crashedIntoBot) {
            deathCause = hitWall ? "wall" : "snake";
            controller.current.speed = false;
            roundScore = 0;
            reportStats();
            vibrateOnCrash();
          }
        }
        if (!deathCause) {
          const magnetActive = controller.current.magnetUntil > Date.now();
          for (let i = starPellets.length - 1; i >= 0; i--) {
            const pellet = starPellets[i];
            const distance = Math.hypot(player.x - pellet.x, player.y - pellet.y);
            if (magnetActive && distance < 260) {
              pellet.x += (player.x - pellet.x) * .055;
              pellet.y += (player.y - pellet.y) * .055;
            }
            if (distance >= (magnetActive ? 48 : 30)) continue;
            starPellets.splice(i, 1);
            markPickup(pellet.x, pellet.y, "#fff09b", now);
            collectedStars += 1;
            roundScore = Math.round((roundScore + pellet.value) * 1000) / 1000;
            bodyLimit = Math.min(180, bodyLimit + 2);
            reportStats();
          }
          for (let i = goldCoins.length - 1; i >= 0; i--) {
            const coin = goldCoins[i];
            if (frame >= coin.expiresAt) {
              goldCoins.splice(i, 1);
              reportStats();
              continue;
            }
            if (Math.hypot(player.x - coin.x, player.y - coin.y) >= 34) continue;
            goldCoins.splice(i, 1);
            markPickup(coin.x, coin.y, "#ffcb62", now);
            snkCoins += 1;
            reportStats();
          }
          for (let i = 0; i < fieldFoodCount; i++) {
            if (consumedFieldPellets.has(i)) continue;
            const x = 80 + ((i * 197 + 31) % (worldWidth - 160));
            const y = 80 + ((i * 139 + 53) % (worldHeight - 160));
            if (Math.hypot(player.x - x, player.y - y) >= 23) continue;
            consumedFieldPellets.add(i);
            markPickup(x, y, foodColors[i % foodColors.length], now);
            roundScore = Math.round((roundScore + .001) * 1000) / 1000;
            bodyLimit = Math.min(180, bodyLimit + 1);
            reportStats();
          }
        }
        if (!coinBatchSpawned && frame > 90) { coinBatchSpawned = true; for (let coinIndex = 0; coinIndex < 30; coinIndex++) { const angle = coinIndex * 2.399; const radius = 140 + (coinIndex % 6) * 70; goldCoins.push({ x: player.x + Math.cos(angle) * radius, y: player.y + Math.sin(angle) * radius, expiresAt: frame + 1800 }); } reportStats(); }

        const edgeX = Math.min(220, w * .3); const edgeY = Math.min(175, h * .28); const nextScreenX = player.x - camera.x; const nextScreenY = player.y - camera.y; let desiredX = camera.x; let desiredY = camera.y;
        if (nextScreenX * zoom < edgeX) desiredX = player.x - edgeX / zoom; else if (nextScreenX * zoom > w - edgeX) desiredX = player.x - (w - edgeX) / zoom;
        if (nextScreenY * zoom < edgeY) desiredY = player.y - edgeY / zoom; else if (nextScreenY * zoom > h - edgeY) desiredY = player.y - (h - edgeY) / zoom;
        desiredX = Math.max(0, Math.min(Math.max(0, worldWidth - viewW), desiredX)); desiredY = Math.max(0, Math.min(Math.max(0, worldHeight - viewH), desiredY)); camera.x += (desiredX - camera.x) * .09; camera.y += (desiredY - camera.y) * .09;

        ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, -camera.x * dpr * zoom, -camera.y * dpr * zoom);
        ctx.fillStyle = floor ?? "#24271b";
        ctx.fillRect(camera.x, camera.y, viewW, viewH);
        for (let i = 0; i < fieldFoodCount; i++) { if (consumedFieldPellets.has(i)) continue; const px = 80 + ((i * 197 + 31) % (worldWidth - 160)); const py = 80 + ((i * 139 + 53) % (worldHeight - 160)); if (px < camera.x - 14 || px > camera.x + viewW + 14 || py < camera.y - 14 || py > camera.y + viewH + 14) continue; const color = foodColors[i % foodColors.length]; ctx.shadowColor = color; ctx.shadowBlur = 11; ctx.beginPath(); ctx.fillStyle = color; ctx.arc(px, py, 3.2 + i % 4 * .72, 0, Math.PI * 2); ctx.fill(); ctx.shadowBlur = 0; }
        starPellets.forEach(pellet => { if (pellet.x < camera.x - 15 || pellet.x > camera.x + viewW + 15 || pellet.y < camera.y - 15 || pellet.y > camera.y + viewH + 15) return; ctx.save(); ctx.translate(pellet.x, pellet.y); ctx.rotate(frame / 28); ctx.shadowColor = "#ffe66f"; ctx.shadowBlur = 18; ctx.fillStyle = "#ffe66f"; ctx.beginPath(); for (let point = 0; point < 10; point++) { const radius = point % 2 ? pellet.size * .46 : pellet.size; const angle = -Math.PI / 2 + point * Math.PI / 5; const x = Math.cos(angle) * radius; const y = Math.sin(angle) * radius; if (point) ctx.lineTo(x, y); else ctx.moveTo(x, y); } ctx.closePath(); ctx.fill(); ctx.restore(); });
        goldCoins.forEach(coin => {
          if (coin.x < camera.x - 24 || coin.x > camera.x + viewW + 24 || coin.y < camera.y - 24 || coin.y > camera.y + viewH + 24) return;
          ctx.drawImage(coinArt, coin.x - 23, coin.y - 23, 46, 46);
        });
        for (let i = pickups.length - 1; i >= 0; i--) {
          const pickup = pickups[i];
          const progress = (now - pickup.startedAt) / pickupDuration;
          if (progress >= 1) pickups.splice(i, 1);
          else if (!reducedMotion.matches) drawArenaPickup(ctx, pickup.x, pickup.y, pickup.color, progress);
        }
        ctx.strokeStyle = "#513618";
        ctx.lineWidth = 21;
        ctx.strokeRect(12, 12, worldWidth - 24, worldHeight - 24);
        ctx.strokeStyle = "#bc9048";
        ctx.lineWidth = 4;
        ctx.strokeRect(22, 22, worldWidth - 44, worldHeight - 44);

        const isVisible = (x: number, y: number, margin: number) =>
          x >= camera.x - margin && x <= camera.x + viewW + margin &&
          y >= camera.y - margin && y <= camera.y + viewH + margin;
        for (let index = 0; index < bots.length; index++) {
          const bot = bots[index];
          if (bot.alive && isVisible(bot.x, bot.y, 180)) {
            drawArenaSnake(ctx, bot.body, botArt[index % botArt.length], 18 + index % 5);
          }
        }
        const rewardX = worldWidth / 2 + Math.cos(frame / 150) * 470;
        const rewardY = worldHeight / 2 + Math.sin(frame / 110) * 310;
        if (rewardArt && isVisible(rewardX, rewardY, 130)) {
          const rewardPoints: Array<[number, number]> = [];
          for (let i = 18; i >= 0; i--) {
            rewardPoints.push([rewardX - i * 5, rewardY + Math.sin(frame / 24 - i * .45) * 22]);
          }
          drawArenaSnake(ctx, rewardPoints, rewardArt, 18);
        }

        const playerWidth = 28 + Math.min(collectedStars * .6, 14);
        if (!deathCause) {
          if (controller.current.speed) {
            drawArenaBoostTrail(ctx, player.body, reducedMotion.matches ? 0 : frame, playerWidth);
          }
          drawArenaSnake(ctx, player.body, playerArt, playerWidth, true);
        }

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const tagLayout: ArenaTagLayout = { width: w, height: h, hudHeight: hud?.offsetHeight ?? 56, occupied: [] };
        const tag = (x: number, y: number, value: number, caption: string, width: number, self = false) =>
          drawValueTag(ctx, (x - camera.x) * zoom, (y - camera.y) * zoom, value, caption, width * .7 * zoom, tagLayout, self);
        if (!deathCause) tag(player.x, player.y, entryValue + roundScore, "أنت", playerWidth, true);
        if (rewardArt && isVisible(rewardX, rewardY, 0)) tag(rewardX, rewardY, 200, "جائزة VS+", 18);
        const nearbyRange = Math.min(230, Math.min(w, h) * .53);
        const candidates = bots.flatMap((bot, index) => bot.alive && isVisible(bot.x, bot.y, 0)
          ? [{ bot, index, distance: Math.hypot(bot.x - player.x, bot.y - player.y) * zoom }]
          : []);
        candidates.sort((a, b) => a.distance - b.distance);
        for (const { bot, index, distance } of candidates) {
          const value = bot.value + bot.roundScore;
          const width = 18 + index % 5;
          if (distance < nearbyRange && tag(bot.x, bot.y, value, "BOT " + (index + 1), width)) continue;
          tag(bot.x, bot.y, value, "", width);
        }
      }
      frame++; animation = requestAnimationFrame(draw);
    };
    draw(performance.now()); return () => cancelAnimationFrame(animation);
  }, [challengeMode, controls, entryValue, interactive, onStats, style]);
  return <canvas ref={canvasRef} className="arena-canvas" aria-label={interactive ? "حلبة سنيكس كبيرة بعصا تحكم" : "معاينة حلبة سنيكس"} />;
}

function BalanceLink({ balance }: { balance: number }) {
  return <Link href="/wallet" className="arcade-balance">
    <Coins aria-hidden="true" />
    <span><bdi>{"$" + (balance / 100).toFixed(2)}</bdi><small>رصيد تجريبي</small></span>
    <span className="balance-plus" aria-hidden="true">+</span>
  </Link>;
}

function Header({ active, balance }: { active: View; balance: number }) {
  return <header className="arcade-header">
    <BalanceLink balance={balance} />
    {active !== "lobby" && <Link href="/" className="arcade-wordmark">SNAKES</Link>}
    <Link href={active === "lobby" ? "/settings" : "/"} className="arcade-icon-button"
      aria-label={active === "lobby" ? "الإعدادات" : "الرئيسية"}>
      {active === "lobby" ? <Settings2 /> : <Home />}
    </Link>
  </header>;
}

function BottomNav({ active }: { active: View }) {
  return <div className="arcade-nav-wrap">
    <nav className="arcade-nav" aria-label="التنقل الرئيسي">
      {primaryTabs.map(item => <Link key={item.view} href={item.href} aria-current={active === item.view ? "page" : undefined}>
        <item.icon aria-hidden="true" /><span>{item.label}</span>
      </Link>)}
      <details className="arcade-more">
        <summary><Menu aria-hidden="true" /><span>المزيد</span></summary>
        <div className="arcade-more-menu">
          {navItems.map(item => <Link key={item.view} href={item.href} aria-current={active === item.view ? "page" : undefined}>
            <item.icon aria-hidden="true" />{item.label}
          </Link>)}
        </div>
      </details>
    </nav>
  </div>;
}

function Lobby() {
  const router = useRouter();
  const [tier, setTier] = useState<(typeof tiers)[number]>(tiers[0]);
  useEffect(() => { const doc = document as Document & { modelContext?: { registerTool: (tool: unknown, options?: unknown) => void } }; if (!doc.modelContext?.registerTool) return; const c = new AbortController(); void doc.modelContext.registerTool({ name: "start_demo_round", title: "ابدأ جولة تجريبية", description: "يفتح حلبة سنيكس التجريبية بالفئة المحددة.", inputSchema: { type: "object", properties: { tier: { type: "string", enum: ["0.01", "0.10", "1.00"] } }, required: ["tier"], additionalProperties: false }, annotations: { readOnlyHint: false, untrustedContentHint: false }, execute(input: unknown) { const selected = (input as { tier: string }).tier; router.push(`/game?tier=${selected}`); return { status: "opening", tier: selected }; } }, { signal: c.signal }); return () => c.abort(); }, [router]);
  return <section className="arcade-lobby" aria-label="ابدأ اللعب">
    <div className="arcade-lobby-art">
      <Crown aria-hidden="true" />
      <h1 className="arcade-wordmark">SNAKES</h1>
    </div>
    <div className="arcade-lobby-actions">
      <Link href={`/game?tier=${tier}`} className="arcade-cta">
        <Play aria-hidden="true" />
        <span>العب الآن<small>جولة واحدة · 30 مشاركاً</small></span>
      </Link>
      <fieldset className="arcade-tiers">
        <legend>اختر فئة الجولة</legend>
        <div>
          {tiers.map((amount, index) => <label key={amount}>
            <input type="radio" name="tier" value={amount} checked={tier === amount} onChange={() => setTier(amount)} />
            <span><bdi>{"$" + amount}</bdi><small>الفئة {index + 1}</small></span>
          </label>)}
        </div>
      </fieldset>
      <p className="arcade-demo">رصيد تجريبي — بلا قيمة نقدية</p>
    </div>
  </section>;
}

function GameView({ style }: { style: SnakeStyle }) {
  const searchParams = useSearchParams(); const selectedTier = Number(searchParams.get("tier") ?? ".10"); const tierValue = [.01, .1, 1].includes(selectedTier) ? selectedTier : .1; const challengeMode = searchParams.get("mode") === "vs";
  const [seconds, setSeconds] = useState(300);
  const [queued, setQueued] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [arenaStats, setArenaStats] = useState<ArenaStats>({
    kills: 0, players: 30, value: tierValue, deathCause: null,
    roundScore: 0, stars: 0, snkCoins: 0, coinDropActive: false,
  });
  const arenaDead = arenaStats.deathCause !== null;
  const arenaRef = useRef<HTMLDivElement>(null);
  const nativeFullscreen = useRef(false);
  const controlsRef = useRef<ArenaControls>({ magnetUntil: 0, speed: false, cameraWide: false, steering: false, steerX: 0, steerY: 0 });
  const [inventory, setInventory] = useState({ magnet: 2, speed: 3, camera: 1 });
  const [activePowers, setActivePowers] = useState({ magnet: false, speed: false, camera: false });
  const speedInventoryRef = useRef(inventory.speed); const playerDeadRef = useRef(arenaDead);
  useEffect(() => { speedInventoryRef.current = inventory.speed; playerDeadRef.current = arenaDead; }, [arenaDead, inventory.speed]);
  useEffect(() => { const queue = window.setTimeout(() => setQueued(false), 1200); return () => clearTimeout(queue); }, []);
  useEffect(() => { if (queued) return; const timer = window.setInterval(() => setSeconds(s => Math.max(0, s - 1)), 1000); return () => clearInterval(timer); }, [queued]);
  useEffect(() => { const sync = () => { const active = document.fullscreenElement === arenaRef.current; if (active) { nativeFullscreen.current = true; setExpanded(true); } else if (nativeFullscreen.current) { nativeFullscreen.current = false; setExpanded(false); } }; document.addEventListener("fullscreenchange", sync); return () => document.removeEventListener("fullscreenchange", sync); }, []);
  const toggleFullscreen = async () => {
    if (expanded) { if (document.fullscreenElement === arenaRef.current) await document.exitFullscreen(); nativeFullscreen.current = false; setExpanded(false); return; }
    setExpanded(true);
    try { await arenaRef.current?.requestFullscreen(); nativeFullscreen.current = document.fullscreenElement === arenaRef.current; } catch { nativeFullscreen.current = false; }
  };
  const activateMagnet = () => { if (!inventory.magnet || activePowers.magnet || arenaDead) return; const magnetUntil = Date.now() + 8000; controlsRef.current.magnetUntil = magnetUntil; setInventory(current => ({ ...current, magnet: current.magnet - 1 })); setActivePowers(current => ({ ...current, magnet: true })); window.setTimeout(() => { if (controlsRef.current.magnetUntil === magnetUntil) setActivePowers(current => ({ ...current, magnet: false })); }, 8000); };
  const engageSpeed = useCallback(() => { if (controlsRef.current.speed || !speedInventoryRef.current || playerDeadRef.current) return; controlsRef.current.speed = true; speedInventoryRef.current -= 1; setInventory(current => ({ ...current, speed: Math.max(0, current.speed - 1) })); setActivePowers(current => ({ ...current, speed: true })); }, []);
  const releaseSpeed = useCallback(() => { controlsRef.current.speed = false; setActivePowers(current => ({ ...current, speed: false })); }, []);
  const startSpeed = (event: React.PointerEvent<HTMLButtonElement>) => { event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); engageSpeed(); };
  const stopSpeed = (event: React.PointerEvent<HTMLButtonElement>) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); releaseSpeed(); };
  const toggleCamera = () => { if (!activePowers.camera && !inventory.camera) return; if (!activePowers.camera) setInventory(current => ({ ...current, camera: current.camera - 1 })); const next = !activePowers.camera; controlsRef.current.cameraWide = next; setActivePowers(current => ({ ...current, camera: next })); };
  const steerSnake = useCallback((x: number, y: number, active: boolean) => { controlsRef.current.steerX = x; controlsRef.current.steerY = y; controlsRef.current.steering = active; }, []);
  useEffect(() => {
    const heldArrows = new Set<string>();
    const directions: Record<string, [number, number]> = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] };
    const isTyping = (target: EventTarget | null) => target instanceof HTMLElement && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
    const updateSteering = () => { let x = 0; let y = 0; heldArrows.forEach(key => { x += directions[key][0]; y += directions[key][1]; }); const length = Math.hypot(x, y); steerSnake(length ? x / length : 0, length ? y / length : 0, length > 0); };
    const keyDown = (event: KeyboardEvent) => { if (isTyping(event.target)) return; if (directions[event.key]) { event.preventDefault(); heldArrows.add(event.key); updateSteering(); } if (event.code === "Space") { event.preventDefault(); if (!event.repeat) engageSpeed(); } };
    const keyUp = (event: KeyboardEvent) => { if (directions[event.key]) { event.preventDefault(); heldArrows.delete(event.key); updateSteering(); } if (event.code === "Space") { event.preventDefault(); releaseSpeed(); } };
    const releaseControls = () => { heldArrows.clear(); steerSnake(0, 0, false); releaseSpeed(); };
    window.addEventListener("keydown", keyDown); window.addEventListener("keyup", keyUp); window.addEventListener("blur", releaseControls);
    return () => { window.removeEventListener("keydown", keyDown); window.removeEventListener("keyup", keyUp); window.removeEventListener("blur", releaseControls); };
  }, [engageSpeed, releaseSpeed, steerSnake]);
  const time = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  return <section className="play-experience"><div className="game-stage">
    <div className="match-commandbar">
      <Link href="/" className="arcade-icon-button" aria-label="مغادرة الجولة"><Home /></Link>
      <button className="fullscreen-button" onClick={() => void toggleFullscreen()} aria-label={expanded ? "الخروج من ملء الشاشة" : "ملء الشاشة"}>
        {expanded ? <Minimize2 /> : <Maximize2 />}<span>{expanded ? "تصغير" : "ملء الشاشة"}</span>
      </button>
    </div>
    <div className={`arena-card live-game ${expanded ? "is-expanded" : ""}`} ref={arenaRef}>
      <div className="arena-head">
        <div className="arcade-round-timer">
          <strong><bdi>{time}</bdi></strong>
          <div className="arena-round-counts">
            <span title="المشاركون"><Bot aria-hidden="true" /><span className="sr-only">المشاركون </span><bdi>{arenaStats.players}/30</bdi></span>
            <span title="الإقصاءات"><Crosshair aria-hidden="true" /><span className="sr-only">الإقصاءات </span><bdi>{arenaStats.kills}</bdi></span>
          </div>
        </div>
        <div className="arena-round-score">
          <span>نقاط الجولة</span>
          <strong><bdi>{arenaStats.roundScore.toFixed(3)} SNK</bdi></strong>
          <small title="قيمة الثعبان"><span className="sr-only">قيمة الثعبان </span><bdi>{"$" + arenaStats.value.toFixed(3)}</bdi></small>
        </div>
        <div className="arena-pickups" role="group" aria-label="المقتنيات">
          <span title="النجوم"><Star aria-hidden="true" /><span className="sr-only">النجوم </span><bdi>{arenaStats.stars}</bdi></span>
          <span title="عملات SNK"><Coins aria-hidden="true" /><span className="sr-only">عملات SNK </span><bdi>{arenaStats.snkCoins}</bdi></span>
        </div>
      </div>
      <Arena interactive style={style} entryValue={tierValue} onStats={setArenaStats} controls={controlsRef} challengeMode={challengeMode} />
      {expanded && <button className="arena-exit-fullscreen" onClick={() => void toggleFullscreen()} aria-label="الخروج من ملء الشاشة"><Minimize2 /><span>تصغير</span></button>}
      {arenaStats.coinDropActive && <div className="coin-alert"><Coins /><div><b>هطول عملات SNK</b><span>30 عملة • تختفي خلال 30 ثانية</span></div></div>}
      <VirtualJoystick onSteer={steerSnake} disabled={queued || arenaDead} />
      <div className="power-dock" aria-label="مزايا الجولة">
        <button className={activePowers.magnet ? "active" : ""} disabled={!inventory.magnet || arenaDead} onClick={activateMagnet}>
          <Magnet /><span>المغناطيس</span><b>{activePowers.magnet ? "8ث" : inventory.magnet}</b>
        </button>
        <button className={activePowers.speed && !arenaDead ? "active speed-active" : ""}
          disabled={(!inventory.speed && !activePowers.speed) || arenaDead}
          onPointerDown={startSpeed} onPointerUp={stopSpeed} onPointerCancel={stopSpeed}
          onLostPointerCapture={releaseSpeed} onBlur={releaseSpeed}
          onKeyDown={event => { if (event.key === " " || event.key === "Enter") { event.preventDefault(); engageSpeed(); } }}
          onKeyUp={event => { if (event.key === " " || event.key === "Enter") releaseSpeed(); }}>
          <Zap /><span>{activePowers.speed && !arenaDead ? "تسارع نشط" : "اضغط مطولاً"}</span><b>{activePowers.speed && !arenaDead ? "×1.65" : inventory.speed}</b>
        </button>
        <button className={activePowers.camera ? "active" : ""} disabled={!activePowers.camera && !inventory.camera} onClick={toggleCamera}>
          <Camera /><span>كاميرا واسعة</span><b>{activePowers.camera ? "ON" : inventory.camera}</b>
        </button>
      </div>
      <div className="control-tip"><span className="control-orbit"><Crosshair /></span><span><b>الكمبيوتر</b> الأسهم للتوجيه • اضغط مطولاً على Space للتسارع</span></div>

      {queued && <div className="queue-cover"><div className="spinner-ring" /><h1>اكتملت الغرفة</h1><p>أنت و29 لاعباً آلياً — تبدأ الجولة الآن</p></div>}
      {!queued && arenaDead && <div className="queue-cover death-cover">
        <Crosshair aria-hidden="true" />
        <div role="status">
          <h1>تم إقصاؤك</h1>
          <p className="arena-death-reason">{arenaStats.deathCause === "wall" ? "اصطدمت بجدار الحلبة." : "اصطدمت بجسم ثعبان آخر."}</p>
          <p>لم تُحفظ نقاط هذه الجولة.</p>
        </div>
        <button type="button" onClick={() => window.location.reload()}>العب من جديد</button>
      </div>}
    </div>
    <div className="match-footer"><span><ShieldCheck /> جولة تدريبية مع لاعبين آليين · عالم 4200 × 2800</span><span className="demo-pill">رصيد تجريبي — بلا قيمة نقدية</span><Link href="/">مغادرة الجولة</Link></div>
  </div></section>;
}

function WalletView({ balance, setBalance }: { balance: number; setBalance: React.Dispatch<React.SetStateAction<number>> }) {
  const [notice, setNotice] = useState(""); const deposit = async (method: string) => { setNotice("جارٍ تسجيل الإيداع التجريبي…"); try { await apiRequest("/api/deposits/demo", { method: "POST", body: JSON.stringify({ amount_cents: 1000, method }) }); } catch {} setBalance(current => current + 1000); setNotice("تمت إضافة $10.00 وفتح جميع الفئات."); };
  return <Page title="المحفظة" subtitle="إدارة الرصيد التجريبي وطلبات السحب"><div className="wallet-hero"><div><span>الرصيد المتاح</span><strong><bdi>${(balance / 100).toFixed(2)}</bdi></strong><small>بلا قيمة نقدية</small></div><CircleDollarSign /></div><div className="stats-grid wallet-inventory"><Stat icon={Sparkles} value="SNK 1.275" label="إجمالي النقاط المحفوظة" /><Stat icon={Coins} value="SNK 0.09" label="خانة العملات الذهبية" /><Stat icon={PackageOpen} value="6" label="مزايا في المخزون" /></div>{notice && <div className="success-note">{notice}</div>}<div className="two-columns"><section className="paper-card content-card"><div className="section-heading"><span>إيداع تجريبي</span><ArrowDownToLine /></div><p>الحد الأدنى <bdi>$10.00</bdi>. اختر وسيلة لمحاكاة عملية ناجحة.</p><div className="payment-grid"><button onClick={() => deposit("shamcash")}><b>ShamCash</b><span>فوري — تجريبي</span></button><button onClick={() => deposit("coinpayments")}><b>CoinPayments</b><span>عملات رقمية — تجريبي</span></button><button onClick={() => deposit("agent")}><b>تحويل عبر وكيل</b><span>مراجعة الإدارة</span></button></div></section><section className="paper-card content-card"><div className="section-heading"><span>طلب سحب</span><ArrowUpFromLine /></div><Label htmlFor="withdraw">المبلغ بالدولار</Label><Input id="withdraw" type="number" min="5" placeholder="5.00" className="ltr-input" /><Button className="wide-button" onClick={() => setNotice("تم إرسال طلب السحب التجريبي للمراجعة.")}>إرسال الطلب</Button><p className="microcopy">الحد الأدنى $5.00 — لا يتم إرسال أموال حقيقية.</p></section></div><Ledger /></Page>;
}
function Ledger() { return <section className="paper-card content-card ledger"><div className="section-heading"><span>آخر الحركات</span><Activity /></div>{[["مكافأة تسجيل", "+ 3 تذاكر", "اليوم"], ["ربح إقصاء", "+ $0.01", "قبل 12 دقيقة"], ["دخول جولة", "− تذكرة", "قبل 14 دقيقة"]].map(row => <div className="ledger-row" key={row[0]}><div><b>{row[0]}</b><span>{row[2]}</span></div><strong>{row[1]}</strong></div>)}</section>; }

const wheelPrizes = [
  { label: "$0.01 رصيد", icon: Coins }, { label: "تذكرة $0.01", icon: Ticket },
  { label: "$0.05 رصيد", icon: Star }, { label: "تذكرة $0.10", icon: Zap },
  { label: "قسيمة متجر", icon: Gift }, { label: "تذكرة $1.00", icon: Crown },
];

function RouletteView() {
  const [spins, setSpins] = useState(3);
  const [angle, setAngle] = useState(0);
  const [result, setResult] = useState("");
  const [busy, setBusy] = useState(false);
  const spin = async () => {
    if (!spins || busy) return;
    setBusy(true);
    setResult("");
    const index = Math.floor(Math.random() * 3);
    try {
      await apiRequest("/api/roulette/spin", { method: "POST" });
    } catch {
      // Keep the practice wheel available when the account API is unavailable.
    }
    setAngle(current => {
      const stop = (360 - (index * 60 + 30)) % 360;
      return current + 1440 + (stop - current % 360 + 360) % 360;
    });
    setSpins(current => current - 1);
    window.setTimeout(() => {
      setResult(`ربحت ${wheelPrizes[index].label}`);
      setBusy(false);
    }, 1650);
  };
  return <Page title="روليت المكافآت">
    <section className="arcade-roulette">
      <div className="arcade-wheel" dir="ltr" aria-hidden="true">
        <div className="arcade-wheel-pointer" />
        <div className="arcade-wheel-face" style={{ transform: `rotate(${angle}deg)` }}>
          {wheelPrizes.map(({ icon: Icon, label }, index) =>
            <div className="arcade-wheel-prize" style={{ "--slice": `${index * 60 + 30}deg` } as React.CSSProperties} key={label}>
              <Icon />
            </div>
          )}
        </div>
        <div className="arcade-wheel-hub"><Star /></div>
      </div>
      <div className="arcade-spin-actions">
        <button type="button" className="arcade-cta" disabled={!spins || busy} onClick={() => void spin()}>
          <Sparkles aria-hidden="true" /><span>{busy ? "تدور الآن…" : "لفّ الروليت"}<small>{spins} لفات متاحة</small></span>
        </button>
        <div aria-live="polite">{result && <p className="arcade-result">{result}</p>}</div>
        <small>رصيد تجريبي — بلا قيمة نقدية</small>
      </div>
    </section>
  </Page>;
}

const skinPresets = [
  { name: "الملك الأحمر", primary: "#d64c37", secondary: "#f1ae54", hue: 0 },
  { name: "الزمرد", primary: "#a8bb42", secondary: "#ffc65c", hue: 52 },
  { name: "الياقوت الأزرق", primary: "#527ddd", secondary: "#d1ebff", hue: 196 },
  { name: "الأرجواني", primary: "#b54d97", secondary: "#ffd0ed", hue: 301 },
  { name: "الذهبي", primary: "#e59c28", secondary: "#fff1a0", hue: 26 },
  { name: "العاجي", primary: "#b6a78b", secondary: "#fff1cc", hue: 0, desaturate: .8 },
  { name: "النحاسي", primary: "#986634", secondary: "#ffb86c", hue: 18, brightness: .72 },
  { name: "المرجاني", primary: "#e37579", secondary: "#ffe8ce", hue: 332 },
];
const accentColors = ["#ef4f4f", "#4fc798", "#ffd858", "#4d7bea", "#923cba", "#f58b41"];

function skinFilter(index: number) {
  const skin = skinPresets[index];
  return `hue-rotate(${skin.hue}deg) saturate(${1 - (skin.desaturate ?? 0)}) brightness(${skin.brightness ?? 1})`;
}

function SnakeDesigner({ style, setStyle }: { style: SnakeStyle; setStyle: (s: SnakeStyle) => void }) {
  const [saved, setSaved] = useState("");
  const index = Math.max(0, skinPresets.findIndex(skin => skin.primary === style.primary));
  const choose = (next: number) => {
    const skin = skinPresets[(next + skinPresets.length) % skinPresets.length];
    setSaved("");
    setStyle({ ...style, primary: skin.primary, secondary: skin.secondary });
  };
  const save = () => {
    try {
      window.localStorage.setItem(snakeStyleKey, JSON.stringify(style));
      setSaved("تم حفظ التصميم على هذا الجهاز.");
    } catch {
      setSaved("تعذّر حفظ التصميم على هذا الجهاز.");
    }
    void apiRequest("/api/profile/snake", { method: "PATCH", body: JSON.stringify(style) }).catch(() => undefined);
  };
  return <Page title="تصميم الثعبان">
    <section className="arcade-designer">
      <div className="arcade-skin-preview">
        <div className="arcade-skin-art" style={{ filter: skinFilter(index) }} aria-hidden="true" />
        <button className="arcade-icon-button skin-prev" type="button" aria-label="المظهر السابق" onClick={() => choose(index - 1)}><ChevronLeft /></button>
        <button className="arcade-icon-button skin-next" type="button" aria-label="المظهر التالي" onClick={() => choose(index + 1)}><ChevronLeft /></button>
        <strong className="arcade-skin-name">{skinPresets[index].name}</strong>
      </div>
      <div className="arcade-skin-controls">
        <div className="arcade-skins" role="group" aria-label="المظاهر">
          {skinPresets.map((skin, i) => <button key={skin.name} aria-label={skin.name} aria-pressed={index === i} type="button" onClick={() => choose(i)}>
            <span style={{ filter: skinFilter(i) }} aria-hidden="true" />
            {index === i && <Check aria-hidden="true" />}
          </button>)}
        </div>
        <div className="arcade-segments" role="group" aria-label="النمط">
          {(["dots", "bands", "stars"] as const).map(pattern =>
            <button key={pattern} type="button" aria-pressed={pattern === style.pattern}
              onClick={() => { setSaved(""); setStyle({ ...style, pattern }); }}>
              {pattern === "dots" ? "نقاط" : pattern === "bands" ? "شرائط" : "نجوم"}
            </button>
          )}
        </div>
        <details className="arcade-accent-picker">
          <summary>لون الزخرفة</summary>
          <div role="group" aria-label="لون الزخرفة">
            {accentColors.map(color => <button key={color} type="button" aria-label={color}
              aria-pressed={color === style.secondary} style={{ backgroundColor: color }}
              onClick={() => { setSaved(""); setStyle({ ...style, secondary: color }); }} />)}
          </div>
        </details>
        <button className="arcade-cta" type="button" onClick={save}>حفظ التصميم</button>
        <div aria-live="polite">{saved && <p className="arcade-result">{saved}</p>}</div>
      </div>
    </section>
  </Page>;
}

function ReferralsView() {
  const [status, setStatus] = useState("");
  const code = "SNAKES-HM25";
  const invitePath = `/register?ref=${code}`;
  const copyInvite = async () => {
    try {
      await navigator.clipboard.writeText(new URL(invitePath, window.location.origin).href);
      setStatus("تم نسخ رابط الدعوة.");
    } catch {
      setStatus("تعذّر النسخ. يمكنك فتح الرابط ونسخه من شريط العنوان.");
    }
  };
  return <Page title="الإحالات">
    <section className="arcade-referrals">
      <div className="arcade-referral-art" aria-hidden="true" />
      <div className="arcade-referral-panel">
        <h2>ادعُ أصدقاءك واكسب مكافآت</h2>
        <div className="arcade-referral-rewards">
          <div><Gift aria-hidden="true" /><strong>عند التسجيل</strong><span>3 جولات <bdi>$0.01</bdi> و3 لفات</span></div>
          <div><Ticket aria-hidden="true" /><strong>بعد أول إيداع مؤهل</strong><span>5 جولات <bdi>$0.10</bdi> و5 لفات</span></div>
        </div>
        <div className="arcade-referral-link">
          <span>رابط الدعوة التجريبي</span>
          <div><Link href={invitePath}><bdi>{code}</bdi></Link>
            <button type="button" onClick={() => void copyInvite()} aria-label="نسخ رابط الدعوة"><Clipboard /></button></div>
        </div>
        <button type="button" className="arcade-cta" onClick={() => void copyInvite()}><Share2 /> نسخ رابط الدعوة</button>
        <div aria-live="polite">{status && <p className="arcade-result">{status}</p>}</div>
        <p>تحصل أيضاً على 20% من حصة سنيكس من أرباح الإقصاء لكل إحالة نشطة.</p>
      </div>
    </section>
  </Page>;
}

function SettingsView() {
  const [sound, setSound] = useState(true);
  const [music, setMusic] = useState(false);
  const [vibration, setVibration] = useState(true);
  useEffect(() => { setVibration(isCrashVibrationEnabled()); }, []);
  const [quality, setQuality] = useState("متوسطة");
  return <Page title="الإعدادات">
    <section className="arcade-settings">
      <div className="arcade-account">
        <div className="arcade-avatar" aria-hidden="true"><Crown /></div>
        <div><strong>ملف اللاعب</strong><small>الحساب التجريبي</small></div>
        <Link href="/login" className="arcade-compact-cta">تسجيل الدخول</Link>
      </div>
      <div className="paper-card content-card">
        <Setting icon={Volume2} label="المؤثرات الصوتية"><Switch aria-label="المؤثرات الصوتية" checked={sound} onCheckedChange={setSound} /></Setting>
        <Setting icon={Sparkles} label="الموسيقى"><Switch aria-label="الموسيقى" checked={music} onCheckedChange={setMusic} /></Setting>
        <Setting icon={Activity} label="الاهتزاز">
          <Switch aria-label="الاهتزاز" checked={vibration} onCheckedChange={enabled => {
            setVibration(enabled);
            saveCrashVibration(enabled);
          }} />
        </Setting>
        <Setting icon={SlidersHorizontal} label="حساسية التوجيه"><Slider aria-label="حساسية التوجيه" defaultValue={[62]} max={100} step={1} /></Setting>
        <Setting icon={Gamepad2} label="جودة الرسوم"><div className="arcade-segments quality-pills">
          {["منخفضة", "متوسطة", "عالية"].map(option => <button key={option} type="button" aria-pressed={option === quality}
            onClick={() => setQuality(option)}>{option}</button>)}
        </div></Setting>
      </div>
    </section>
  </Page>;
}

function Setting({ icon: Icon, label, children }: { icon: typeof Home; label: string; children: React.ReactNode }) {
  return <div className="setting-row"><span><Icon />{label}</span>{children}</div>;
}

function StoreView() {
  const [inventory, setInventory] = useState({ magnet: 0, speed: 0, camera: 0, premiumSpin: 0 }); const [notice, setNotice] = useState("");
  const products = [
    { code: "magnet", title: "المغناطيس", description: "اجذب نجوم الإقصاء البعيدة لمدة 8 ثوانٍ.", price: "$0.25", units: "استخدام واحد", icon: Magnet, tone: "mint" },
    { code: "speed", title: "دفعة السرعة", description: "اضغط مطولاً للتسارع واترك الزر للعودة للسرعة الطبيعية.", price: "$0.15", units: "3 دفعات", icon: Zap, tone: "coral" },
    { code: "camera", title: "كاميرا الجمهور", description: "رؤية افتراضية واسعة لتتبّع توزيع العملات والنجوم.", price: "$0.50", units: "جولة واحدة", icon: Eye, tone: "blue" },
    { code: "premiumSpin", apiCode: "premium_spin", title: "لفة روليت خاصة", description: "لفة بسعر خاص ضمن عجلة الجوائز المميزة.", price: "$0.10", units: "لفة واحدة", icon: Ticket, tone: "yellow" },
  ] as const;
  const purchase = async (product: typeof products[number]) => { setNotice("جارٍ تجهيز الميزة…"); try { await apiRequest("/api/store/purchase", { method: "POST", body: JSON.stringify({ item_code: "apiCode" in product ? product.apiCode : product.code, quantity: 1 }) }); } catch {} setInventory(current => ({ ...current, [product.code]: current[product.code] + (product.code === "speed" ? 3 : 1) })); setNotice(`تمت إضافة ${product.title} إلى مخزونك التجريبي.`); };
  return <Page title="متجر المزايا">
    <section className="arcade-shop">
      <div className="arcade-shop-heading"><PackageOpen /><h2>المزايا</h2>
        <span>في المخزون <bdi>{Object.values(inventory).reduce((sum, count) => sum + count, 0)}</bdi></span>
      </div>
      <div className="arcade-product-list">
        {products.map(product => <article className="arcade-product" key={product.code}>
          <span className="product-icon"><product.icon /></span>
          <div><h3>{product.title}</h3><p>{product.description}</p><small>{product.units} · المخزون {inventory[product.code]}</small></div>
          <button type="button" className="arcade-compact-cta" onClick={() => void purchase(product)} aria-label={`شراء تجريبي: ${product.title} ${product.price}`}><bdi>{product.price}</bdi></button>
        </article>)}
      </div>
      <div aria-live="polite">{notice && <p className="arcade-result">{notice}</p>}</div>
      <Link href="/roulette" className="arcade-cta"><Gift /> فتح الروليت</Link>
      <p className="arcade-demo">رصيد تجريبي — بلا قيمة نقدية</p>
    </section>
  </Page>;
}

function VsPlusView() {
  const [created, setCreated] = useState(false); const [accepted, setAccepted] = useState(false); const [notice, setNotice] = useState("");
  const createChallenge = async (event: React.FormEvent<HTMLFormElement>) => { event.preventDefault(); const data = new FormData(event.currentTarget); setNotice("جارٍ نشر التحدي على صفحة VS+…"); try { await apiRequest("/api/vs/challenges", { method: "POST", body: JSON.stringify({ title: data.get("title"), creator_platform_id: data.get("platform_id"), reward_cents: Math.round(Number(data.get("reward")) * 100), invite_enabled: data.get("invite") === "on" }) }); } catch {} setCreated(true); setNotice("تم إنشاء التحدي التجريبي وإتاحته عالمياً لـ30 لاعباً."); };
  return <Page title="تحديات VS+" subtitle="مساحة صُنّاع المحتوى لإطلاق منافسات عالمية لمتابعيهم"><section className="vs-hero"><div className="vs-logo"><span>S</span><strong>VS+</strong></div><div><span className="eyebrow">GLOBAL CREATOR CHALLENGES</span><h2>تحدٍ واحد، 30 هوية، وجائزة تتحرك داخل الحلبة</h2><p>يُنشئ صانع المحتوى التحدي، يدخل اللاعبون بهويات منصتهم، ثم تتحول الجائزة الخاصة إلى قيمة عائمة تتنافس عليها الثعابين وفق القواعد المعتادة.</p></div><Link href="/game?tier=0.10&mode=vs" className="vs-live-link"><Play /> مشاهدة الحلبة الخاصة</Link></section><div className="vs-grid"><form className="paper-card content-card vs-form" onSubmit={createChallenge}><div className="section-heading"><span>إنشاء تحدٍ جديد</span><Video /></div><Label htmlFor="challenge-title">اسم التحدي</Label><Input id="challenge-title" name="title" required defaultValue="تحدي المتابعين الكبير" /><Label htmlFor="platform-id">هوية صانع المحتوى</Label><Input id="platform-id" name="platform_id" required placeholder="@creator_id" className="ltr-input" /><Label htmlFor="challenge-reward">قيمة الجائزة التجريبية بالدولار</Label><Input id="challenge-reward" name="reward" type="number" min="1" required defaultValue="200" className="ltr-input" /><label className="invite-check"><input type="checkbox" name="invite" defaultChecked /><span><Check /> نشر دعوة عامة على صفحة VS+</span></label><Button type="submit" className="wide-button"><Swords /> إنشاء التحدي</Button>{notice && <div className="success-note">{notice}</div>}</form><section className="paper-card content-card featured-challenge"><span className="challenge-live"><span className="live-dot" /> دعوة عالمية</span><div className="creator-line"><span className="creator-avatar">YT</span><div><b>@SNAKES_CREATOR</b><span>تحدي الجمهور الأسبوعي</span></div></div><strong className="challenge-prize"><bdi>$200</bdi></strong><p>ستتحرك قيمة الجائزة داخل الجولة كجسم ذهبي، ويمكن لجميع اللاعبين الثلاثين مطاردتها.</p><div className="challenge-capacity"><span><Users /> {accepted ? "30 / 30" : "29 / 30"}</span><span><Clock3 /> يبدأ خلال 12:51</span></div><div className="challenge-actions">{accepted ? <span className="accepted"><Check /> تم قبول الدعوة</span> : <><Button onClick={() => setAccepted(true)}><Check /> قبول</Button><Button variant="outline"><X /> رفض</Button></>}</div></section></div>{created && <section className="paper-card created-strip"><Sparkles /><div><b>تحديك ظاهر الآن</b><span>تم حجز صفحة عامة وجدول لـ30 هوية مشاركة.</span></div><Link href="/game?tier=0.10&mode=vs">فتح الجولة <ChevronLeft /></Link></section>}<section className="paper-card content-card admin-table vs-records"><div className="section-heading"><span>سجل التحديات</span><Trophy /></div><Table><TableHeader><TableRow><TableHead>التحدي</TableHead><TableHead>الهوية</TableHead><TableHead>الجائزة</TableHead><TableHead>المدة</TableHead><TableHead>النتيجة</TableHead></TableRow></TableHeader><TableBody>{[["تحدي سبتمبر", "@falcon", "$17", "12:51", "فوز"], ["سباق النجوم", "@noor", "$52", "09:15", "فوز"], ["ليلة VS+", "@arena", "$0", "07:42", "خسارة"], ["تحدي الجمهور", "@snk", "$31", "03:11", "فوز"]].map(row => <TableRow key={row[0]}>{row.map((cell, index) => <TableCell key={cell}><bdi className={index === 4 ? (cell === "فوز" ? "result-win" : "result-loss") : ""}>{cell}</bdi></TableCell>)}</TableRow>)}</TableBody></Table></section></Page>;
}

function AdminView() {
  const [sham, setSham] = useState(true); const [coin, setCoin] = useState(true); const [agent, setAgent] = useState(false);
  return <Page title="لوحة الإدارة" subtitle="مراقبة الحلبات والاقتصاد التجريبي"><div className="stats-grid admin-stats"><Stat icon={Gamepad2} value="1,284" label="الجولات اليوم" /><Stat icon={CircleDollarSign} value="$482.17" label="حصة سنيكس" /><Stat icon={Trophy} value="$391.26" label="أرباح اللاعبين" /><Stat icon={Activity} value="18" label="جولات نشطة" /></div><div className="admin-grid"><section className="paper-card content-card"><div className="section-heading"><span>إعدادات أساسية</span><Settings2 /></div><Setting icon={Gamepad2} label="مدة الجولة"><bdi>05:00</bdi></Setting><Setting icon={ArrowDownToLine} label="الحد الأدنى للإيداع"><bdi>$10.00</bdi></Setting><Setting icon={ArrowUpFromLine} label="الحد الأدنى للسحب"><bdi>$5.00</bdi></Setting><Setting icon={CircleDollarSign} label="رسوم السحب"><bdi>0%</bdi></Setting></section><section className="paper-card content-card"><div className="section-heading"><span>وسائل الدفع</span><WalletCards /></div><Setting icon={Coins} label="ShamCash"><Switch checked={sham} onCheckedChange={setSham} /></Setting><Setting icon={Coins} label="CoinPayments"><Switch checked={coin} onCheckedChange={setCoin} /></Setting><Setting icon={Users} label="التحويل عبر وكيل"><Switch checked={agent} onCheckedChange={setAgent} /></Setting></section></div><section className="paper-card content-card admin-table"><div className="section-heading"><span>أداء الفئات</span><Activity /></div><Table><TableHeader><TableRow><TableHead>الفئة</TableHead><TableHead>الجولات</TableHead><TableHead>الإيراد</TableHead><TableHead>أرباح اللاعبين</TableHead></TableRow></TableHeader><TableBody>{[["$0.01", "826", "$41.30", "$32.42"], ["$0.10", "391", "$195.50", "$157.60"], ["$1.00", "67", "$245.37", "$201.24"]].map(r => <TableRow key={r[0]}>{r.map(c => <TableCell key={c}><bdi>{c}</bdi></TableCell>)}</TableRow>)}</TableBody></Table></section></Page>;
}

function AuthView({ register = false }: { register?: boolean }) {
  const [message, setMessage] = useState("");
  const referral = useSearchParams().get("ref") ?? "";
  const submit = async (e: React.FormEvent<HTMLFormElement>) => { e.preventDefault(); const fd = new FormData(e.currentTarget); const body = { email: fd.get("email"), password: fd.get("password"), referral_code: fd.get("referral") || undefined }; try { const result = await apiRequest(register ? "/api/auth/register" : "/api/auth/login", { method: "POST", body: JSON.stringify(body) }); setMessage(result ? "تم بنجاح. جارٍ فتح اللوبي…" : "وضع العرض: تم التحقق من النموذج."); } catch { setMessage("تعذر الاتصال بالخادم. يمكنك متابعة العرض التجريبي."); } };
  return <div className="auth-shell"><Link href="/" className="brand"><span className="brand-mark">S</span><div><strong>SNAKES</strong><small>سنيكس</small></div></Link><form className="paper-card auth-card" onSubmit={submit}><span className="eyebrow">رصيد تجريبي — بلا قيمة نقدية</span><h1>{register ? "أنشئ حسابك" : "أهلاً بعودتك"}</h1><p>{register ? "ستحصل على 3 جولات $0.01 و3 لفات روليت." : "ادخل إلى رصيدك وجولاتك المحفوظة."}</p><Label htmlFor="email">البريد الإلكتروني</Label><Input id="email" name="email" type="email" required placeholder="name@example.com" className="ltr-input" /><Label htmlFor="password">كلمة المرور</Label><Input id="password" name="password" type="password" required minLength={8} className="ltr-input" />{register && <><Label htmlFor="referral">رمز الإحالة — اختياري</Label><Input id="referral" name="referral" defaultValue={referral} className="ltr-input" placeholder="SNAKES-HM25" /></>}<Button className="play-button" type="submit">{register ? "إنشاء الحساب" : "تسجيل الدخول"}</Button>{message && <div className="success-note">{message}</div>}<Link className="auth-switch" href={register ? "/login" : "/register"}>{register ? "لديك حساب؟ سجّل الدخول" : "لا تملك حساباً؟ أنشئ واحداً"}</Link></form></div>;
}

function LeaderboardView() {
  const [sort, setSort] = useState<"earnings" | "kills">("earnings");
  const sorted = [...leaders].sort((a, b) => b[sort] - a[sort]);
  return <Page title="لوحة الصدارة">
    <section className="arcade-leaderboard">
      <Trophy className="arcade-leaderboard-trophy" aria-hidden="true" />
      <div className="arcade-segments" role="group" aria-label="ترتيب اللاعبين">
        <button type="button" aria-pressed={sort === "earnings"} onClick={() => setSort("earnings")}>الأرباح</button>
        <button type="button" aria-pressed={sort === "kills"} onClick={() => setSort("kills")}>الإقصاءات</button>
      </div>
      <Table>
        <caption>بيانات تجريبية</caption>
        <TableHeader><TableRow><TableHead>الترتيب</TableHead><TableHead>اللاعب</TableHead><TableHead>الإقصاءات</TableHead><TableHead>الأرباح</TableHead></TableRow></TableHeader>
        <TableBody>
          {sorted.map(({ name, kills, earnings }, index) => <TableRow key={name}>
            <TableCell><span className="arcade-rank">{index + 1}</span></TableCell>
            <TableCell><span className="arcade-ranked-player"><span aria-hidden="true">{name[0]}</span>{name}</span></TableCell>
            <TableCell><bdi>{kills}</bdi></TableCell>
            <TableCell><bdi>{"$" + (earnings / 100).toFixed(2)}</bdi></TableCell>
          </TableRow>)}
        </TableBody>
      </Table>
    </section>
  </Page>;
}

function Page({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return <section className="page-content arcade-page">
    <div className="arcade-page-title"><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>
    {children}
  </section>;
}
function Stat({ icon: Icon, value, label }: { icon: typeof Home; value: string; label: string }) { return <div className="paper-card stat-card"><Icon /><div><strong><bdi>{value}</bdi></strong><span>{label}</span></div></div>; }

export function SnakesApp({ initialView }: { initialView: View }) {
  const [balance, setBalance] = useState(12);
  const [snakeStyle, setSnakeStyle] = useState<SnakeStyle>(defaultSnake);
  useEffect(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(snakeStyleKey) ?? "null");
      const skin = skinPresets.find(preset => preset.primary === saved?.primary);
      if (skin && ["dots", "bands", "stars"].includes(saved.pattern)) {
        const secondary = accentColors.includes(saved.secondary) ? saved.secondary : skin.secondary;
        setSnakeStyle({ primary: skin.primary, secondary, pattern: saved.pattern });
      }
    } catch {
      // Storage can be unavailable in private browsing.
    }
  }, []);
  let content: React.ReactNode;
  switch (initialView) {
    case "game": content = <GameView style={snakeStyle} />; break;
    case "leaderboard": content = <LeaderboardView />; break;
    case "wallet": content = <WalletView balance={balance} setBalance={setBalance} />; break;
    case "roulette": content = <RouletteView />; break;
    case "snake": content = <SnakeDesigner style={snakeStyle} setStyle={setSnakeStyle} />; break;
    case "referrals": content = <ReferralsView />; break;
    case "settings": content = <SettingsView />; break;
    case "store": content = <StoreView />; break;
    case "vs-plus": content = <VsPlusView />; break;
    case "admin": content = <AdminView />; break;
    case "login": content = <AuthView />; break;
    case "register": content = <AuthView register />; break;
    default: content = <Lobby />;
  }
  if (initialView === "login" || initialView === "register") return content;
  const isGame = initialView === "game";
  return <main className={`app-shell arcade-shell ${isGame ? "game-app-shell" : ""}`} data-view={initialView} dir="rtl">
    {!isGame && <Header active={initialView} balance={balance} />}
    {content}
    {!isGame && <BottomNav active={initialView} />}
  </main>;
}
