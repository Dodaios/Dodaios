// Desktop start benchmark: one isolated backend start per run, loaded in headless Chromium.
//
//   node scripts/bench/desktop_start.cjs [--runs 5] [--mode warm|cold] [--shell-delay 1500]
//        [--profile <seeded root>] [--python <interpreter>] [--cpu 1] [--json out.json]
//        [--repo <another checkout to measure, with its own built UI>]
//
// It starts the production desktop backend path without a window
// (scripts/_desktop_boot_driver.py, fast-boot mode), waits `--shell-delay` ms
// to stand in for the window's own start, and opens the app in Chromium.
// Every time is in milliseconds from the moment the backend process was spawned.
//
//   serving       the port answers; the window could be created
//   interactive   the real app answers requests (the backend's own mark)
//   firstPaint    first contentful paint of the page
//   appMounted    the start screen is gone and the app has rendered
//   composer      the conversation's input box is in the page
//   burstEnd      the last first-time API read of the first ten seconds was answered
//   apiP50/P90/Max  how long those reads took
//   longTasks     main-thread time in tasks over 50 ms during the first 15 s
//   domNodes      elements in the page after those 15 s
//
// `warm` keeps the profile and the browser cache of a first, unmeasured start:
// that is a restart of the installed app. `cold` is a first start after an
// update (empty browser cache). `--profile` copies a seeded root for each run
// (scripts/bench/seed_desktop_profile.py); without it the profile is empty.
// Keep the seeded root in place: its project folders are used where they are.
//
// Nothing here touches a running app: its own data folder, its own port, its
// own HOME, voice off. Headless Chromium on this machine is not the desktop
// window on a person's machine. Compare runs of this script with each other.
"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

function playwright() {
  for (const name of ["playwright", "playwright-core"]) {
    try {
      return require(name);
    } catch {
      // The other package name may be the one installed.
    }
  }
  throw new Error("Install playwright or playwright-core to run this benchmark.");
}

function options(argv) {
  const out = {
    runs: 5, mode: "warm", shellDelay: 1500, profile: "", python: "", cpu: 1, json: "", repo: "",
  };
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i].replace(/^--/, "").replace(/-([a-z])/g, (_, c) => c.toUpperCase());
    if (!(key in out) || argv[i + 1] === undefined) throw new Error(`Unknown or incomplete option ${argv[i]}`);
    out[key] = typeof out[key] === "number" ? Number(argv[i + 1]) : argv[i + 1];
  }
  if (!["warm", "cold"].includes(out.mode)) throw new Error("--mode is warm or cold");
  return out;
}

let REPO = path.resolve(__dirname, "..", "..");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function healthy(port) {
  return new Promise((resolve) => {
    const request = http.get({ host: "127.0.0.1", port, path: "/api/health", timeout: 500 }, (response) => {
      response.resume();
      resolve(response.statusCode === 200);
    });
    request.on("error", () => resolve(false));
    request.on("timeout", () => {
      request.destroy();
      resolve(false);
    });
  });
}

function startBackend(root, port, python) {
  for (const name of ["data", "vault", "iso", "home"]) fs.mkdirSync(path.join(root, name), { recursive: true });
  const log = fs.openSync(path.join(root, "server.log"), "w");
  const env = {
    ...process.env,
    HOME: path.join(root, "home"),
    USERPROFILE: path.join(root, "home"),
    LOCALAPPDATA: path.join(root, "home"),
    PYTHONPATH: REPO,
    JARVIS_BOOT_PROFILE: "1",
    JARVIS_ISOLATION_ROOT: path.join(root, "iso"),
    JARVIS_DATA_DIR: path.join(root, "data"),
    JARVIS__MEMORY__DATA_DIR: path.join(root, "data"),
    JARVIS__WIKI_INTEGRATION__VAULT_ROOT: path.join(root, "vault"),
    JARVIS__TELEMETRY__FLIGHT_RECORDER_RETENTION_DAYS: "-1",
    JARVIS__OVERLAY__ENABLED: "false",
    JARVIS__UI__ORB_STYLE: "none",
    JARVIS_VOICE: "0",
    JARVIS_DESKTOP_BENCH_PORT: String(port),
    JARVIS_DESKTOP_BENCH_MODE: "fastboot",
    // The window of the product is its own process; the backend builds beside its start.
    DODAIOS_DESKTOP_SHELL: "electron",
  };
  return spawn(python, [path.join(REPO, "scripts", "_desktop_boot_driver.py")], {
    cwd: REPO,
    env,
    stdio: ["ignore", log, log],
    windowsHide: true,
  });
}

