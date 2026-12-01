type Point = readonly [number, number];
type Pattern = "bands" | "dots" | "stars";

type SnakeArt = {
  body: HTMLCanvasElement;
  head: HTMLCanvasElement;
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

let playerHeadOutline: Path2D | undefined;

export function createSnakeArt(primary: string, accent: string, pattern: Pattern): SnakeArt {
  const body = paintSprite(64, ctx => {
    const shade = ctx.createRadialGradient(23, 19, 1, 29, 28, 34);
    shade.addColorStop(0, "#fff4bb");
    shade.addColorStop(.17, primary);
    shade.addColorStop(.55, primary);
    shade.addColorStop(.81, accent);
    shade.addColorStop(1, "#23160d");
    ctx.fillStyle = shade;
    ctx.beginPath();
    ctx.arc(32, 32, 29, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#1a130cdf";
    ctx.lineWidth = 2.5;
    ctx.stroke();
    ctx.strokeStyle = "#fff6cf66";
    ctx.lineWidth = 2;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(32, 32, 22, 3.72, 5.25);
    ctx.stroke();

    ctx.fillStyle = accent;
    if (pattern === "bands") {
      ctx.beginPath();
      ctx.ellipse(16, 40, 4.2, 9, -.44, 0, Math.PI * 2);
      ctx.fill();
    } else if (pattern === "stars") {
      ctx.beginPath();
      ctx.moveTo(29, 22);
      ctx.lineTo(34, 28);
      ctx.lineTo(30, 34);
      ctx.lineTo(25, 28);
      ctx.closePath();
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.ellipse(26, 25, 4, 3, -.44, 0, Math.PI * 2);
      ctx.fill();
    }
  });

  const head = paintSprite(96, ctx => {
    const hide = ctx.createLinearGradient(32, 18, 46, 78);
    hide.addColorStop(0, accent);
    hide.addColorStop(.29, primary);
    hide.addColorStop(.65, primary);
    hide.addColorStop(1, "#322016");
    ctx.fillStyle = hide;
    ctx.strokeStyle = "#1b130b";
    ctx.lineWidth = 3.5;
    ctx.beginPath();
    traceSnakeHead(ctx);
    ctx.fill();
    ctx.stroke();

    // The brighter muzzle and eyebrows keep the face distinct at mobile zoom.
    ctx.fillStyle = accent;
    ctx.beginPath();
    ctx.ellipse(68, 48, 12, 10, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#fff6c980";
    ctx.lineCap = "round";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(25, 41);
    ctx.quadraticCurveTo(30, 28, 43, 28);
    ctx.stroke();
    for (const side of [-1, 1]) {
      const eyeY = 48 + side * 14;
      ctx.fillStyle = "#26170e";
      ctx.beginPath();
      ctx.ellipse(51, eyeY, 10.3, 8.8, side * .17, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fff4c9";
      ctx.beginPath();
      ctx.ellipse(51.5, eyeY, 8.3, 7, side * .17, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#2c1a11";
      ctx.beginPath();
      ctx.ellipse(54, eyeY, 4.9, 5.5, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fff";
      ctx.fillRect(54, eyeY - 3, 2.1, 2.1);
      ctx.fillStyle = "#552f1a";
      ctx.beginPath();
      ctx.ellipse(73, 48 + side * 4.2, 1.6, 1.35, 0, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  return { body, head };
}

export function drawArenaSnake(
  ctx: CanvasRenderingContext2D,
  points: readonly Point[],
  art: SnakeArt,
  width: number,
  playerHighlight = false,
) {
  if (points.length < 2) return;
  const spacing = width * .34;
  let travelled = 0;
  let next = 0;
  for (let i = 1; i < points.length; i++) {
    const [x, y] = points[i - 1];
    const dx = points[i][0] - x;
    const dy = points[i][1] - y;
    const length = Math.hypot(dx, dy);
    if (length < .01) continue;
    while (next <= travelled + length) {
      const t = (next - travelled) / length;
      const size = width * (.54 + .56 * Math.min(1, next / (width * 1.6)));
      ctx.drawImage(art.body, x + dx * t - size / 2, y + dy * t - size / 2, size, size);
      next += spacing;
    }
    travelled += length;
  }
  const [hx, hy] = points[points.length - 1];
  const [px, py] = points[points.length - 2];
  ctx.save();
  ctx.translate(hx, hy);
  ctx.rotate(Math.atan2(hy - py, hx - px));
  const headSize = width * 2.04;
  if (playerHighlight) {
    if (!playerHeadOutline) {
      playerHeadOutline = new Path2D();
      traceSnakeHead(playerHeadOutline);
    }
    ctx.save();
    ctx.translate(-headSize / 2, -headSize / 2);
    ctx.scale(headSize / art.head.width, headSize / art.head.height);
    ctx.lineJoin = "round";
    ctx.strokeStyle = "#a26324";
    ctx.lineWidth = 17;
    ctx.stroke(playerHeadOutline);
    ctx.strokeStyle = "#ffedb2";
    ctx.lineWidth = 11;
    ctx.stroke(playerHeadOutline);
    ctx.restore();
  }
  ctx.drawImage(art.head, -headSize / 2, -headSize / 2, headSize, headSize);
  ctx.restore();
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
  outer.addColorStop(1, "#ff9f3a55");
  ctx.strokeStyle = outer;
  ctx.lineWidth = width * .93;
  ctx.stroke(wake);
  ctx.strokeStyle = "#ff9f3a55";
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
