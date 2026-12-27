import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/arena-badge.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { ArenaBadgePlacement } = await import("data:text/javascript;base64," + Buffer.from(javascript).toString("base64"));
const target = (overrides = {}) => ({ x: 200, aboveY: 40, belowY: 120, minY: 20, maxY: 350, now: 0, ...overrides });

test("ordinary horizontal and vertical tracking has no added delay and reuses its result", () => {
  const placement = new ArenaBadgePlacement();
  const result = placement.place(target());
  assert.deepEqual(result, { x: 200, y: 40 });
  assert.equal(placement.place(target({ x: 280, aboveY: 55, now: 16 })), result);
  assert.deepEqual(result, { x: 280, y: 55 });
  placement.place(target({ x: 120, aboveY: 80, now: 32 }));
  assert.deepEqual(result, { x: 120, y: 80 });
});

test("ten-pixel clearance hysteresis prevents repeated switches around the HUD edge", () => {
  const placement = new ArenaBadgePlacement();
  placement.place(target({ aboveY: 19 }));
  for (let frame = 1; frame <= 20; frame++) {
    assert.equal(placement.place(target({ aboveY: frame % 2 ? 11 : 29, now: frame * 16 })).y, 120);
  }
  placement.place(target({ aboveY: 30, now: 400 }));
  assert.equal(placement.place(target({ aboveY: 30, now: 500 })).y, 30);
  for (let frame = 1; frame <= 20; frame++) {
    const aboveY = frame % 2 ? 11 : 29;
    assert.equal(placement.place(target({ aboveY, now: 500 + frame * 16 })).y, Math.max(20, aboveY));
  }
});

test("a side switch starts continuously and finishes within 100ms while X remains immediate", () => {
  const placement = new ArenaBadgePlacement();
  placement.place(target({ aboveY: 0 }));
  assert.deepEqual(placement.place(target({ x: 260, aboveY: 40, now: 10 })), { x: 260, y: 120 });
  assert.deepEqual(placement.place(target({ x: 280, aboveY: 40, now: 60 })), { x: 280, y: 60 });
  assert.deepEqual(placement.place(target({ x: 300, aboveY: 40, now: 110 })), { x: 300, y: 40 });
  assert.deepEqual(placement.place(target({ x: 320, aboveY: 50, now: 126 })), { x: 320, y: 50 });
});

test("the moving target continues to track during a transition and reversing it stays continuous", () => {
  const placement = new ArenaBadgePlacement();
  placement.place(target({ aboveY: 0 }));
  placement.place(target({ aboveY: 40, now: 10 }));
  assert.equal(placement.place(target({ aboveY: 45, now: 60 })).y, 65);
  assert.equal(placement.place(target({ aboveY: 0, belowY: 130, now: 61 })).y, 65);
  assert.equal(placement.place(target({ aboveY: 0, belowY: 140, now: 161 })).y, 140);
});

test("HUD and viewport clamps apply throughout a transition", () => {
  const placement = new ArenaBadgePlacement();
  assert.equal(placement.place(target({ aboveY: 0, belowY: 500 })).y, 350);
  placement.place(target({ aboveY: 40, now: 10 }));
  const movedHud = placement.place(target({ aboveY: 40, minY: 100, maxY: 250, now: 26 }));
  assert(movedHud.y >= 100 && movedHud.y <= 250);
  assert.equal(placement.place(target({ aboveY: 400, maxY: 250, now: 200 })).y, 250);
});
