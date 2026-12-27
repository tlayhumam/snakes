import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../lib/admin-navigation.ts", import.meta.url), "utf8");
const javascript = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const { safeAdminNext } = await import("data:text/javascript;base64," + Buffer.from(javascript).toString("base64"));

test("admin sign-in can return to voice moderation without allowing external redirects", () => {
  assert.equal(safeAdminNext("/admin/voice?status=open"), "/admin/voice?status=open");
  for (const value of ["//evil.example/admin/voice", "https://evil.example/admin/voice", "/\\evil.example/admin/voice", "/admin/unknown", null]) {
    assert.equal(safeAdminNext(value), "/admin");
  }
});
