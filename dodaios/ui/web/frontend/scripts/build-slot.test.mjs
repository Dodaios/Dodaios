// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { STALE_MS, release, take, tryTake } from "./build-slot.mjs";

const roots = [];
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

function slot() {
  const root = mkdtempSync(path.join(os.tmpdir(), "dodaios-build-slot-test-"));
  roots.push(root);
  return path.join(root, "slot");
}

function heldBy(dir, pid) {
  mkdirSync(dir);
  writeFileSync(path.join(dir, "owner.json"), JSON.stringify({ pid, started: Date.now() }));
}

describe("frontend build slot", () => {
  it("lets one build hold the slot and records who holds it", () => {
    const dir = slot();
    expect(tryTake(dir)).toBe(true);
    expect(JSON.parse(readFileSync(path.join(dir, "owner.json"), "utf8")).pid).toBe(process.pid);
    expect(tryTake(dir)).toBe(false);
    release(dir);
    expect(existsSync(dir)).toBe(false);
  });

  it("waits while a live build holds it", () => {
    const dir = slot();
    heldBy(dir, process.ppid);
    expect(tryTake(dir)).toBe(false);
    release(dir);
    expect(existsSync(dir)).toBe(true);
  });

  it("takes over from a build that died", () => {
    const dir = slot();
    heldBy(dir, 2 ** 22 + 12345);
    expect(tryTake(dir)).toBe(true);
  });

  it("takes over from a holder older than any build, even if its id was reused", () => {
    const dir = slot();
    heldBy(dir, process.ppid);
    const old = (Date.now() - STALE_MS - 60_000) / 1000;
    utimesSync(dir, old, old);
    expect(tryTake(dir)).toBe(true);
  });

  it("starts once the holder releases", async () => {
    const dir = slot();
    expect(tryTake(dir)).toBe(true);
    const notices = [];
    const waiting = take(dir, { pollMs: 10, log: (line) => notices.push(line) });
    setTimeout(() => release(dir), 50);
    await waiting;
    expect(notices[0]).toMatch(/another frontend build/);
  });
});
