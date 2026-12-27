import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/arena-prediction.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { LocalSnakePrediction } = await import("data:text/javascript;base64," + Buffer.from(javascript).toString("base64"));
const snake = (overrides = {}) => ({
  id: "human", x: 100, y: 100, angle: 0, alive: true,
  body: Array.from({ length: 22 }, (_, index) => [index * 100 / 21, 100]),
  speed: 140, last_input_sequence: 0, cashout_remaining_seconds: null, ...overrides,
});
const close = (actual, expected, tolerance = .00001) => assert(Math.abs(actual - expected) < tolerance, `${actual} should be near ${expected}`);

test("prediction is presentation-only and requires usable authoritative position, speed and acknowledgement", () => {
  const prediction = new LocalSnakePrediction();
  assert.equal(prediction.sample(1000), null);
  for (const invalid of [{ last_input_sequence: undefined }, { speed: undefined }, { x: Infinity }, { body: [[0, 0]] }, { speed: -1 }]) {
    prediction.receive(snake(invalid), 1000);
    assert.equal(prediction.sample(1100), null);
  }
  const original = snake();
  const unchanged = structuredClone(original);
  prediction.receive(original, 1000);
  const view = prediction.sample(1100);
  close(view.x, 114);
  close(view.y, 100);
  assert.deepEqual(original, unchanged);
});

test("a local turn aims on the same frame and moves before its delayed server acknowledgement", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000, 200);
  const aimed = prediction.sample(1000, Math.PI / 2);
  close(aimed.angle, Math.PI / 2);
  close(aimed.x, 114); // bounded half-RTT compensation
  prediction.sample(1016, Math.PI / 2);
  close(aimed.x, 114);
  close(aimed.y, 102.24);
  prediction.recordInput({ sequence: 1, angle: Math.PI / 2, at: 1035 });
  const sent = prediction.sample(1040, Math.PI / 2);
  close(sent.x, 114);
  close(sent.y, 105.6); // recording the send preserves the already displayed turn time
});

test("unacknowledged turns replay after a snapshot and acknowledged or out-of-order commands cannot take control again", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000);
  prediction.recordInput({ sequence: 1, angle: Math.PI / 2, at: 1020 });
  prediction.receive(snake({ x: 114 }), 1100, 100);
  close(prediction.sample(1120).angle, Math.PI / 2);
  prediction.receive(snake({ x: 114, y: 114, angle: Math.PI / 2, last_input_sequence: 1 }), 1200, 100);
  prediction.recordInput({ sequence: 1, angle: Math.PI, at: 1210 });
  prediction.recordInput({ sequence: 0, angle: Math.PI, at: 1215 });
  close(prediction.sample(1220).angle, Math.PI / 2);
  prediction.recordInput({ sequence: 3, angle: 0, at: 1230 });
  prediction.recordInput({ sequence: 2, angle: Math.PI, at: 1240 });
  close(prediction.sample(1250).angle, 0);
});

test("older receipt times and decreasing acknowledgement snapshots cannot rewind the local player", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake({ last_input_sequence: 4 }), 1000);
  prediction.receive(snake({ x: 900, last_input_sequence: 4 }), 999);
  prediction.receive(snake({ x: 900, last_input_sequence: 3 }), 1100);
  close(prediction.sample(1100).x, 114);
});

test("a lost stream freezes the capped head and trail instead of extrapolating forever or snapping backwards", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000, 1000); // excessive RTT is bounded too
  const first = prediction.sample(1250);
  close(first.x, 135);
  assert.equal(first.active, true);
  assert.equal(first.stalled, true);
  const held = structuredClone(first);
  prediction.recordInput({ sequence: 1, angle: Math.PI, at: 1500 });
  assert.deepEqual(prediction.sample(9000, Math.PI), held);
});

test("small corrections start continuously and converge; large server corrections snap to the authoritative path", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000);
  close(prediction.sample(1100).x, 114);
  prediction.receive(snake({ x: 106 }), 1100);
  close(prediction.sample(1100).x, 114);
  close(prediction.sample(1180).x - (106 + .08 * 140), 8 / Math.E);
  const stalled = structuredClone(prediction.sample(2000));
  assert.deepEqual(prediction.sample(5000), stalled); // smoothing also stops at the bounded horizon
  prediction.receive(snake({ x: 700 }), 5100);
  close(prediction.sample(5100).x, 700);
});

test("correction offset is bounded even when a server update falls just below the hard-reset threshold", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000);
  prediction.sample(1000);
  prediction.receive(snake({ x: 40 }), 1000);
  const view = prediction.sample(1000);
  assert(view.x - 40 <= 48);
  close(view.x, 88);
});

test("dead and cashing-out players leave prediction immediately, including death with an older sequence", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake({ last_input_sequence: 5 }), 1000);
  prediction.receive(snake({ alive: false, last_input_sequence: 0 }), 1010);
  assert.equal(prediction.sample(1020), null);
  prediction.receive(snake({ last_input_sequence: 6 }), 1050);
  assert.equal(prediction.sample(1060), null); // delayed alive data cannot resurrect an eliminated participant
  prediction.reset();
  prediction.receive(snake({ last_input_sequence: 5 }), 1100);
  prediction.recordInput({ sequence: 6, angle: Math.PI / 2, at: 1110 });
  prediction.receive(snake({ last_input_sequence: 5, cashout_remaining_seconds: 4.9 }), 1120);
  assert.equal(prediction.sample(1130), null); // caller uses ordinary authoritative interpolation for the straight cash-out path
});

test("new player identity and explicit round reset discard pending commands and correction history", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake(), 1000);
  prediction.recordInput({ sequence: 1, angle: Math.PI / 2, at: 1010 });
  prediction.receive(snake({ id: "new-player", x: 300 }), 1100);
  close(prediction.sample(1150).angle, 0);
  close(prediction.sample(1150).x, 307);
  prediction.reset();
  assert.equal(prediction.sample(1160), null);
  prediction.receive(snake(), 1200);
  close(prediction.sample(1200).x, 100);
});

test("render sampling reuses result, point array and point objects while the trail follows the predicted head", () => {
  const prediction = new LocalSnakePrediction();
  prediction.receive(snake({ speed: 215 }), 1000);
  const view = prediction.sample(1000);
  const array = view.points, points = view.points.slice();
  for (let frame = 1; frame <= 20; frame++) {
    const current = prediction.sample(1000 + frame * 10, .3);
    assert.equal(current, view);
    assert.equal(current.points, array);
    assert(current.points.every((point, index) => point === points[index]));
    const head = current.points.at(-1);
    close(head[0], current.x);
    close(head[1], current.y);
    assert(current.points.every(point => point.every(Number.isFinite)));
  }
  const initialDistance = Math.hypot(view.x - 100, view.y - 100);
  assert(initialDistance <= 215 * .2 + .001);
});
