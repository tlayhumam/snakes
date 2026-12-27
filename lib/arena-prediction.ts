/** Presentation only. Server snapshots still decide collisions, exits and money. */
type Point = [number, number];
export type PredictionInput = { sequence: number; angle: number; at: number };
export type PredictionSnake = {
  id: string;
  x: number;
  y: number;
  angle: number;
  body: readonly (readonly [number, number])[];
  alive: boolean;
  speed?: number;
  last_input_sequence?: number;
  cashout_remaining_seconds?: number | null;
};
export type PredictedSnake = {
  x: number;
  y: number;
  angle: number;
  points: Point[];
  active: true;
  stalled: boolean;
};

const horizonMs = 250;
const maxHalfRttMs = 125;
const maxInputs = 64;
const hardCorrectionDistance = 70;
const maxCorrectionDistance = 48;
const correctionMs = 80;
const epsilon = .00001;
const angleDelta = (left: number, right: number) => Math.atan2(Math.sin(left - right), Math.cos(left - right));

/**
 * Own-snake visual prediction, isolated from the authoritative simulation.
 * Commands are retained only until a snapshot acknowledges their sequence.
 * The reusable result/points must not be stored as immutable historical frames.
 */
export class LocalSnakePrediction {
  private identity = "";
  private receivedAt = -Infinity;
  private baseAt = 0;
  private acknowledged = -1;
  private x = 0;
  private y = 0;
  private angle = 0;
  private speed = 0;
  private length = 0;
  private source: Point[] = [];
  private spine: Point[] = [];
  private inputs: PredictionInput[] = [];
  private previewAngle: number | null = null;
  private previewAt = 0;
  private correctionX = 0;
  private correctionY = 0;
  private correctedAt = 0;
  private sampledAt = -Infinity;
  private enabled = false;
  private terminal = false;
  private arena: { minX: number; minY: number; maxX: number; maxY: number } | null = null;
  private result: PredictedSnake = { x: 0, y: 0, angle: 0, points: [], active: true, stalled: false };

  /** Match-scoped bounds; configure after reset once the server starts the round. */
  setArena(width: number, height: number, margin = 10): void {
    this.arena = Number.isFinite(width) && Number.isFinite(height) && Number.isFinite(margin) &&
      margin >= 0 && width > margin * 2 && height > margin * 2
      ? { minX: margin, minY: margin, maxX: width - margin, maxY: height - margin } : null;
  }

  reset(): void {
    this.identity = "";
    this.receivedAt = -Infinity;
    this.acknowledged = -1;
    this.inputs.length = 0;
    this.previewAngle = null;
    this.correctionX = this.correctionY = 0;
    this.sampledAt = -Infinity;
    this.enabled = false;
    this.terminal = false;
    this.arena = null;
  }

  recordInput(input: PredictionInput): void {
    if (!Number.isSafeInteger(input.sequence) || input.sequence <= this.acknowledged ||
      !Number.isFinite(input.angle) || !Number.isFinite(input.at) ||
      input.sequence <= (this.inputs.at(-1)?.sequence ?? -1)) return;
    // Keep an already visible turn at the time it was first aimed, rather than
    // moving it forward when the independent input sender runs a few ms later.
    const samePreview = this.previewAngle !== null && Math.abs(angleDelta(this.previewAngle, input.angle)) < epsilon;
    const at = Math.max(this.inputs.at(-1)?.at ?? -Infinity, samePreview ? Math.min(this.previewAt, input.at) : input.at);
    this.inputs.push({ sequence: input.sequence, angle: input.angle, at });
    if (samePreview) this.previewAngle = null;
    if (this.inputs.length > maxInputs) this.inputs.shift();
  }

