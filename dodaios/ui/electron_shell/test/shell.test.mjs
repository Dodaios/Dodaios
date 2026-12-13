import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const {
  sanitizeChromeUserAgent,
  isAllowedWebUrl,
  shouldOpenAsAuthPopup,
} = require("../user_agent.js");
const { createControlServer } = require("../control_server.js");

test("sanitizeChromeUserAgent removes Electron and Dodaios tokens", () => {
  const raw =
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Dodaios/1.0.0 Chrome/145.0.0.0 Electron/45.6.1 Safari/537.36";
  const cleaned = sanitizeChromeUserAgent(raw);
  assert.ok(!cleaned.includes("Electron/"), cleaned);
  assert.ok(!cleaned.includes("Dodaios/"), cleaned);
  assert.ok(cleaned.includes("Chrome/145.0.0.0"), cleaned);
  assert.ok(cleaned.includes("Safari/537.36"), cleaned);
});

test("isAllowedWebUrl permits http/https and rejects unsafe schemes", () => {
  assert.equal(isAllowedWebUrl("https://example.com/path?a=1"), true);
  assert.equal(isAllowedWebUrl("http://127.0.0.1:5173/"), true);
  assert.equal(isAllowedWebUrl("javascript:alert(1)"), false);
  assert.equal(isAllowedWebUrl("file:///etc/passwd"), false);
  assert.equal(isAllowedWebUrl("data:text/html,<h1>x</h1>"), false);
  assert.equal(isAllowedWebUrl("chrome://settings"), false);
  assert.equal(isAllowedWebUrl(""), false);
});

test("shouldOpenAsAuthPopup detects OAuth providers and sized popups", () => {
  assert.equal(shouldOpenAsAuthPopup("https://accounts.google.com/o/oauth2/v2/auth", ""), true);
  assert.equal(shouldOpenAsAuthPopup("https://github.com/login/oauth/authorize", ""), true);
  assert.equal(shouldOpenAsAuthPopup("https://example.com/page", "width=500,height=600"), true);
  assert.equal(shouldOpenAsAuthPopup("https://example.com/article", ""), false);
});

test("createControlServer enforces token auth and routes JSON requests", async () => {
  const received = [];
  const srv = createControlServer({
    token: "secret-token-123",
    handlers: {
      "GET /ping": () => ({ ok: true, pong: 1 }),
      "POST /echo": (body) => {
        received.push(body);
        return { ok: true, echoed: body };
      },
    },
  });
  const listening = await srv.listen();

  try {
    // Unauthorized request must fail with 401
    const unauth = await fetch(`${listening.url}/ping`);
    assert.equal(unauth.status, 401);

    // Wrong token must fail with 401
    const wrong = await fetch(`${listening.url}/ping`, {
      headers: { "X-Dodaios-Shell-Token": "wrong-token" },
    });
    assert.equal(wrong.status, 401);

    // Valid GET succeeds
    const ping = await fetch(`${listening.url}/ping`, {
      headers: { "X-Dodaios-Shell-Token": "secret-token-123" },
    });
    assert.equal(ping.status, 200);
    assert.deepEqual(await ping.json(), { ok: true, pong: 1 });

    // Valid POST parses JSON body
    const echo = await fetch(`${listening.url}/echo`, {
      method: "POST",
      headers: {
        "X-Dodaios-Shell-Token": "secret-token-123",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ surface: "ide-browser" }),
    });
    assert.equal(echo.status, 200);
    assert.deepEqual(await echo.json(), { ok: true, echoed: { surface: "ide-browser" } });
    assert.deepEqual(received, [{ surface: "ide-browser" }]);

    // Unknown route returns 404
    const missing = await fetch(`${listening.url}/nope`, {
      headers: { "X-Dodaios-Shell-Token": "secret-token-123" },
    });
    assert.equal(missing.status, 404);
  } finally {
    await srv.close();
  }
});

test("the application menu keeps every default entry except Electron's own zoom", () => {
  const { appMenuTemplate, menuRoles, ZOOM_ROLES } = require("../app_menu.js");
  for (const platform of ["win32", "darwin", "linux"]) {
    const roles = menuRoles(appMenuTemplate(platform));
    // Electron's zoom accelerators would zoom off the app's ladder whenever
    // the page leaves Ctrl/Cmd + Plus alone; the page owns window zoom.
    assert.deepEqual(roles.filter((role) => ZOOM_ROLES.has(role)), [], platform);
    for (const kept of ["filemenu", "editmenu", "windowmenu", "reload", "toggledevtools", "togglefullscreen"]) {
      assert.ok(roles.includes(kept), `${platform} lost ${kept}`);
    }
    // A Mac app without the app menu loses Cmd+Q and Hide.
    assert.equal(roles.includes("appmenu"), platform === "darwin", platform);
  }
});


test("main shell returns to throttling after paint, timeout or navigation", async () => {
  const { EventEmitter } = require("node:events");
  const { allowStartupPaint } = require("../startup_paint.js");
  for (const reason of ["paint", "timeout", "destroyed", "navigation", "failure"]) {
    const wc = new EventEmitter();
    const calls = [];
    let timeout;
    let done;
    wc.getURL = () => reason === "navigation" ? "other" : "app";
    wc.isDestroyed = () => reason === "destroyed";
    wc.setBackgroundThrottling = (flag) => calls.push(flag);
    wc.executeJavaScript = () => {
      if (reason === "failure") return Promise.reject(Error("navigated"));
      return new Promise((resolve) => { done = resolve; });
    };
    allowStartupPaint(wc, (url) => url === "app", (fn, delay) => {
      assert.equal(delay, 45000);
      timeout = fn;
    });
    if (reason === "destroyed") wc.emit("destroyed");
    wc.emit("did-finish-load");
    if (reason === "paint" || reason === "timeout") assert.deepEqual(calls, []);
    if (reason === "timeout") timeout();
    if (reason === "navigation" || reason === "destroyed") assert.equal(done, undefined);
    done?.();
    await Promise.resolve();
    assert.deepEqual(calls, reason === "destroyed" ? [] : [true], reason);
    timeout();
    assert.equal(calls.length, reason === "destroyed" ? 0 : 1);
  }
});


test("only the current idle renderer receives normal scheduling", () => {
  const { normalizeIdleRenderer } = require("../startup_paint.js");
  const calls = [];
  let pid = 123456;
  let priority = 19;
  const os = {
    constants: { priority: { PRIORITY_LOW: 19, PRIORITY_NORMAL: 0 } },
    getPriority: () => priority,
    setPriority: (...args) => calls.push(args),
  };
  const contents = { isDestroyed: () => false, getOSProcessId: () => pid };
  normalizeIdleRenderer(contents, os);
  for (priority of [-7, 0, 10]) normalizeIdleRenderer(contents, os);
  priority = 19;
  for (pid of [0, -1, process.pid]) normalizeIdleRenderer(contents, os);
  pid = 123456;
  os.getPriority = () => { pid++; return 19; };
  normalizeIdleRenderer(contents, os);
  os.getPriority = () => { throw Error("process exited"); };
  normalizeIdleRenderer(contents, os);
  assert.deepEqual(calls, [[123456, 0]]);
});
