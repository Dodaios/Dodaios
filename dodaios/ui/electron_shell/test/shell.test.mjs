import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const {
  sanitizeChromeUserAgent,
  isAllowedWebUrl,
  shouldOpenAsAuthPopup,
  browserDisplayName,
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

test("browserDisplayName names the default browser on every platform", () => {
  assert.equal(browserDisplayName("Google Chrome"), "Google Chrome");
  assert.equal(browserDisplayName("google-chrome.desktop"), "Google Chrome");
  assert.equal(browserDisplayName("org.mozilla.firefox.desktop"), "Firefox");
  assert.equal(browserDisplayName("brave_browser.desktop"), "Brave Browser");
  assert.equal(browserDisplayName(""), "");
  assert.equal(browserDisplayName(undefined), "");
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

test("buildAnnotationOverlayScript builds valid injectable JS with nonce and labels", () => {
  const { buildAnnotationOverlayScript } = require("../annotation_overlay.js");
  assert.throws(() => buildAnnotationOverlayScript({}), /channelPrefix/);
  const script = buildAnnotationOverlayScript({
    channelPrefix: "__DODAIOS_ANNOT_deadbeef__",
    initialAnnotations: [{ id: "a1", number: 1, kind: "element", url: "http://localhost:5173/", comment: "Fix padding" }],
    active: true,
    labels: { save: "Speichern" },
  });
  assert.ok(script.includes("__DODAIOS_ANNOT_deadbeef__"));
  assert.ok(script.includes("Speichern"));
  // Verify syntax is valid JS without executing DOM code.
  assert.doesNotThrow(() => new Function(script));
});

test("BrowserSurfaceManager.hideAllSurfaces detaches views while keeping tabs and clamps bounds", () => {
  const Module = require("node:module");
  const origLoad = Module._load;
  const createdViews = [];

  class FakeWebContents {
    constructor() {
      this._destroyed = false;
      this._url = "about:blank";
      this._zoom = 1.0;
      this._listeners = new Map();
    }
    isDestroyed() { return this._destroyed; }
    getUserAgent() { return "Mozilla/5.0 Chrome/145.0.0.0 Electron/45.6.1 Safari/537.36"; }
    setUserAgent() {}
    getURL() { return this._url; }
    getZoomFactor() { return this._zoom; }
    setZoomFactor(z) { this._zoom = z; }
    canGoBack() { return false; }
    canGoForward() { return false; }
    loadURL(url) { this._url = url; return Promise.resolve(); }
    setWindowOpenHandler() {}
    on(ev, fn) { this._listeners.set(ev, fn); }
    setBackgroundThrottling(flag) { this.throttled = flag; }
    close() { this._destroyed = true; }
  }

  class FakeWebContentsView {
    constructor() {
      this.webContents = new FakeWebContents();
      this.bounds = null;
      this.visible = null;
      createdViews.push(this);
    }
    setBounds(b) { this.bounds = b; }
    setVisible(v) { this.visible = v; }
  }

  const fakeElectron = {
    BrowserWindow: class {},
    Menu: { buildFromTemplate: () => ({ popup: () => {} }) },
    WebContentsView: FakeWebContentsView,
    clipboard: { writeText: () => {} },
    session: {
      fromPartition: () => ({
        getUserAgent: () => "Mozilla/5.0 Chrome/145.0.0.0 Safari/537.36",
        setUserAgent: () => {},
        setPermissionRequestHandler: () => {},
      }),
    },
    shell: { openExternal: () => Promise.resolve() },
  };

  const managerPath = require.resolve("../browser_manager.js");
  delete require.cache[managerPath];
  Module._load = function (request, parent, isMain) {
    if (request === "electron") return fakeElectron;
    return origLoad.call(this, request, parent, isMain);
  };

  try {
    const { BrowserSurfaceManager } = require("../browser_manager.js");
    const attached = new Set();
    const hostWindow = {
      isDestroyed: () => false,
      getContentSize: () => [1200, 800],
      contentView: {
        addChildView: (v) => attached.add(v),
        removeChildView: (v) => attached.delete(v),
      },
    };
    const mainView = {
      webContents: { isDestroyed: () => false, getZoomFactor: () => 1.0 },
    };
    const mgr = new BrowserSurfaceManager(hostWindow, mainView);
    mgr.ensureSurface("ide-browser", { url: "https://github.com/" });
    mgr.setBounds(
      "ide-browser",
      { x: 700, y: 120, width: 800, height: 900 },
      { visible: true, occluded: false },
    );

    assert.equal(attached.size, 1);
    assert.deepEqual(createdViews[0].bounds, { x: 700, y: 120, width: 500, height: 680 });
    assert.equal(createdViews[0].visible, true);
    // The page is on screen, so its loading spinners must keep turning.
    assert.equal(createdViews[0].webContents.throttled, false);

    // Reload / navigation hides all views without closing open tabs.
    const res = mgr.hideAllSurfaces();
    assert.deepEqual(res, { ok: true });
    assert.equal(attached.size, 0);
    assert.equal(createdViews[0].visible, false);
    assert.equal(createdViews[0].webContents.throttled, true);

    const snap = mgr.getSurfaceSnapshot("ide-browser");
    assert.equal(snap.visible, false);
    assert.equal(snap.occluded, false);
    assert.equal(snap.tabs.length, 1);
    assert.equal(snap.url, "https://github.com/");

    // Closing the last tab and navigating afterwards opens a fresh tab instead of failing.
    const tabId = snap.tabs[0].id;
    const closed = mgr.closeTab("ide-browser", tabId);
    assert.equal(closed.ok, true);
    assert.equal(closed.state.tabs.length, 0);
    const nav = mgr.navigate("ide-browser", "https://duckduckgo.com/?q=test");
    assert.equal(nav.ok, true);
    assert.equal(nav.state.tabs.length, 1);
    assert.equal(nav.state.url, "https://duckduckgo.com/?q=test");
  } finally {
    Module._load = origLoad;
    delete require.cache[managerPath];
  }
});

test("app_identity applies Windows AUMID and per-window setAppDetails before show", () => {
  const {
    readDesktopIdentity,
    applyProcessIdentity,
    buildWindowsAppDetails,
    applyWindowIdentity,
  } = require("../app_identity.js");

  const identity = readDesktopIdentity({
    DODAIOS_WINDOW_TITLE: "Dodaios",
    DODAIOS_APP_NAME: "Dodaios",
    DODAIOS_APP_USER_MODEL_ID: "PersonalJarvis.PersonalJarvis",
    DODAIOS_RELAUNCH_COMMAND: '"C:\\Python311\\pythonw.exe" -m dodaios.ui.web.launcher',
    DODAIOS_RELAUNCH_DISPLAY_NAME: "Dodaios",
    DODAIOS_ICON_PATH: "C:\\icons\\dodaios.ico",
  });

  const calls = [];
  const fakeApp = {
    setName: (name) => calls.push(["setName", name]),
    setAppUserModelId: (id) => calls.push(["setAppUserModelId", id]),
  };
  applyProcessIdentity(fakeApp, identity, "win32");
  assert.deepEqual(calls, [
    ["setName", "Dodaios"],
    ["setAppUserModelId", "PersonalJarvis.PersonalJarvis"],
  ]);

  const details = buildWindowsAppDetails(identity, { existsSync: () => true });
  assert.deepEqual(details, {
    appId: "PersonalJarvis.PersonalJarvis",
    appIconPath: "C:\\icons\\dodaios.ico",
    appIconIndex: 0,
    relaunchCommand: '"C:\\Python311\\pythonw.exe" -m dodaios.ui.web.launcher',
    relaunchDisplayName: "Dodaios",
  });

  const detailsMissingIcon = buildWindowsAppDetails(identity, { existsSync: () => false });
  assert.deepEqual(detailsMissingIcon, {
    appId: "PersonalJarvis.PersonalJarvis",
    relaunchCommand: '"C:\\Python311\\pythonw.exe" -m dodaios.ui.web.launcher',
    relaunchDisplayName: "Dodaios",
  });

  let stamped = null;
  const fakeWin = { setAppDetails: (d) => { stamped = d; } };
  assert.equal(
    applyWindowIdentity(fakeWin, identity, { platform: "win32", existsSync: () => true }),
    true,
  );
  assert.deepEqual(stamped, details);
  assert.equal(
    applyWindowIdentity(fakeWin, identity, { platform: "darwin", existsSync: () => true }),
    false,
  );
});

test("app_identity applies Linux WM_CLASS/desktop name and macOS Dock icon", () => {
  const {
    readDesktopIdentity,
    applyProcessIdentity,
    applyMacDockIcon,
  } = require("../app_identity.js");

  const linuxIdentity = readDesktopIdentity({
    DODAIOS_APP_NAME: "Dodaios Dev",
    DODAIOS_LINUX_WM_CLASS: "dodaios-dev",
    DODAIOS_LINUX_DESKTOP_NAME: "dodaios-dev.desktop",
  });
  const linuxCalls = [];
  const linuxApp = {
    setName: (name) => linuxCalls.push(["setName", name]),
    setDesktopName: (name) => linuxCalls.push(["setDesktopName", name]),
    commandLine: {
      hasSwitch: () => false,
      appendSwitch: (k, v) => linuxCalls.push(["appendSwitch", k, v]),
    },
  };
  applyProcessIdentity(linuxApp, linuxIdentity, "linux");
  assert.deepEqual(linuxCalls, [
    ["setName", "Dodaios Dev"],
    ["appendSwitch", "class", "dodaios-dev"],
    ["setDesktopName", "dodaios-dev.desktop"],
  ]);

  const macIdentity = readDesktopIdentity({
    DODAIOS_APP_NAME: "Dodaios",
    DODAIOS_ICON_PATH: "/app/dodaios.png",
  });
  const dockIcons = [];
  const macApp = { dock: { setIcon: (img) => dockIcons.push(img) } };
  const fakeNativeImage = {
    createFromPath: (p) => ({ path: p, isEmpty: () => false }),
  };
  assert.equal(
    applyMacDockIcon(macApp, fakeNativeImage, macIdentity, {
      platform: "darwin",
      existsSync: () => true,
    }),
    true,
  );
  assert.equal(dockIcons.length, 1);
  assert.equal(dockIcons[0].path, "/app/dodaios.png");
  assert.equal(
    applyMacDockIcon(macApp, fakeNativeImage, macIdentity, {
      platform: "win32",
      existsSync: () => true,
    }),
    false,
  );
});


test("Windows disables the occlusion tracker that freezes visible spinners", () => {
  const { disableFalseWindowOcclusion } = require("../startup_paint.js");
  const calls = [];
  const commandLine = {
    getSwitchValue: () => "ExistingFeature",
    appendSwitch: (name, value) => calls.push([name, value]),
  };
  assert.equal(disableFalseWindowOcclusion(commandLine, "win32"), true);
  assert.deepEqual(calls, [["disable-features", "ExistingFeature,CalculateNativeWinOcclusion"]]);
  assert.equal(disableFalseWindowOcclusion({ appendSwitch: () => {} }, "darwin"), false);
  assert.equal(calls.length, 1);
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

test("focusOrReopenMainWindow unhides, deminiaturizes, and steals focus on macOS", () => {
  const { focusOrReopenMainWindow } = require("../window_lifecycle.js");
  const calls = [];
  let minimized = true;
  const fakeApp = {
    show: () => calls.push("app.show"),
    focus: (opts) => calls.push(["app.focus", opts]),
  };
  const fakeWin = {
    isDestroyed: () => false,
    isMinimized: () => minimized,
    restore: () => {
      minimized = false;
      calls.push("win.restore");
    },
    show: () => calls.push("win.show"),
    focus: () => calls.push("win.focus"),
  };

  const res = focusOrReopenMainWindow({
    app: fakeApp,
    getMainWindow: () => fakeWin,
    createMainWindow: () => calls.push("createMainWindow"),
    layoutMainView: () => calls.push("layoutMainView"),
    isQuitting: () => false,
    platform: "darwin",
  });

  assert.deepEqual(res, { ok: true, focused: true });
  assert.deepEqual(calls, [
    "app.show",
    "win.restore",
    "win.show",
    ["app.focus", { steal: true }],
    "win.focus",
    "layoutMainView",
  ]);
});

test("focusOrReopenMainWindow recreates a closed main window and refuses while quitting", () => {
  const { focusOrReopenMainWindow } = require("../window_lifecycle.js");
  const calls = [];
  let currentWin = null;
  const fakeApp = {
    show: () => calls.push("app.show"),
    focus: (opts) => calls.push(["app.focus", opts]),
  };
  const createMainWindow = () => {
    calls.push("createMainWindow");
    currentWin = {
      isDestroyed: () => false,
      isMinimized: () => false,
      show: () => calls.push("win.show"),
      focus: () => calls.push("win.focus"),
    };
  };

  const reopened = focusOrReopenMainWindow({
    app: fakeApp,
    getMainWindow: () => currentWin,
    createMainWindow,
    layoutMainView: () => calls.push("layoutMainView"),
    isQuitting: () => false,
    platform: "darwin",
  });

  assert.deepEqual(reopened, { ok: true, focused: true, reopened: true });
  assert.deepEqual(calls, [
    "createMainWindow",
    "app.show",
    "win.show",
    ["app.focus", { steal: true }],
    "win.focus",
    "layoutMainView",
  ]);

  calls.length = 0;
  currentWin = null;
  const quitting = focusOrReopenMainWindow({
    app: fakeApp,
    getMainWindow: () => currentWin,
    createMainWindow,
    layoutMainView: () => calls.push("layoutMainView"),
    isQuitting: () => true,
    platform: "darwin",
  });
  assert.deepEqual(quitting, { ok: false, focused: false, reason: "quitting" });
  assert.deepEqual(calls, []);

  // If createMainWindow fails to produce a live window, return no_window honestly.
  const failed = focusOrReopenMainWindow({
    app: fakeApp,
    getMainWindow: () => null,
    createMainWindow: () => {},
    layoutMainView: () => calls.push("layoutMainView"),
    isQuitting: () => false,
    platform: "darwin",
  });
  assert.deepEqual(failed, { ok: false, focused: false, reason: "no_window" });
});

test("focusOrReopenMainWindow skips macOS app.show/steal on non-darwin platforms", () => {
  const { focusOrReopenMainWindow } = require("../window_lifecycle.js");
  const calls = [];
  const fakeApp = {
    show: () => calls.push("app.show"),
    focus: (opts) => calls.push(["app.focus", opts]),
  };
  const fakeWin = {
    isDestroyed: () => false,
    isMinimized: () => false,
    show: () => calls.push("win.show"),
    focus: () => calls.push("win.focus"),
  };

  const res = focusOrReopenMainWindow({
    app: fakeApp,
    getMainWindow: () => fakeWin,
    createMainWindow: () => calls.push("createMainWindow"),
    layoutMainView: () => calls.push("layoutMainView"),
    isQuitting: () => false,
    platform: "win32",
  });

  assert.deepEqual(res, { ok: true, focused: true });
  assert.deepEqual(calls, ["win.show", "win.focus", "layoutMainView"]);
});

test("createControlServer rejects prototype routes", async () => {
  const srv = createControlServer({
    token: "secret-token-456",
    handlers: { "GET /health": () => ({ ok: true }) },
  });
  const listening = await srv.listen();
  try {
    const res = await fetch(`${listening.url}/toString`, {
      headers: { "X-Dodaios-Shell-Token": "secret-token-456" },
    });
    assert.equal(res.status, 404);
  } finally {
    await srv.close();
  }
});