  receive(snake: PredictionSnake, at: number, roundTripMs = 0): void {
    if (!Number.isFinite(at) || at < this.receivedAt) return;
    if (snake.id === this.identity && this.terminal && snake.alive) return;
    const ack = snake.last_input_sequence;
    if (snake.id === this.identity && snake.alive && snake.cashout_remaining_seconds == null &&
      ack !== undefined && ack < this.acknowledged) return;
    if (this.identity && snake.id !== this.identity) this.reset();
    this.identity = snake.id;
    if (!snake.alive || snake.cashout_remaining_seconds != null ||
      !Number.isFinite(snake.x) || !Number.isFinite(snake.y) || !Number.isFinite(snake.angle) ||
      !Number.isSafeInteger(ack) || (ack ?? -1) < 0 || !Number.isFinite(snake.speed) ||
      (snake.speed ?? 0) <= 0 || (snake.speed ?? 0) > 500 || snake.body.length < 2 ||
      snake.body.some(point => !Number.isFinite(point[0]) || !Number.isFinite(point[1]))) {
      this.enabled = false;
      this.terminal = !snake.alive;
      this.receivedAt = at;
      this.inputs.length = 0;
      this.previewAngle = null;
      this.sampledAt = -Infinity;
      this.correctionX = this.correctionY = 0;
      return;
    }
    const hadPresentation = this.enabled && this.sampledAt !== -Infinity;
    const old = hadPresentation ? this.sample(at) : null;
    const oldX = old?.x ?? 0, oldY = old?.y ?? 0;
    this.acknowledged = ack!;
    this.inputs = this.inputs.filter(input => input.sequence > this.acknowledged);
    // A speculative, unsent aim is only useful until its send/ack cycle. Never
    // let a preview older than the prediction horizon survive an authority update.
    if (this.previewAngle !== null && at - this.previewAt > horizonMs) this.previewAngle = null;
    this.receivedAt = at;
    this.baseAt = at - Math.min(maxHalfRttMs, Math.max(0, Number.isFinite(roundTripMs) ? roundTripMs / 2 : 0));
    this.x = snake.x;
    this.y = snake.y;
    this.angle = snake.angle;
    this.speed = snake.speed!;
    this.source.length = snake.body.length;
    this.result.points.length = snake.body.length;
    for (let index = 0; index < snake.body.length + maxInputs + Math.ceil(horizonMs / 16) + 2; index++) this.spine[index] ??= [0, 0];
    this.length = 0;
    for (let index = 0; index < snake.body.length; index++) {
      const source = this.source[index] ??= [0, 0];
      source[0] = snake.body[index][0]; source[1] = snake.body[index][1];
      this.result.points[index] ??= [0, 0];
      if (index) this.length += Math.hypot(source[0] - this.source[index - 1][0], source[1] - this.source[index - 1][1]);
    }
    const head = this.source[this.source.length - 1];
    head[0] = snake.x; head[1] = snake.y;
    this.enabled = true;
    this.correctionX = this.correctionY = 0;
    this.compute(at);
    if (hadPresentation) {
      const dx = oldX - this.result.x, dy = oldY - this.result.y;
      const distance = Math.hypot(dx, dy);
      if (distance <= hardCorrectionDistance) {
        const scale = Math.min(1, maxCorrectionDistance / Math.max(distance, epsilon));
        this.correctionX = dx * scale;
        this.correctionY = dy * scale;
      }
    }
    this.correctedAt = at;
    this.sampledAt = -Infinity;
  }

  sample(now: number, desiredAngle?: number): PredictedSnake | null {
    if (!this.enabled || !Number.isFinite(now)) return null;
    now = Math.max(this.receivedAt, now, this.sampledAt);
    if (desiredAngle !== undefined && Number.isFinite(desiredAngle) && now - this.baseAt < horizonMs) {
      const latestAngle = this.previewAngle ?? this.inputs.at(-1)?.angle ?? this.angle;
      if (Math.abs(angleDelta(desiredAngle, latestAngle)) > epsilon) { this.previewAngle = desiredAngle; this.previewAt = now; }
    }
    this.compute(now);
    const decay = Math.exp(-Math.max(0, Math.min(now, this.baseAt + horizonMs) - this.correctedAt) / correctionMs);
    let correctionX = this.correctionX * decay, correctionY = this.correctionY * decay;
    const arena = this.arena;
    if (arena && (correctionX || correctionY)) {
      // Reconciliation translates the whole drawn trail. Keep that translation
      // within the same wall bounds, including an older bend near an edge.
      let scale = 1;
      for (const point of this.result.points) {
        if (correctionX > 0) scale = Math.min(scale, (arena.maxX - point[0]) / correctionX);
        else if (correctionX < 0) scale = Math.min(scale, (arena.minX - point[0]) / correctionX);
        if (correctionY > 0) scale = Math.min(scale, (arena.maxY - point[1]) / correctionY);
        else if (correctionY < 0) scale = Math.min(scale, (arena.minY - point[1]) / correctionY);
      }
      scale = Math.max(0, Math.min(1, scale));
      correctionX *= scale;
      correctionY *= scale;
    }
    this.result.x += correctionX;
    this.result.y += correctionY;
    for (const point of this.result.points) { point[0] += correctionX; point[1] += correctionY; }
    this.sampledAt = now;
    return this.result;
  }

