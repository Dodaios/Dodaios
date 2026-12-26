import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);

function loadMainWithFakeElectron(envOverrides = {}) {
  const Module = require("node:module");
  const origLoad = Module._load;
  const savedEnv = {};
  const applied = {
    DODAIOS_SHELL_TEST_IMPORT_ONLY: "1",
    DODAIOS_APP_URL: "http://127.0.0.1:47821",
    DODAIOS_SESSION_TOKEN: "test-session-token",
    DODAIOS_BROKER_TOKEN: "test-broker-token",
    ...envOverrides,
  };
  for (const [k, v] of Object.entries(applied)) {
    savedEnv[k] = process.env[k];
    process.env[k] = v;
  }

  const state = {
    windows: [],
    views: [],
    loadCalls: [],
    nextLoadError: null,
    executedJs: [],
    protocolLines: [],
  };

  class Emitter {
    constructor() {
      this._handlers = new Map();
    }
    on(ev, fn) {
      if (!this._handlers.has(ev)) this._handlers.set(ev, []);
      this._handlers.get(ev).push(fn);
    }
    once(ev, fn) {
      const wrapped = (...args) => {
        const list = this._handlers.get(ev) || [];
        this._handlers.set(
          ev,
          list.filter((item) => item !== wrapped),
        );
        fn(...args);
      };
      this.on(ev, wrapped);
    }
    emit(ev, ...args) {
      const list = [...(this._handlers.get(ev) || [])];
      for (const fn of list) fn(...args);
    }
  }

  class FakeWebContents extends Emitter {
    constructor() {
      super();
      this._destroyed = false;
      this._url = "about:blank";
    }
    isDestroyed() {
      return this._destroyed;
    }
    getURL() {
      return this._url;
    }
    setBackgroundThrottling() {}
    setWindowOpenHandler() {}
    send() {}
    executeJavaScript(code) {
      state.executedJs.push(code);
      return Promise.resolve();
    }
    loadURL(url) {
      state.loadCalls.push(url);
      if (state.nextLoadError) {
        const err = state.nextLoadError;
        state.nextLoadError = null;
        return Promise.reject(err);
      }
      this._url = url;
      return Promise.resolve();
    }
  }

  class FakeWebContentsView {
    constructor() {
      this.webContents = new FakeWebContents();
      this.bounds = null;
      this.backgroundColor = null;
      state.views.push(this);
    }
    setBounds(b) {
      this.bounds = b;
    }
    setBackgroundColor(color) {
      this.backgroundColor = color;
    }
  }

  class FakeBaseWindow extends Emitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this._destroyed = false;
      this._visible = false;
      this.showCount = 0;
      this.contentView = {
        addChildView: () => {},
        removeChildView: () => {},
      };
      state.windows.push(this);
    }
    isDestroyed() {
      return this._destroyed;
    }
    isVisible() {
      return this._visible;
    }
    isMaximized() {
      return false;
    }
    isMinimized() {
      return false;
    }
    isFocused() {
      return this._visible;
    }
    show() {
      this._visible = true;
      this.showCount += 1;
    }
    getContentSize() {
      return [1280, 800];
    }
    setAppDetails() {}
  }

  const fakeElectron = {
    BaseWindow: FakeBaseWindow,
    BrowserWindow: FakeBaseWindow,
    Menu: { buildFromTemplate: () => ({ popup: () => {} }), setApplicationMenu: () => {} },
    WebContentsView: FakeWebContentsView,
    app: {
      setName: () => {},
      setAppUserModelId: () => {},
      setPath: () => {},
      commandLine: { appendSwitch: () => {} },
      whenReady: () => new Promise(() => {}),
      on: () => {},
      quit: () => {},
    },
    ipcMain: { on: () => {}, handle: () => {} },
    nativeImage: { createEmpty: () => ({}), createFromPath: () => ({ resize: () => ({}) }) },
    shell: { openExternal: () => Promise.resolve() },
    clipboard: { writeText: () => {} },
    session: {
      fromPartition: () => ({
        getUserAgent: () => "Mozilla/5.0 Chrome/145.0.0.0 Safari/537.36",
        setUserAgent: () => {},
        setPermissionRequestHandler: () => {},
      }),
    },
  };

  const mainPath = require.resolve("../main.js");
  delete require.cache[mainPath];
  Module._load = function (request, parent, isMain) {
    if (request === "electron") return fakeElectron;
    return origLoad.call(this, request, parent, isMain);
  };
  const origWrite = process.stdout.write.bind(process.stdout);
  process.stdout.write = (chunk, ...rest) => {
    const text = String(chunk);
    if (text.trimStart().startsWith('{"kind":')) {
      state.protocolLines.push(text);
      return true;
    }
    return origWrite(chunk, ...rest);
  };

  const mod = require("../main.js");
  const cleanup = () => {
    process.stdout.write = origWrite;
    Module._load = origLoad;
    delete require.cache[mainPath];
    for (const [k, v] of Object.entries(savedEnv)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
  };
  return { mod, state, cleanup };
}

