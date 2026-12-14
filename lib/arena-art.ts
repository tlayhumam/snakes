import { designColumns, designRows, paintDesignPixels, snakeDesignPixels, type SnakeDesign } from "./snake-design";

type Point = readonly [number, number];
type Pattern = "bands" | "dots" | "stars";

type SnakeArt = {
  body: HTMLCanvasElement;
  head: HTMLCanvasElement;
  illustrated: boolean;
  color: string;
};

function paintSprite(size: number, paint: (ctx: CanvasRenderingContext2D) => void) {
  const sprite = document.createElement("canvas");
  sprite.width = sprite.height = size;
  const ctx = sprite.getContext("2d");
  if (ctx) paint(ctx);
  return sprite;
}

function traceSnakeHead(path: CanvasRenderingContext2D | Path2D) {
  path.moveTo(15, 48);
  path.bezierCurveTo(15, 32, 25, 22, 43, 22);
  path.bezierCurveTo(54, 22, 61, 29, 68, 32);
  path.bezierCurveTo(79, 35, 83, 40, 83, 48);
  path.bezierCurveTo(83, 56, 79, 61, 68, 64);
  path.bezierCurveTo(61, 67, 54, 74, 43, 74);
  path.bezierCurveTo(25, 74, 15, 64, 15, 48);
  path.closePath();
}

function blendColor(first: string, second: string, amount: number) {
  const left = Number.parseInt(first.slice(1), 16);
  const right = Number.parseInt(second.slice(1), 16);
  const channels = [16, 8, 0].map(shift => {
    const channel = (left >> shift) & 255;
    return Math.round(channel + (((right >> shift) & 255) - channel) * amount);
  });
  return `rgb(${channels.join(",")})`;
}

const facePixels = new WeakMap<HTMLImageElement, ImageData>();
const segmentTile = 80;
const segmentDirections = 16;

function makeSegmentAtlas(segment: HTMLCanvasElement) {
  const atlas = document.createElement("canvas");
  atlas.width = segmentDirections * segmentTile;
  atlas.height = segmentTile;
  const ctx = atlas.getContext("2d");
  if (!ctx) return atlas;
  for (let i = 0; i < segmentDirections; i++) {
    ctx.save();
    ctx.translate((i + .5) * segmentTile, segmentTile / 2);
    ctx.rotate(i * 2 * Math.PI / segmentDirections);
    ctx.drawImage(segment, -25.6, -32, 51.2, 64);
    ctx.restore();
  }
  return atlas;
}

function tintSnakeHead(face: HTMLImageElement, primary: string) {
  const sprite = document.createElement("canvas");
  sprite.width = face.naturalWidth;
  sprite.height = face.naturalHeight;
  const ctx = sprite.getContext("2d", { willReadFrequently: true });
  if (!ctx) return sprite;
  if (primary.toLowerCase() === "#ffc238") {
    ctx.drawImage(face, 0, 0);
    return sprite;
  }
  let original = facePixels.get(face);
  if (!original) {
    ctx.drawImage(face, 0, 0);
    original = ctx.getImageData(0, 0, sprite.width, sprite.height);
    facePixels.set(face, original);
  }
  const image = new ImageData(new Uint8ClampedArray(original.data), original.width, original.height);
  const target = Number.parseInt(primary.slice(1), 16);
  const channels = [(target >> 16) & 255, (target >> 8) & 255, target & 255];
  for (let i = 0; i < image.data.length; i += 4) {
    const red = image.data[i], green = image.data[i + 1], blue = image.data[i + 2];
    if (!image.data[i + 3] || red < 50 || green < red * .35 || green - blue < 21 || red < green) continue;
    // Keep eyes, dark brows, and the red mouth. Retint the gold surface only.
    const luminance = (red * .43 + green * .5 + blue * .07) / 255;
    const shade = Math.min(1, .14 + luminance * .98);
    const gleam = Math.max(0, (luminance - .67) * 2.45);
    for (let channel = 0; channel < 3; channel++) {
      image.data[i + channel] = shade * (channels[channel] + (255 - channels[channel]) * gleam);
    }
  }
  ctx.putImageData(image, 0, 0);
  return sprite;
}