  private compute(now: number): void {
    const end = this.baseAt + Math.min(horizonMs, Math.max(0, now - this.baseAt));
    let count = this.source.length;
    for (let index = 0; index < count; index++) {
      const point = this.spine[index];
      point[0] = this.source[index][0]; point[1] = this.source[index][1];
    }
    let x = this.x, y = this.y, angle = this.angle, time = this.baseAt, command = 0;
    while (command < this.inputs.length && this.inputs[command].at <= time) angle = this.inputs[command++].angle;
    let previewAngle = this.previewAngle;
    const previewAt = this.previewAt;
    if (previewAngle !== null && previewAt <= time) { angle = previewAngle; previewAngle = null; }
    while (time < end - epsilon) {
      while (command < this.inputs.length && this.inputs[command].at <= time + epsilon) angle = this.inputs[command++].angle;
      if (previewAngle !== null && previewAt <= time + epsilon) { angle = previewAngle; previewAngle = null; }
      const next = Math.min(end, time + 16, this.inputs[command]?.at ?? Infinity, previewAngle !== null ? previewAt : Infinity);
      if (next <= time) break;
      const distance = this.speed * (next - time) / 1000;
      let dx = Math.cos(angle) * distance, dy = Math.sin(angle) * distance;
      // Exact tangent headings can have tiny nonzero trig components. They
      // must remain steerable along a wall instead of looking outward.
      if (Math.abs(dx) < 1e-9) dx = 0;
      if (Math.abs(dy) < 1e-9) dy = 0;
      const arena = this.arena;
      let step = 1;
      if (arena) {
        if (dx > 0) step = Math.min(step, (arena.maxX - x) / dx);
        else if (dx < 0) step = Math.min(step, (arena.minX - x) / dx);
        if (dy > 0) step = Math.min(step, (arena.maxY - y) / dy);
        else if (dy < 0) step = Math.min(step, (arena.minY - y) / dy);
        step = Math.max(0, Math.min(1, step));
      }
      x += dx * step;
      y += dy * step;
      // A speculative segment ends at its first wall contact. Remaining time
      // still advances, so a later input can turn inward without diagonal sliding.
      const point = this.spine[count];
      point[0] = x; point[1] = y;
      count++;
      time = next;
    }
    // Aim immediately, even if this frame lands exactly on a new input's time.
    if (previewAngle !== null && previewAt <= end + epsilon) angle = previewAngle;
    if (this.inputs[command]?.at <= end + epsilon) angle = this.inputs[command].angle;
    this.result.x = x; this.result.y = y; this.result.angle = angle;
    this.result.stalled = now - this.baseAt >= horizonMs;
    let segment = count - 1, consumed = 0;
    const points = this.result.points;
    for (let index = points.length - 1; index >= 0; index--) {
      const distance = this.length * (points.length - 1 - index) / Math.max(1, points.length - 1);
      while (segment > 0) {
        const start = this.spine[segment], prior = this.spine[segment - 1];
        const length = Math.hypot(start[0] - prior[0], start[1] - prior[1]);
        if (consumed + length >= distance || segment === 1) {
          const amount = length > epsilon ? Math.min(1, (distance - consumed) / length) : 0;
          points[index][0] = start[0] + (prior[0] - start[0]) * amount;
          points[index][1] = start[1] + (prior[1] - start[1]) * amount;
          break;
        }
        consumed += length;
        segment--;
      }
    }
  }
}
