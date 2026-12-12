#!/usr/bin/env node
/**
 * Whole-app zoom, checked with real operating-system input in the real
 * Electron desktop shell, on whatever OS this runs on.
 *
 * 1. Bundles `harness.ts` (the app's own `useAppZoom` and its modules) with
 *    the frontend's esbuild and serves it on loopback.
 * 2. Starts `dodaios/ui/electron_shell` (main.js, preload, application menu)
 *    with that page as the app.
 * 3. Sends each gesture through `os_input.py` at the OS level, the way a
 *    physical mouse and keyboard do, and reads back through the DevTools
 *    protocol which level the app chose and the zoom the engine really drew.
 *
 * The gestures are the ones a person uses, with Chrome's keys per platform:
 * Ctrl (Cmd on a Mac) + `=` / `-` / `0`, Ctrl + wheel, the wheel held down
 * while it turns, a wheel click followed by a turn, plain scrolling, and the
 * keys and wheel with app zoom switched off (nothing may zoom then, which also
 * proves the shell's own menu no longer zooms).
 *
 * Usage: node scripts/ci/app_zoom_input/run.mjs [--report FILE] [--summary FILE]
 * Needs: `npm ci` in dodaios/ui/web/frontend and in dodaios/ui/electron_shell
 * (with the Electron binary), Python 3, and a display (xvfb-run on Linux).
 *
 * Exit codes: 0 all gestures zoomed as expected; 1 a gesture failed;
 * 3 the OS refused synthetic input altogether (nothing could be checked).
 */
import { spawn, execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "../../..");
const FRONTEND = path.join(ROOT, "dodaios/ui/web/frontend");
const SHELL = path.join(ROOT, "dodaios/ui/electron_shell");
const PYTHON = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const MAC = process.platform === "darwin";
/** Chrome's zoom modifier for the keys: Cmd on a Mac, Ctrl elsewhere. */
const MOD = MAC ? "cmd" : "ctrl";

function arg(name) {
  const at = process.argv.indexOf(name);
  return at > 0 ? process.argv[at + 1] : null;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

async function buildHarness(outDir) {
  const requireFrontend = createRequire(path.join(FRONTEND, "package.json"));
  const esbuild = requireFrontend("esbuild");
  await esbuild.build({
    entryPoints: [path.join(HERE, "harness.ts")],
    outfile: path.join(outDir, "harness.js"),
    bundle: true,
    format: "esm",
    platform: "browser",
    target: "es2022",
    tsconfig: path.join(FRONTEND, "tsconfig.json"),
    nodePaths: [path.join(FRONTEND, "node_modules")],
    define: { "process.env.NODE_ENV": '"production"' },
    logLevel: "warning",
  });
  // Tall enough that a plain notch has something to scroll.
  fs.writeFileSync(
    path.join(outDir, "index.html"),
    `<!doctype html><html><head><meta charset="utf-8"><title>Dodaios zoom input check</title></head>
<body style="margin:0;font:16px sans-serif"><div id="probe"></div>
<div style="height:4000px;padding:24px;background:linear-gradient(#f4f4f4,#c8c8c8)">Dodaios zoom input check</div>
<script type="module" src="/harness.js"></script></body></html>`,
  );
}

function serve(dir) {
  const server = http.createServer((req, res) => {
    const name = req.url === "/" ? "index.html" : path.basename(req.url.split("?")[0]);
    const file = path.join(dir, name);
    if (!fs.existsSync(file)) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { "content-type": name.endsWith(".js") ? "text/javascript" : "text/html" });
    res.end(fs.readFileSync(file));
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

function electronBinary() {
  // Under plain Node the electron package exports the path of its binary.
  return createRequire(path.join(SHELL, "package.json"))("electron");
}

async function startShell(appUrl, cdpPort, profile) {
  const args = [SHELL];
  // CI Linux has no setuid sandbox helper; this is a test-only shell.
  if (process.platform === "linux") args.unshift("--no-sandbox");
  const child = spawn(electronBinary(), args, {
    env: {
      ...process.env,
      DODAIOS_APP_URL: appUrl,
      // Only the isolated test profile needs a loopback debugging endpoint.
      DODAIOS_ALLOW_CDP: "1",
      DODAIOS_ELECTRON_CDP_PORT: String(cdpPort),
      DODAIOS_ELECTRON_USER_DATA: profile,
      DODAIOS_ELECTRON_NO_SANDBOX: process.platform === "linux" ? "1" : "0",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stderr.on("data", (chunk) => process.env.ZOOM_CHECK_VERBOSE && process.stderr.write(chunk));
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("the Electron shell never said ready")), 60_000);
    let buffered = "";
    child.stdout.on("data", (chunk) => {
      buffered += chunk;
      if (buffered.includes('"kind":"ready"')) {
        clearTimeout(timer);
        resolve();
      }
    });
    child.once("exit", (code) => reject(new Error(`the Electron shell exited (${code})`)));
  });
  return child;
}

/** A DevTools protocol session on the page served at `appUrl`. */
async function attach(cdpPort, appUrl) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
      const page = targets.find((t) => t.type === "page" && t.url.startsWith(appUrl));
      if (page) {
        const socket = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => {
          socket.onopen = resolve;
          socket.onerror = reject;
        });
        let next = 0;
        const waiting = new Map();
        socket.onmessage = (message) => {
          const reply = JSON.parse(message.data);
          // Only answers to our own numbered requests; events carry no id.
          const done = Number.isInteger(reply?.id) ? waiting.get(reply.id) : undefined;
          if (typeof done === "function") {
            waiting.delete(reply.id);
            done(reply);
          }
        };
        const evaluate = (expression) =>
          new Promise((resolve, reject) => {
            const id = ++next;
            waiting.set(id, (reply) => {
              const result = reply.result;
              if (reply.error || result?.exceptionDetails) {
                reject(new Error(JSON.stringify(reply.error ?? result.exceptionDetails)));
              } else {
                resolve(result?.result?.value);
              }
            });
            socket.send(JSON.stringify({
              id,
              method: "Runtime.evaluate",
              params: { expression, returnByValue: true, awaitPromise: true },
            }));
          });
        return { evaluate, close: () => socket.close() };
      }
    } catch {
      // The DevTools endpoint is not up yet: try again.
    }
    await sleep(250);
  }
  throw new Error("no DevTools target for the test page");
}