async function stopBackend(child) {
  if (child.exitCode !== null) return;
  child.kill();
  for (let i = 0; i < 100 && child.exitCode === null; i += 1) await sleep(50);
  if (child.exitCode === null) child.kill("SIGKILL");
}

function post(port, route, body = {}) {
  const payload = Buffer.from(JSON.stringify(body));
  return new Promise((resolve) => {
    const request = http.request(
      {
        host: "127.0.0.1", port, path: route, method: "POST", timeout: 30000,
        headers: {
          Origin: `http://127.0.0.1:${port}`,
          "Content-Type": "application/json",
          "Content-Length": payload.length,
        },
      },
      (response) => {
        response.resume();
        resolve(response.statusCode);
      },
    );
    request.on("error", () => resolve(0));
    request.on("timeout", () => {
      request.destroy();
      resolve(0);
    });
    request.end(payload);
  });
}

// A profile that was never opened shows the set-up dialog over the app, and a
// seeded one has project folders nobody connected yet, so the sidebar would
// list none of its coding threads. Finish the set-up and connect the folders
// once per profile, so a start is measured as a person's start is.
async function finishSetUp(root, opts, run) {
  const port = await freePort();
  const backend = startBackend(root, port, opts.python);
  try {
    while (!(await healthy(port))) {
      if (backend.exitCode !== null) throw new Error(`The backend exited; see ${path.join(root, "server.log")}`);
      await sleep(20);
    }
    for (const step of ["accept-terms", "acknowledge-wake-word", "complete", "tour-complete"]) {
      const status = await post(port, `/api/onboarding/${step}`);
      if (status !== 200) throw new Error(`Set-up step ${step} answered ${status}`);
    }
    // The seeded threads work in the folders they were seeded with, so those
    // are the ones to connect, not their copies in this run's profile.
    const seed = path.join(root, "seed.json");
    const folders = fs.existsSync(seed) ? JSON.parse(fs.readFileSync(seed, "utf8")).projects || [] : [];
    for (const folder of folders.filter((entry) => fs.existsSync(entry))) {
      const name = path.basename(folder);
      const status = await post(port, "/api/chat-library/projects", { path: folder, name });
      if (status < 200 || status >= 300) throw new Error(`Connecting ${name} answered ${status}`);
    }
    if (run) await run(port);
  } finally {
    await stopBackend(backend);
  }
}

const IN_PAGE_OBSERVERS = () => {
  window.__bench = { long: 0 };
  new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) window.__bench.long += entry.duration;
  }).observe({ type: "longtask", buffered: true });
};