export function createSnakeArt(primary: string, accent: string, pattern: Pattern, face?: HTMLImageElement, design?: SnakeDesign | null): SnakeArt {
  const gleam = blendColor(primary, "#ffffff", .67);
  const light = blendColor(primary, "#ffffff", .26);
  const dark = blendColor(primary, "#101123", .73);
  const edge = blendColor(primary, "#101123", .40);
  const detail = blendColor(primary, accent, .34);
  const designPixels = design && snakeDesignPixels(design);
  const body = paintSprite(64, ctx => {
    const shade = ctx.createLinearGradient(0, 4, 0, 61);
    shade.addColorStop(0, edge);
    shade.addColorStop(.15, light);
    shade.addColorStop(.3, gleam);
    shade.addColorStop(.49, primary);
    shade.addColorStop(.82, edge);
    shade.addColorStop(1, dark);
    ctx.beginPath();
    ctx.moveTo(20, 4);
    ctx.lineTo(49, 4);
    ctx.quadraticCurveTo(62, 4, 62, 19);
    ctx.lineTo(62, 45);
    ctx.quadraticCurveTo(62, 60, 49, 60);
    ctx.lineTo(20, 60);
    ctx.quadraticCurveTo(2, 60, 2, 43);
    ctx.lineTo(2, 21);
    ctx.quadraticCurveTo(2, 4, 20, 4);
    ctx.closePath();
    ctx.fillStyle = shade;
    ctx.fill();
    ctx.strokeStyle = dark;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.save();
    ctx.clip();
    if (designPixels) {
      const tile = document.createElement("canvas");
      tile.width = designColumns;
      tile.height = designRows;
      const tileContext = tile.getContext("2d");
      if (tileContext) {
        paintDesignPixels(tileContext, designPixels);
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(tile, 2, 4, 60, 56);
        ctx.imageSmoothingEnabled = true;
        const relief = ctx.createLinearGradient(0, 4, 0, 60);
        relief.addColorStop(0, "#02051451");
        relief.addColorStop(.26, "#fff5db48");
        relief.addColorStop(.49, "#ffffff00");
        relief.addColorStop(1, "#02051480");
        ctx.fillStyle = relief;
        ctx.fillRect(2, 4, 60, 56);
      }
    }
    const bevel = ctx.createLinearGradient(2, 0, 62, 0);
    bevel.addColorStop(0, "#07040296");
    bevel.addColorStop(.19, "#00000000");
    bevel.addColorStop(.74, "#ffffff00");
    bevel.addColorStop(1, "#ffffff4d");
    ctx.fillStyle = bevel;
    ctx.fillRect(2, 4, 60, 56);
    ctx.restore();

    ctx.strokeStyle = designPixels ? "#fff6dc55" : gleam;
    ctx.lineCap = "round";
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(20, 11);
    ctx.quadraticCurveTo(32, 7, 45, 10);
    ctx.stroke();
    if (designPixels) return;
    ctx.fillStyle = detail;
    if (pattern === "bands") {
      ctx.strokeStyle = detail;
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.moveTo(52, 15);
      ctx.quadraticCurveTo(61, 31, 52, 53);
      ctx.stroke();
    } else if (pattern === "stars") {
      ctx.beginPath();
      ctx.moveTo(26, 19);
      ctx.lineTo(31, 24);
      ctx.lineTo(26, 29);
      ctx.lineTo(21, 24);
      ctx.closePath();
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.ellipse(31, 22, 3.5, 2.5, 0, 0, Math.PI * 2);
      ctx.fill();
    }
  });

  const atlas = makeSegmentAtlas(body);
  if (face?.naturalWidth) {
    try { return { body: atlas, head: tintSnakeHead(face, primary), illustrated: true, color: primary }; } catch {
      // Keep the original procedural face when a restricted context cannot read the texture.
    }
  }

  const head = paintSprite(96, ctx => {
    const hide = ctx.createLinearGradient(32, 18, 46, 78);
    hide.addColorStop(0, gleam);
    hide.addColorStop(.24, light);
    hide.addColorStop(.52, primary);
    hide.addColorStop(1, dark);
    ctx.fillStyle = hide;
    ctx.strokeStyle = dark;
    ctx.lineWidth = 2.7;
    ctx.beginPath();
    traceSnakeHead(ctx);
    ctx.fill();
    ctx.stroke();

    // The brighter muzzle and eyebrows keep the face distinct at mobile zoom.
    ctx.fillStyle = detail;
    ctx.beginPath();
    ctx.ellipse(68, 48, 12, 10, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = gleam;
    ctx.lineCap = "round";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(25, 41);
    ctx.quadraticCurveTo(30, 28, 43, 28);
    ctx.stroke();
    for (const side of [-1, 1]) {
      const eyeY = 48 + side * 14;
      ctx.fillStyle = dark;
      ctx.beginPath();
      ctx.ellipse(51, eyeY, 10.3, 8.8, side * .17, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fffae8";
      ctx.beginPath();
      ctx.ellipse(51.5, eyeY, 8.3, 7, side * .17, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#101224";
      ctx.beginPath();
      ctx.ellipse(54, eyeY, 4.9, 5.5, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fff";
      ctx.fillRect(54, eyeY - 3, 2.1, 2.1);
      ctx.fillStyle = dark;
      ctx.beginPath();
      ctx.ellipse(73, 48 + side * 4.2, 1.6, 1.35, 0, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  return { body: atlas, head, illustrated: false, color: primary };
}

export function drawArenaSnake(
  ctx: CanvasRenderingContext2D,
  points: readonly Point[],
  art: SnakeArt,
  width: number,
  playerHighlight = false,
  heading?: number,
) {
  if (points.length < 2) return;
  ctx.save();
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.strokeStyle = playerHighlight ? "#ffc541" : art.color;
  ctx.beginPath();
  points.forEach(([x, y], i) => { if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); });
  ctx.globalAlpha *= playerHighlight ? .20 : .11;
  ctx.lineWidth = width * (playerHighlight ? 2.3 : 1.72);
  ctx.stroke();
  if (playerHighlight) {
    ctx.globalAlpha = .48;
    ctx.lineWidth = width * 1.57;
    ctx.stroke();
  }
  ctx.restore();

  const spacing = width * .54;
  let travelled = 0;
  let next = 0;
  for (let i = 1; i < points.length; i++) {
    const [x, y] = points[i - 1];
    const dx = points[i][0] - x;
    const dy = points[i][1] - y;
    const length = Math.hypot(dx, dy);
    if (length < .01) continue;
    const direction = (Math.round(Math.atan2(dy, dx) / (2 * Math.PI) * segmentDirections) + segmentDirections) % segmentDirections;
    while (next <= travelled + length) {
      const t = (next - travelled) / length;
      const size = width * (.64 + .72 * Math.min(1, next / (width * 2))) * segmentTile / 64;
      ctx.drawImage(art.body, direction * segmentTile, 0, segmentTile, segmentTile,
        x + dx * t - size / 2, y + dy * t - size / 2, size, size);
      next += spacing;
    }
    travelled += length;
  }
  const [hx, hy] = points[points.length - 1];
  const [px, py] = points[points.length - 2];
  const facing = heading ?? Math.atan2(hy - py, hx - px);
  const west = Math.cos(facing) < 0;
  const tilt = west ? Math.atan2(-Math.sin(facing), -Math.cos(facing)) : Math.atan2(Math.sin(facing), Math.cos(facing));
  ctx.save();
  ctx.translate(hx, hy);
  // Mirror the illustrated face before aiming it west so the eyes stay above the mouth.
  ctx.rotate(art.illustrated ? tilt : facing);
  if (art.illustrated && west) ctx.scale(-1, 1);
  const headWidth = width * (art.illustrated ? 2.09 : 2.04);
  const headHeight = headWidth * art.head.height / art.head.width;
  ctx.drawImage(art.head, -headWidth * .5, -headHeight / 2, headWidth, headHeight);
  ctx.restore();
  if (playerHighlight) {
    crown ??= makeArenaCrown();
    const size = width * 1.92;
    ctx.drawImage(crown, hx - size / 2, hy - width * 1.52 - size / 2, size, size);
  }
}

let crown: HTMLCanvasElement | undefined;

function makeArenaCrown() {
  return paintSprite(72, ctx => {
    ctx.translate(36, 38);
    ctx.scale(25, 25);
    const gold = ctx.createLinearGradient(0, -1.02, 0, .35);
    gold.addColorStop(0, "#fffbb5");
    gold.addColorStop(.49, "#ffcd48");
    gold.addColorStop(1, "#a85c0f");
    ctx.fillStyle = gold;
    ctx.strokeStyle = "#ffea8b";
    ctx.lineWidth = .09;
    ctx.shadowColor = "#ff9900b0";
    ctx.shadowBlur = 7;
    ctx.beginPath();
    ctx.moveTo(-.96, -.8);
    ctx.lineTo(-.49, -.37);
    ctx.lineTo(0, -1.08);
    ctx.lineTo(.49, -.37);
    ctx.lineTo(.96, -.8);
    ctx.lineTo(.68, .25);
    ctx.quadraticCurveTo(0, .39, -.68, .25);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  });
}

export function drawArenaPickup(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  color: string,
  progress: number,
) {
  if (progress < 0 || progress >= 1) return;
  const radius = 5 + progress * 21;
  ctx.save();
  ctx.globalAlpha *= 1 - progress;
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.8 - progress;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.stroke();
  ctx.lineCap = "round";
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  for (let spark = 0; spark < 6; spark++) {
    const angle = spark * Math.PI / 3 + .28;
    const inner = radius + 3 + progress * (spark % 2 + 2);
    const outer = inner + 2 + (1 - progress) * 4;
    const dx = Math.cos(angle);
    const dy = Math.sin(angle);
    ctx.moveTo(x + dx * inner, y + dy * inner);
    ctx.lineTo(x + dx * outer, y + dy * outer);
  }
  ctx.stroke();
  ctx.restore();
}

export function drawArenaBoostTrail(
  ctx: CanvasRenderingContext2D,
  points: readonly Point[],
  frame: number,
  width: number,
) {
  if (points.length < 2) return;
  const [x, y] = points[0];
  const next = points[Math.min(4, points.length - 1)];
  const tailDx = next[0] - x;
  const tailDy = next[1] - y;
  const tailLength = Math.hypot(tailDx, tailDy);
  if (tailLength < .01) return;

  const dx = tailDx / tailLength;
  const dy = tailDy / tailLength;
  const sway = Math.sin(frame * .19) * width * .12;
  const wakeX = x - dx * width * 1.7 + dy * sway;
  const wakeY = y - dy * width * 1.7 - dx * sway;
  const wake = new Path2D();
  wake.moveTo(wakeX, wakeY);
  wake.quadraticCurveTo(x - dx * width * .6, y - dy * width * .6, x, y);

  const tail = new Path2D();
  tail.moveTo(x, y);
  let distance = 0;
  for (let i = 1; i < Math.min(points.length, 40); i++) {
    const [px, py] = points[i - 1];
    const [qx, qy] = points[i];
    distance += Math.hypot(qx - px, qy - py);
    tail.lineTo(qx, qy);
    if (distance >= width * 3.5) break;
  }

  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  const outer = ctx.createLinearGradient(wakeX, wakeY, x, y);
  outer.addColorStop(0, "#ffad3200");
  outer.addColorStop(1, "#fc792d77");
  ctx.strokeStyle = outer;
  ctx.lineWidth = width * .93;
  ctx.stroke(wake);
  ctx.strokeStyle = "#fc792d55";
  ctx.lineWidth = width * 1.28;
  ctx.stroke(tail);

  const core = ctx.createLinearGradient(wakeX, wakeY, x, y);
  core.addColorStop(0, "#ffbd4a00");
  core.addColorStop(.4, "#ffc55a72");
  core.addColorStop(1, "#fff0a8eb");
  ctx.strokeStyle = core;
  ctx.lineWidth = width * .37;
  ctx.stroke(wake);
  ctx.strokeStyle = "#ffd269a0";
  ctx.lineWidth = width * 1.08;
  ctx.stroke(tail);
  ctx.restore();
}

export const arenaFloorColor = "#050a11";

const stoneShades = [
  ["#172838", "#101e2b", "#0c1723"],
  ["#162930", "#0e2029", "#0b1821"],
  ["#202a3a", "#151e2f", "#0d1723"],
  ["#142531", "#0d1b28", "#0c1622"],
] as const;

function paintArenaStone(ctx: CanvasRenderingContext2D, x: number, y: number, sample: () => number) {
  const radiusX = 30 + sample() * 6;
  const radiusY = 27 + sample() * 6;
  const rotation = (sample() - .5) * .31;
  const corners: Point[] = Array.from({ length: 6 }, (_, index) => {
    const angle = index * Math.PI / 3 + rotation;
    const shape = .87 + sample() * .23;
    return [x + Math.cos(angle) * radiusX * shape, y + Math.sin(angle) * radiusY * shape];
  });
  const stone = new Path2D();
  for (let index = 0; index < corners.length; index++) {
    const [px, py] = corners[(index + corners.length - 1) % corners.length];
    const [cx, cy] = corners[index];
    const [nx, ny] = corners[(index + 1) % corners.length];
    const entryX = cx + (px - cx) * .2, entryY = cy + (py - cy) * .2;
    if (index === 0) stone.moveTo(entryX, entryY);
    else stone.lineTo(entryX, entryY);
    stone.quadraticCurveTo(cx, cy, cx + (nx - cx) * .2, cy + (ny - cy) * .2);
  }
  stone.closePath();

  const shade = stoneShades[Math.floor(sample() * stoneShades.length)];
  const light = ctx.createLinearGradient(x - radiusX * .4, y - radiusY, x + radiusX * .4, y + radiusY);
  light.addColorStop(0, shade[0]);
  light.addColorStop(.46, shade[1]);
  light.addColorStop(1, shade[2]);
  ctx.fillStyle = light;
  ctx.fill(stone);
  ctx.strokeStyle = "#4c6a792b";
  ctx.lineWidth = 1.4;
  ctx.stroke(stone);
}

export function paintArenaFloor(ctx: CanvasRenderingContext2D, width: number, height: number, padding: number) {
  let seed = 0x6ab8e41c;
  const sample = () => {
    seed = (Math.imul(seed, 1_664_525) + 1_013_904_223) >>> 0;
    return seed / 0x1_0000_0000;
  };
  ctx.save();
  ctx.fillStyle = arenaFloorColor;
  ctx.fillRect(-padding, -padding, width + padding * 2, height + padding * 2);
  for (let row = -Math.ceil(padding / 55); row * 55 <= height + padding + 36; row++) {
    for (let column = -Math.ceil(padding / 68); column * 68 <= width + padding + 36; column++) {
      const x = column * 68 + (row & 1) * 34 + (sample() - .5) * 9;
      const y = row * 55 + (sample() - .5) * 9;
      paintArenaStone(ctx, x, y, sample);
    }
  }

  for (let index = 0; index < 7; index++) {
    const x = sample() * width, y = sample() * height;
    const radius = 175 + sample() * 220;
    const tint = ctx.createRadialGradient(x, y, 0, x, y, radius);
    tint.addColorStop(0, index % 2 ? "#33737220" : "#593b801e");
    tint.addColorStop(1, "#0b172300");
    ctx.fillStyle = tint;
    ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }
  ctx.restore();
}

type MinimapSnake = {
  current: { id: string; color: string; x: number; y: number };
  previous?: { x: number; y: number };
};

export function drawArenaMinimap(
  ctx: CanvasRenderingContext2D, size: number, arenaWidth: number, arenaHeight: number,
  snakes: readonly MinimapSnake[], playerId: string, amount: number,
  viewX: number, viewY: number, viewWidth: number, viewHeight: number,
) {
  const scale = 84 / Math.hypot(arenaWidth, arenaHeight);
  const w = arenaWidth * scale, h = arenaHeight * scale;
  const x = (100 - w) / 2, y = (100 - h) / 2;
  ctx.setTransform(size / 100, 0, 0, size / 100, 0, 0);
  ctx.clearRect(0, 0, 100, 100);
  ctx.strokeStyle = "#a7bdcb42";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(50, 50, 46, 0, Math.PI * 2);
  ctx.stroke();
  ctx.fillStyle = "#132331";
  ctx.fillRect(x, y, w, h);
  ctx.strokeStyle = "#b0c5d07d";
  ctx.strokeRect(x, y, w, h);

  const left = Math.max(0, viewX), top = Math.max(0, viewY);
  const visibleWidth = Math.max(0, Math.min(arenaWidth, viewX + viewWidth) - left);
  const visibleHeight = Math.max(0, Math.min(arenaHeight, viewY + viewHeight) - top);
  ctx.fillStyle = "#b3cde21f";
  ctx.strokeStyle = "#c5e0f479";
  ctx.fillRect(x + left * scale, y + top * scale, visibleWidth * scale, visibleHeight * scale);
  ctx.strokeRect(x + left * scale, y + top * scale, visibleWidth * scale, visibleHeight * scale);

  for (const { current, previous } of snakes) {
    const isPlayer = current.id === playerId;
    const headX = previous ? previous.x + (current.x - previous.x) * amount : current.x;
    const headY = previous ? previous.y + (current.y - previous.y) * amount : current.y;
    ctx.fillStyle = isPlayer ? "#fff" : current.color;
    ctx.strokeStyle = isPlayer ? "#ffd46a" : "#0a1119";
    ctx.lineWidth = isPlayer ? 1.45 : .8;
    ctx.beginPath();
    ctx.arc(x + headX * scale, y + headY * scale, isPlayer ? 3.5 : 2.15, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }
}

export function createArenaCoin() {
  return paintSprite(64, ctx => {
    const glow = ctx.createRadialGradient(32, 32, 13, 32, 32, 32);
    glow.addColorStop(0, "#fabc4f70");
    glow.addColorStop(1, "#fabc4f00");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, 64, 64);
    const metal = ctx.createLinearGradient(19, 13, 42, 50);
    metal.addColorStop(0, "#ffef9d");
    metal.addColorStop(.42, "#ecb047");
    metal.addColorStop(1, "#9e5015");
    ctx.fillStyle = metal;
    ctx.strokeStyle = "#ffe29a";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(32, 32, 18, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.strokeStyle = "#87511d";
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    ctx.arc(32, 32, 14.5, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = "#47260c";
    ctx.font = "800 8px Arial";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("SNK", 32, 29);
    ctx.fillText("0.03", 32, 37);
  });
}