test("shouldRetryInitialLoad matches only transient main-frame app-origin errors within 5s", () => {
  const { mod, cleanup } = loadMainWithFakeElectron();
  try {
    const appUrl = "http://127.0.0.1:47821";
    for (const code of [-102, -105, -106, -118]) {
      assert.equal(
        mod.shouldRetryInitialLoad({
          errorCode: code,
          validatedURL: "http://127.0.0.1:47821/",
          isMainFrame: true,
          bootTokenInjected: false,
          elapsedMs: 120,
          appUrl,
        }),
        true,
        `expected retry for errorCode ${code}`,
      );
    }
    // Non-transient error code (-3 ERR_ABORTED, -202 cert) must not retry
    assert.equal(
      mod.shouldRetryInitialLoad({
        errorCode: -3,
        validatedURL: "http://127.0.0.1:47821/",
        isMainFrame: true,
        bootTokenInjected: false,
        elapsedMs: 50,
        appUrl,
      }),
      false,
    );
    // Foreign origin must not retry
    assert.equal(
      mod.shouldRetryInitialLoad({
        errorCode: -102,
        validatedURL: "https://example.com/",
        isMainFrame: true,
        bootTokenInjected: false,
        elapsedMs: 50,
        appUrl,
      }),
      false,
    );
    // Subframe failure must not retry
    assert.equal(
      mod.shouldRetryInitialLoad({
        errorCode: -102,
        validatedURL: "http://127.0.0.1:47821/frame",
        isMainFrame: false,
        bootTokenInjected: false,
        elapsedMs: 50,
        appUrl,
      }),
      false,
    );
    // After bootTokenInjected must not retry
    assert.equal(
      mod.shouldRetryInitialLoad({
        errorCode: -102,
        validatedURL: "http://127.0.0.1:47821/",
        isMainFrame: true,
        bootTokenInjected: true,
        elapsedMs: 50,
        appUrl,
      }),
      false,
    );
    // Past 5s window must not retry
    assert.equal(
      mod.shouldRetryInitialLoad({
        errorCode: -102,
        validatedURL: "http://127.0.0.1:47821/",
        isMainFrame: true,
        bootTokenInjected: false,
        elapsedMs: 5000,
        appUrl,
      }),
      false,
    );
  } finally {
    cleanup();
  }
});

test("createMainWindow retries transient loopback load failure without prematurely showing error page", async () => {
  const { mod, state, cleanup } = loadMainWithFakeElectron();
  try {
    const connRefused = Object.assign(new Error("ERR_CONNECTION_REFUSED (-102)"), { errno: -102 });
    state.nextLoadError = connRefused;
    mod.createMainWindow();
    const win = state.windows[0];
    const wc = state.views[0].webContents;

    // Initial load rejected transiently -> must NOT emit protocol error line.
    await new Promise((r) => setTimeout(r, 5));
    assert.equal(state.loadCalls.length, 1);
    assert.equal(state.protocolLines.length, 0);

    // Chromium fires did-fail-load on main frame and navigates error page -> must NOT reveal yet.
    wc.emit("did-fail-load", {}, -102, "ERR_CONNECTION_REFUSED", "http://127.0.0.1:47821/", true);
    wc._url = "chrome-error://chromewebdata/";
    wc.emit("dom-ready");
    wc.emit("did-finish-load");
    assert.equal(win.showCount, 0);
    assert.equal(state.executedJs.length, 0);

    // Wait > 40ms for scheduled retry to fire.
    await new Promise((r) => setTimeout(r, 80));
    assert.equal(state.loadCalls.length, 2);
    assert.equal(wc.getURL(), "http://127.0.0.1:47821");

    // Once retry finishes loading real app origin, reveal window and inject session token.
    wc.emit("did-finish-load");
    assert.equal(win.showCount, 1);
    assert.equal(state.executedJs.length, 1);
    assert.ok(state.executedJs[0].includes("window.__JARVIS_TOKEN"));

    win.emit("closed");
  } finally {
    cleanup();
  }
});

test("createMainWindow cancels pending retry timer when window closes", async () => {
  const { mod, state, cleanup } = loadMainWithFakeElectron();
  try {
    mod.createMainWindow();
    const win = state.windows[0];
    const wc = state.views[0].webContents;
    assert.equal(state.loadCalls.length, 1);

    wc.emit("did-fail-load", {}, -118, "ERR_CONNECTION_TIMED_OUT", "http://127.0.0.1:47821/", true);
    win.emit("closed");
    wc._destroyed = true;

    await new Promise((r) => setTimeout(r, 80));
    assert.equal(state.loadCalls.length, 1);
  } finally {
    cleanup();
  }
});

test("the window is shown when the app's document arrives, before its scripts have run", () => {
  const { mod, state, cleanup } = loadMainWithFakeElectron({ DODAIOS_THEME_BG: "#101418" });
  try {
    mod.createMainWindow();
    const win = state.windows[0];
    const view = state.views[0];
    const wc = view.webContents;
    assert.equal(win.showCount, 0);
    assert.equal(view.backgroundColor, "#101418", "the view must not show white before the first frame");

    // An error page of a refused first load is not the app: stay hidden.
    wc.emit("did-navigate", {}, "chrome-error://chromewebdata/");
    assert.equal(win.showCount, 0);

    wc.emit("did-navigate", {}, "http://127.0.0.1:47821/");
    assert.equal(win.showCount, 1);

    // The later signals do not show it a second time.
    wc._url = "http://127.0.0.1:47821/";
    wc.emit("dom-ready");
    assert.equal(win.showCount, 1);

    // Close it as the app does. On Windows the start-up paint helper checks
    // the renderer's priority on a timer until the contents are gone.
    win.emit("closed");
    wc._destroyed = true;
    wc.emit("destroyed");
  } finally {
    cleanup();
  }
});
