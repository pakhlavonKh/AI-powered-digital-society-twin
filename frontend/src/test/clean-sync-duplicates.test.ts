import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const script = resolve(__dirname, "../../scripts/clean-sync-duplicates.mjs");

describe("clean-sync-duplicates", () => {
  it("removes only sync-conflict copies whose original exists", () => {
    const dir = mkdtempSync(join(tmpdir(), "next-dup-"));
    mkdirSync(join(dir, "types"));
    for (const f of ["types/routes.d.ts", "types/routes.d 2.ts", "types/orphan 2.ts", "BUILD_ID", "BUILD_ID 2", "build-manifest.json",
      "build-manifest 3.json"]) writeFileSync(join(dir, f), "x");
    mkdirSync(join(dir, "server/app"), { recursive: true });
    mkdirSync(join(dir, "server/app 4"), { recursive: true });
    writeFileSync(join(dir, "server/app 4/page.js"), "x");
    expect(() => execFileSync("node", [script, "--dir", dir, "--check"], { stdio: "pipe" })).toThrow();
    execFileSync("node", [script, "--dir", dir], { stdio: "pipe" });
    for (const gone of ["types/routes.d 2.ts", "BUILD_ID 2", "build-manifest 3.json", "server/app 4"]) expect(existsSync(join(dir, gone))).toBe(false);
    for (const kept of ["types/routes.d.ts", "types/orphan 2.ts", "BUILD_ID", "build-manifest.json", "server/app"]) expect(existsSync(join(dir, kept))).toBe(true);
    expect(execFileSync("node", [script, "--dir", dir, "--check"]).toString()).toBe("");
  });
});
