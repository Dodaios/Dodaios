// One frontend build at a time on a person's computer.
//
// A production build can take 6 GB of memory. With many coding agents, the
// preview center and the app's own follow-main rebuild each starting one, four
// builds at once left the machine with no free memory. The test runner already
// shares the machine one run at a time; this does the same for builds.
//
// Usage: node scripts/build-slot.mjs "<shell command>"
import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const SLOT_DIR = path.join(os.tmpdir(), "dodaios-frontend-build.lock");
// A build takes minutes; a holder this old is gone even if its process id was reused.
export const STALE_MS = 30 * 60 * 1000;
const POLL_MS = 2000;
const NOTICE_MS = 60_000;

function alive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    // EPERM: the process exists but belongs to someone else.
    return error.code === "EPERM";
  }
}

function holder(dir) {
  try {
    return JSON.parse(readFileSync(path.join(dir, "owner.json"), "utf8"));
  } catch {
    // Not written yet, or half written: judged by the folder's age alone.
    return null;
  }
}

function stale(dir, now) {
  let created;
  try {
    created = statSync(dir).mtimeMs;
  } catch {
    return false; // released meanwhile; the next try takes it
  }
  if (now - created > STALE_MS) return true;
  const owner = holder(dir);
  return owner !== null && !alive(owner.pid);
}

export function tryTake(dir = SLOT_DIR, now = Date.now()) {
  try {
    mkdirSync(dir);
  } catch (error) {
    if (error.code !== "EEXIST") throw error;
    if (!stale(dir, now)) return false;
    rmSync(dir, { recursive: true, force: true });
    try {
      mkdirSync(dir);
    } catch (again) {
      if (again.code === "EEXIST") return false; // another waiter took it first
      throw again;
    }
  }
  writeFileSync(path.join(dir, "owner.json"), JSON.stringify({ pid: process.pid, started: now }));
  return true;
}

export function release(dir = SLOT_DIR) {
  const owner = holder(dir);
  if (owner === null || owner.pid === process.pid) rmSync(dir, { recursive: true, force: true });
}

export async function take(dir = SLOT_DIR, { pollMs = POLL_MS, log = console.log } = {}) {
  const started = Date.now();
  let noticed = 0;
  while (!tryTake(dir)) {
    const now = Date.now();
    if (now - noticed >= NOTICE_MS) {
      const pid = holder(dir)?.pid ?? "?";
      const waited = noticed ? ` (waiting ${Math.round((now - started) / 1000)} s)` : "";
      log(`[build] another frontend build (process ${pid}) is running; this one starts when it ends${waited}`);
      noticed = now;
    }
    await new Promise((resolve) => setTimeout(resolve, pollMs));
  }
}

async function main(command) {
  const shared = !process.env.CI;
  if (shared) await take();
  const child = spawn(command, { shell: true, stdio: "inherit" });
  const stop = (signal) => child.kill(signal);
  process.on("SIGINT", stop);
  process.on("SIGTERM", stop);
  const code = await new Promise((resolve) => {
    child.on("exit", (exitCode, signal) => resolve(exitCode ?? (signal ? 1 : 0)));
    child.on("error", (error) => {
      console.error(`[build] could not start: ${error.message}`);
      resolve(1);
    });
  });
  if (shared) release();
  process.exit(code);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  if (process.argv.length !== 3) {
    console.error('usage: node scripts/build-slot.mjs "<command>"');
    process.exit(2);
  }
  await main(process.argv[2]);
}