async function measure(root, profileDir, opts, chromium) {
  const port = await freePort();
  const t0 = Date.now();
  const backend = startBackend(root, port, opts.python);
  const marks = {};
  let context;
  try {
    while (!(await healthy(port))) {
      if (backend.exitCode !== null) throw new Error(`The backend exited; see ${path.join(root, "server.log")}`);
      await sleep(10);
    }
    marks.serving = Date.now() - t0;
    await sleep(opts.shellDelay);
    context = await chromium.launchPersistentContext(profileDir, {});
    const page = context.pages()[0] || (await context.newPage());
    if (opts.cpu > 1) {
      const session = await context.newCDPSession(page);
      await session.send("Emulation.setCPUThrottlingRate", { rate: opts.cpu });
    }
    await page.addInitScript(IN_PAGE_OBSERVERS);
    const reads = [];
    page.on("request", (request) => {
      request.__at = Date.now();
    });
    page.on("requestfinished", (request) => {
      const url = new URL(request.url());
      if (!url.pathname.startsWith("/api/") || request.method() !== "GET") return;
      if (["/api/health", "/api/ui/shell-painted"].includes(url.pathname)) return;
      reads.push({ path: url.pathname, at: request.__at - t0, ms: Date.now() - request.__at });
    });
    const navigated = Date.now() - t0;
    await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "commit" });
    const paint = await page.evaluate(
      () =>
        new Promise((resolve) => {
          const seen = performance.getEntriesByName("first-contentful-paint")[0];
          if (seen) return resolve(seen.startTime);
          new PerformanceObserver((list) => {
            for (const entry of list.getEntries()) {
              if (entry.name === "first-contentful-paint") resolve(entry.startTime);
            }
          }).observe({ type: "paint", buffered: true });
          setTimeout(() => resolve(-1), 20000);
        }),
    );
    marks.firstPaint = paint < 0 ? null : Math.round(navigated + paint);
    await page
      .waitForFunction(() => {
        const appRoot = document.getElementById("root");
        return appRoot && appRoot.childElementCount > 0 && !document.getElementById("jarvis-boot-splash");
      }, null, { timeout: 90000 })
      .catch(() => {});
    marks.appMounted = Date.now() - t0;
    await page.waitForSelector("textarea, [contenteditable='true']", { timeout: 90000 }).catch(() => {});
    marks.composer = Date.now() - t0;
    await sleep(Math.max(0, 15000 - (Date.now() - t0 - navigated)));
    const page15 = await page.evaluate(() => ({
      long: Math.round(window.__bench ? window.__bench.long : 0),
      nodes: document.getElementsByTagName("*").length,
    }));
    marks.longTasks = page15.long;
    marks.domNodes = page15.nodes;
    const first = new Map();
    for (const read of reads.sort((a, b) => a.at - b.at)) {
      if (!first.has(read.path) && read.at - navigated <= 10000) first.set(read.path, read);
    }
    const burst = [...first.values()];
    const sorted = burst.map((read) => read.ms).sort((a, b) => a - b);
    marks.burstEnd = burst.reduce((end, read) => Math.max(end, read.at + read.ms), 0);
    marks.burstReads = burst.length;
    marks.apiP50 = sorted[Math.floor(sorted.length / 2)] ?? null;
    marks.apiP90 = sorted[Math.floor(sorted.length * 0.9)] ?? null;
    marks.apiMax = sorted[sorted.length - 1] ?? null;
    const log = fs.readFileSync(path.join(root, "server.log"), "utf8");
    const interactive = /APP_INTERACTIVE_MS=([\d.]+)/.exec(log);
    marks.interactive = interactive ? Math.round(Number(interactive[1])) : null;
  } finally {
    if (context) await context.close().catch(() => {});
    await stopBackend(backend);
  }
  return marks;
}

function prepare(base, name, opts) {
  const root = path.join(base, name);
  fs.rmSync(root, { recursive: true, force: true });
  fs.rmSync(`${root}-browser`, { recursive: true, force: true });
  if (opts.profile) fs.cpSync(opts.profile, root, { recursive: true });
  else fs.mkdirSync(root, { recursive: true });
  return root;
}

const KEYS = [
  "serving", "interactive", "firstPaint", "appMounted", "composer", "burstEnd", "burstReads",
  "apiP50", "apiP90", "apiMax", "longTasks", "domNodes",
];

function median(values) {
  const sorted = values.filter((value) => typeof value === "number").sort((a, b) => a - b);
  return sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
}

async function main() {
  const opts = options(process.argv.slice(2));
  if (opts.repo) REPO = path.resolve(opts.repo);
  opts.python = opts.python || process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  const { chromium } = playwright();
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "dodaios-start-bench-"));
  const runs = [];
  try {
    let root = "";
    for (let run = 0; run < opts.runs; run += 1) {
      if (opts.mode === "cold" || run === 0) {
        root = prepare(base, opts.mode === "cold" ? `run${run}` : "warm", opts);
        await finishSetUp(root, opts);
      }
      if (opts.mode === "warm" && run === 0) await measure(root, `${root}-browser`, opts, chromium);
      const marks = await measure(root, `${root}-browser`, opts, chromium);
      runs.push(marks);
      console.log(`run ${run + 1}: ` + KEYS.map((key) => `${key}=${marks[key]}`).join(" "));
    }
  } finally {
    fs.rmSync(base, { recursive: true, force: true });
  }
  const medians = Object.fromEntries(KEYS.map((key) => [key, median(runs.map((marks) => marks[key]))]));
  console.log(`median of ${runs.length} (${opts.mode}, shell delay ${opts.shellDelay} ms, cpu x${opts.cpu}):`);
  for (const key of KEYS) console.log(`  ${key.padEnd(12)} ${medians[key]}`);
  if (opts.json) {
    const report = { mode: opts.mode, shellDelay: opts.shellDelay, cpu: opts.cpu, profile: Boolean(opts.profile), runs, medians };
    fs.writeFileSync(opts.json, JSON.stringify(report, null, 2));
  }
}

module.exports = { finishSetUp, playwright };

if (require.main === module) main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