function osInput(scale, steps) {
  execFileSync(PYTHON, [path.join(HERE, "os_input.py"), "--scale", String(scale), ...steps], {
    stdio: "inherit",
  });
}

const near = (a, b) => Math.abs(a - b) <= 0.02 * Math.max(1, Math.abs(b));

async function main() {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "dodaios-zoom-check-"));
  await buildHarness(work);
  const server = await serve(work);
  const appUrl = `http://127.0.0.1:${server.address().port}/`;
  const cdpPort = await freePort();
  const shell = await startShell(appUrl, cdpPort, path.join(work, "profile"));
  const page = await attach(cdpPort, appUrl);
  const probe = (call) => page.evaluate(`window.__zoomProbe.${call}`);
  const report = { platform: process.platform, arch: process.arch, scenarios: [], verdict: "pass" };

  try {
    // The page is up and the shell has answered the first zoom.
    const ready = Date.now() + 20_000;
    let state = null;
    while (Date.now() < ready) {
      state = await page.evaluate("window.__zoomProbe ? window.__zoomProbe.state() : null").catch(() => null);
      if (state?.support === "native") break;
      await sleep(200);
    }
    if (state?.support !== "native") throw new Error(`the shell never zoomed the page: ${JSON.stringify(state)}`);

    const settle = async (level) => {
      await probe(`setLevel(${level})`);
      await sleep(700);
      return probe("state()");
    };
    // At 100 % the engine draws at the screen's own scale.
    const base = await settle(1);
    const scale = base.dpr;
    report.userAgent = base.userAgent;
    report.screenScale = scale;
    const cx = base.screenX + base.outerWidth / 2;
    const cy = base.screenY + base.outerHeight / 2;
    const at = `move:${Math.round(cx)}:${Math.round(cy)}`;

    // Input reaches the window at all? (A macOS runner may refuse posted events.)
    await probe("takeSeen()");
    osInput(scale, [at, "click:left", "sleep:200"]);
    await sleep(300);
    const clicked = (await probe("takeSeen()")).some((e) => e.type === "mousedown" && e.button === 0);
    if (!clicked) {
      report.verdict = "input_refused";
      return 3;
    }

    const key = (name) => [`keydown:${MOD}`, `keydown:${name}`, `keyup:${name}`, `keyup:${MOD}`];
    // The + sign: Shift + = on the US layout the runners type with.
    const plusSign = [`keydown:${MOD}`, "keydown:shift", "keydown:equal", "keyup:equal", "keyup:shift", `keyup:${MOD}`];
    const ctrlWheel = (n) => ["keydown:ctrl", `wheel:${n}`, "keyup:ctrl"];
    const scenarios = [
      { name: `${MOD} + = zooms in`, from: 1, steps: key("equal"), expect: 1.1 },
      { name: `${MOD} + shift + = (the + sign) zooms in`, from: 1, steps: plusSign, expect: 1.1 },
      { name: `${MOD} + - zooms out`, from: 1, steps: key("minus"), expect: 0.9 },
      { name: `${MOD} + 0 goes back to the start level`, from: 1.5, steps: key("0"), expect: "start" },
      { name: "ctrl + wheel away zooms in", from: 1, steps: ctrlWheel(1), expect: 1.1, wheel: true },
      { name: "ctrl + wheel towards zooms out", from: 1, steps: ctrlWheel(-1), expect: 0.9, wheel: true },
      // Zoomed in, the engine reports a notch shrunk by the zoom and rounded.
      { name: "ctrl + wheel away at 125 %: one step in", from: 1.25, steps: ctrlWheel(1), expect: 1.5, wheel: true },
      {
        name: "wheel held down, two notches away: two steps in",
        from: 1,
        steps: ["down:middle", "sleep:150", "wheel:2", "sleep:150", "up:middle"],
        expect: 1.25,
        wheel: true,
      },
      {
        name: "wheel held down, one notch towards: one step out",
        from: 1,
        steps: ["down:middle", "sleep:150", "wheel:-1", "sleep:150", "up:middle"],
        expect: 0.9,
        wheel: true,
      },
      {
        name: "wheel clicked, then turned away: one step in",
        from: 1,
        steps: ["click:middle", "sleep:250", "wheel:1"],
        expect: 1.1,
        wheel: true,
      },
      // Past the press's grace period, so the wheel scrolls again.
      { name: "a plain notch scrolls and never zooms", from: 1, steps: ["sleep:1700", "wheel:-1"], expect: 1, scrolls: true },
      // The keys Electron's default menu answered to: nothing may zoom now.
      { name: `switched off: ${MOD} + the + sign zooms nothing`, from: 1, off: true, steps: plusSign, expect: 1 },
      { name: `switched off: ${MOD} + - zooms nothing`, from: 1, off: true, steps: key("minus"), expect: 1 },
      { name: "switched off: ctrl + wheel zooms nothing", from: 1, off: true, steps: ctrlWheel(1), expect: 1 },
    ];

    for (const scenario of scenarios) {
      const before = await settle(scenario.from);
      if (scenario.off) await probe("setEnabled(false)");
      await probe("scrollTop()");
      await probe("takeSeen()");
      osInput(scale, [at, ...scenario.steps]);
      await sleep(900);
      const after = await probe("state()");
      const seen = await probe("takeSeen()");
      if (scenario.off) await probe("setEnabled(true)");
      let expect = scenario.expect === "start" ? before.start : scenario.expect;
      const level = after.level;
      // Natural scrolling on a Mac may turn the synthetic wheel around: the
      // direction is recorded, the step count still has to be right.
      let note = "";
      if (MAC && scenario.wheel && !near(level, expect)) {
        const mirrored = { 1.1: 0.9, 0.9: 1.1, 1.25: 0.8, 1.5: 1.1 }[expect];
        if (mirrored && near(level, mirrored)) {
          note = "wheel direction reversed by the OS scroll setting";
          expect = mirrored;
        }
      }
      const drawn = after.dpr / scale;
      const checks = {
        level: near(level, expect),
        // The engine really draws at the level the app chose.
        drawn: near(drawn, after.level),
        scrolled: scenario.scrolls ? after.scrollY > 0 : true,
        delivered: seen.length > 0,
      };
      const pass = Object.values(checks).every(Boolean);
      if (!pass) report.verdict = "fail";
      report.scenarios.push({ name: scenario.name, pass, expect, level, drawn, checks, note, seen });
    }
    return report.verdict === "pass" ? 0 : 1;
  } finally {
    page.close();
    shell.kill();
    server.close();
    const reportFile = arg("--report");
    if (reportFile) fs.writeFileSync(reportFile, JSON.stringify(report, null, 2));
    const lines = [
      `### App zoom with real input: ${process.platform} ${process.arch}`,
      "",
      report.verdict === "input_refused"
        ? "The OS refused synthetic input on this runner, so nothing could be checked here."
        : `Screen scale ${report.screenScale}. Verdict: **${report.verdict}**.`,
      "",
    ];
    if (report.scenarios.length) {
      lines.push("| Gesture | Expected | App level | Engine drew | Result |", "|---|---|---|---|---|");
      for (const s of report.scenarios) {
        const result = s.pass ? "pass" : `**fail** ${JSON.stringify(s.checks)}`;
        lines.push(`| ${s.name} | ${s.expect} | ${s.level} | ${s.drawn.toFixed(3)} | ${result}${s.note ? ` (${s.note})` : ""} |`);
      }
      // What the engine reported for each failed gesture, so a failure can be
      // read from the job log alone.
      const failed = report.scenarios.filter((s) => !s.pass);
      if (failed.length) lines.push("", "Wheel events of the failed gestures (deltaY, deltaMode, wheelDeltaY, buttons, ctrl):", "");
      for (const s of failed) {
        const wheels = s.seen
          .filter((e) => e.type === "wheel")
          .map((e) => `(${e.deltaY}, ${e.deltaMode}, ${e.wheelDeltaY}, ${e.buttons}, ${e.ctrlKey})`);
        lines.push(`- ${s.name}: ${wheels.join(" ") || "none"}`);
      }
    }
    const text = lines.join("\n") + "\n";
    process.stdout.write(text);
    const summary = arg("--summary");
    if (summary) fs.appendFileSync(summary, text);
  }
}

main().then(
  (code) => process.exit(code),
  (error) => {
    console.error(error);
    process.exit(1);
  },
);
