"use strict";

const {
  BaseWindow,
  BrowserWindow,
  Menu,
  WebContentsView,
  app,
  ipcMain,
  nativeImage,
  screen,
  shell,
} = require("electron");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const {
  applyMacDockIcon,
  applyProcessIdentity,
  applyWindowIdentity,
  readDesktopIdentity,
} = require("./app_identity");
const { allowStartupPaint, disableFalseWindowOcclusion } = require("./startup_paint");
const { appMenuTemplate } = require("./app_menu");
const { BrowserSurfaceManager, clampZoom } = require("./browser_manager");
const { createControlServer } = require("./control_server");
const { browserDisplayName, isAllowedWebUrl } = require("./user_agent");
const {
  canopyBounds,
  closeHiddenWindows,
  focusOrReopenMainWindow,
  watchLauncher,
} = require("./window_lifecycle");

function envStr(name, fallback = "") {
  const value = process.env[name];
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

const APP_URL = envStr("DODAIOS_APP_URL", "http://127.0.0.1:8765");
const WINDOW_TITLE = envStr("DODAIOS_WINDOW_TITLE", "Dodaios");
const THEME_BG = envStr("DODAIOS_THEME_BG", "#0f1115");
const SESSION_TOKEN = envStr("DODAIOS_SESSION_TOKEN", "");
const BROKER_TOKEN = envStr("DODAIOS_BROKER_TOKEN", "");
const CONTROL_TOKEN =
  envStr("DODAIOS_SHELL_CONTROL_TOKEN", "") || crypto.randomBytes(24).toString("hex");
const USER_DATA_DIR = envStr("DODAIOS_ELECTRON_USER_DATA", "");
const ICON_PATH = envStr("DODAIOS_ICON_PATH", "");
const FRAMELESS = envStr("DODAIOS_FRAMELESS", "1") !== "0";
const CDP_PORT = Number(envStr("DODAIOS_ELECTRON_CDP_PORT", "0")) || 0;
const ALLOW_REMOTE_DEBUG = envStr("DODAIOS_ALLOW_CDP", "0") === "1";
const FORCE_ACCESSIBILITY = envStr("DODAIOS_FORCE_ACCESSIBILITY", "0") === "1";
const ENABLE_SPELLCHECK = envStr("DODAIOS_SPELLCHECK", "0") === "1";
const REVEAL_FALLBACK_MS = 1500;
const INITIAL_LOAD_RETRY_WINDOW_MS = 5000;
const INITIAL_LOAD_RETRY_DELAY_MS = 40;
// Chromium transient loopback connection failures (-102 ERR_CONNECTION_REFUSED,
// -105 ERR_NAME_NOT_RESOLVED, -106 ERR_INTERNET_DISCONNECTED, -118 ERR_CONNECTION_TIMED_OUT).
const TRANSIENT_LOAD_ERROR_CODES = new Set([-102, -105, -106, -118]);
const ALLOWED_DRAG_ROOTS = envStr("DODAIOS_ALLOWED_DRAG_DIRS", "")
  .split(path.delimiter)
  .filter(Boolean)
  .map((dir) => path.resolve(dir));

const APP_IDENTITY = readDesktopIdentity(process.env);
applyProcessIdentity(app, APP_IDENTITY);

if (USER_DATA_DIR) {
  app.setPath("userData", USER_DATA_DIR);
}

// Enable local-only CDP only when explicitly requested via env + valid port.
if (ALLOW_REMOTE_DEBUG && CDP_PORT > 0 && CDP_PORT < 65536) {
  app.commandLine.appendSwitch("remote-debugging-address", "127.0.0.1");
  app.commandLine.appendSwitch("remote-debugging-port", String(CDP_PORT));
}

// Chromium/OS accessibility (Windows UIA, macOS NSAccessibility) activates
// lazily when an assistive client queries it, and can also be toggled on
// demand via `POST /shell/accessibility` or `dodaiosDesktop.setAccessibility`.
// Forcing the full renderer AXTree globally serialized every DOM/animation
// tick across IPC (~7% Electron main kernel CPU + high renderer overhead).
if (FORCE_ACCESSIBILITY) {
  app.commandLine.appendSwitch("force-renderer-accessibility");
}

// On headless/CI Linux (Xvfb without GPU sandbox), honor explicit env opt-in.
if (process.platform === "linux" && envStr("DODAIOS_ELECTRON_NO_SANDBOX", "0") === "1") {
  app.commandLine.appendSwitch("no-sandbox");
  app.commandLine.appendSwitch("disable-gpu-sandbox");
}

disableFalseWindowOcclusion(app.commandLine);

function sameAppOrigin(urlStr, appUrl = APP_URL) {
  try {
    const a = new URL(urlStr);
    const b = new URL(appUrl);
    return a.origin === b.origin;
  } catch {
    return false;
  }
}

function shouldRetryInitialLoad({
  errorCode,
  validatedURL,
  isMainFrame,
  bootTokenInjected: injected,
  elapsedMs,
  appUrl = APP_URL,
}) {
  if (injected || !isMainFrame) return false;
  if (elapsedMs >= INITIAL_LOAD_RETRY_WINDOW_MS) return false;
  if (!TRANSIENT_LOAD_ERROR_CODES.has(errorCode)) return false;
  return sameAppOrigin(validatedURL, appUrl);
}

function isDragPathAllowed(filePath) {
  if (typeof filePath !== "string" || !filePath) return false;
  const resolved = path.resolve(filePath);
  if (!fs.existsSync(resolved)) return false;
  if (ALLOWED_DRAG_ROOTS.length === 0) return true;
  return ALLOWED_DRAG_ROOTS.some(
    (root) => resolved === root || resolved.startsWith(root + path.sep),
  );
}

function chromeSnapshot(win, framelessOverride = FRAMELESS) {
  const isMac = process.platform === "darwin";
  const frameless = Boolean(framelessOverride);
  const platformName = process.platform === "win32" ? "windows" : process.platform;
  return {
    ok: true,
    frameless,
    platform: platformName,
    shell: "electron",
    controls: frameless ? (isMac ? "none" : "trailing") : "none",
    maximized: win && !win.isDestroyed() ? Boolean(win.isMaximized()) : false,
  };
}

function wireWindowChrome(win, getWebContents, framelessOverride = FRAMELESS) {
  let lastKey = "";
  const broadcast = (force = false) => {
    const state = chromeSnapshot(win, framelessOverride);
    const key = `${state.frameless ? 1 : 0}:${state.controls}:${state.maximized ? 1 : 0}`;
    if (!force && key === lastKey) return state;
    lastKey = key;
    const wc = getWebContents();
    if (wc && !wc.isDestroyed()) {
      wc.send("dodaios:desktop:window-chrome", state);
    }
    return state;
  };
  for (const ev of ["maximize", "unmaximize", "restore", "enter-full-screen", "leave-full-screen"]) {
    win.on(ev, () => broadcast(false));
  }
  return broadcast;
}

let mainWindow = null;
let mainView = null;
let surfaceManager = null;
let controlServer = null;
let bootTokenInjected = false;
let isQuitting = false;
const detachedWindows = new Map();

function focusMainWindow() {
  return focusOrReopenMainWindow({
    app,
    getMainWindow: () => mainWindow,
    createMainWindow,
    layoutMainView,
    isQuitting: () => isQuitting,
    platform: process.platform,
  });
}

function emitProtocolLine(payload) {
  process.stdout.write(`${JSON.stringify(payload)}\n`);
}

function injectHostTokens(wc, includeBootToken) {
  if (!wc || wc.isDestroyed()) return;
  const currentUrl = wc.getURL();
  if (!sameAppOrigin(currentUrl)) return;
  const parts = [
    "window.__JARVIS_EMBEDDED_DESKTOP = true;",
    "window.__DODAIOS_SHELL = 'electron';",
    "window.__DODAIOS_NATIVE_TEXT_MENU = true;",
    "if (document.documentElement) document.documentElement.dataset.dodaiosShell = 'electron';",
  ];
  if (includeBootToken && SESSION_TOKEN) {
    parts.push(`window.__JARVIS_TOKEN = ${JSON.stringify(SESSION_TOKEN)};`);
  }
  if (BROKER_TOKEN) {
    parts.push(
      `Object.defineProperty(window, '__JARVIS_REALTIME_BROKER_TOKEN', {` +
        `value: ${JSON.stringify(BROKER_TOKEN)}, configurable: true, writable: false` +
        `});`,
    );
  }
  parts.push("window.dispatchEvent(new Event('jarvis-token-ready'));");
  wc.executeJavaScript(parts.join("\n")).catch(() => {
    // Page may navigate away mid-load; the next did-finish-load retries cleanly.
  });
}

function layoutMainView() {
  if (!mainWindow || mainWindow.isDestroyed() || !mainView) return;
  const [width, height] = mainWindow.getContentSize();
  mainView.setBounds({ x: 0, y: 0, width, height });
  if (surfaceManager) {
    surfaceManager.syncAllBounds();
  }
}

function attachHostTextContextMenu(wc, ownerWindow) {
  wc.on("context-menu", (_event, params) => {
    if (!params.isEditable && !params.selectionText) return;
    const template = [];
    if (params.misspelledWord && Array.isArray(params.dictionarySuggestions)) {
      for (const word of params.dictionarySuggestions.slice(0, 5)) {
        template.push({ label: word, click: () => wc.replaceMisspelling(word) });
      }
      if (template.length > 0) template.push({ type: "separator" });
    }
    if (params.isEditable) {
      template.push(
        { label: "Cut", role: "cut", enabled: Boolean(params.editFlags && params.editFlags.canCut) },
        { label: "Copy", role: "copy", enabled: Boolean(params.editFlags && params.editFlags.canCopy) },
        { label: "Paste", role: "paste", enabled: Boolean(params.editFlags && params.editFlags.canPaste) },
        { label: "Select All", role: "selectAll" },
      );
    } else {
      template.push({ label: "Copy", role: "copy" }, { label: "Select All", role: "selectAll" });
    }
    Menu.buildFromTemplate(template).popup({ window: ownerWindow });
  });
}

function windowActivitySnapshot(win) {
  if (!win || win.isDestroyed()) {
    return { visible: false, focused: false, minimized: false };
  }
  const minimized = Boolean(win.isMinimized());
  const visible = Boolean(win.isVisible()) && !minimized;
  const focused = Boolean(win.isFocused()) && visible;
  return { visible, focused, minimized };
}

function wireWindowActivity(win, getWebContents, onChange = null) {
  let lastKey = "";
  const broadcast = (force = false) => {
    const state = windowActivitySnapshot(win);
    const key = `${state.visible ? 1 : 0}${state.focused ? 1 : 0}${state.minimized ? 1 : 0}`;
    if (!force && key === lastKey) return state;
    lastKey = key;
    if (typeof onChange === "function") {
      onChange(state);
    }
    const wc = getWebContents();
    if (wc && !wc.isDestroyed()) {
      wc.send("dodaios:desktop:window-activity", state);
    }
    return state;
  };
  for (const ev of ["focus", "blur", "minimize", "restore", "hide", "show"]) {
    win.on(ev, () => broadcast(false));
  }
  return broadcast;
}

function setAccessibilityEnabled(enabled) {
  const next = Boolean(enabled);
  if (typeof app.setAccessibilitySupportEnabled === "function") {
    app.setAccessibilitySupportEnabled(next);
  }
  const current =
    typeof app.isAccessibilitySupportEnabled === "function"
      ? Boolean(app.isAccessibilitySupportEnabled())
      : next;
  return { ok: true, enabled: current };
}

function createMainWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    return;
  }
  const isMac = process.platform === "darwin";
  const winOpts = {
    width: 1360,
    height: 880,
    minWidth: 800,
    minHeight: 540,
    title: WINDOW_TITLE,
    backgroundColor: THEME_BG,
    frame: isMac ? true : !FRAMELESS,
    autoHideMenuBar: true,
    show: false,
  };
  if (isMac && FRAMELESS) {
    winOpts.titleBarStyle = "hiddenInset";
  }
  if (ICON_PATH && fs.existsSync(ICON_PATH)) {
    winOpts.icon = ICON_PATH;
  }

  const win = new BaseWindow(winOpts);
  mainWindow = win;
  applyWindowIdentity(win, APP_IDENTITY);
  const view = new WebContentsView({
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: ENABLE_SPELLCHECK,
      backgroundThrottling: false, // restored by allowStartupPaint
    },
  });
  mainView = view;
  win.contentView.addChildView(view);
  // The view is on screen before the page drew its first frame (see the
  // "did-navigate" reveal below): without this it would show white until then.
  view.setBackgroundColor?.(THEME_BG);
  layoutMainView();

  const wc = view.webContents;
  allowStartupPaint(wc, sameAppOrigin);
  attachHostTextContextMenu(wc, win);

  let revealed = false;
  let revealTimer = null;
  let initialLoadRetryTimer = null;
  const initialLoadStartedAt = Date.now();
  const clearInitialLoadRetry = () => {
    if (initialLoadRetryTimer) {
      clearTimeout(initialLoadRetryTimer);
      initialLoadRetryTimer = null;
    }
  };
  const revealMainWindow = () => {
    if (revealed) return;
    revealed = true;
    if (revealTimer) {
      clearTimeout(revealTimer);
      revealTimer = null;
    }
    if (!win.isDestroyed() && !win.isVisible()) {
      if (isMac && typeof app.show === "function") {
        app.show();
      }
      win.show();
      if (isMac && typeof app.focus === "function") {
        app.focus({ steal: true });
      }
      if (isMac && typeof win.focus === "function") {
        win.focus();
      }
      if (mainWindow === win) {
        layoutMainView();
      }
    }
  };
  const loadMainAppUrl = () => {
    if (view.webContents.isDestroyed()) return;
    view.webContents.loadURL(APP_URL).catch((err) => {
      const code = err && typeof err.errno === "number" ? err.errno : null;
      const retryable =
        !bootTokenInjected &&
        code !== null &&
        TRANSIENT_LOAD_ERROR_CODES.has(code) &&
        Date.now() - initialLoadStartedAt < INITIAL_LOAD_RETRY_WINDOW_MS;
      if (!retryable) {
        emitProtocolLine({ kind: "error", error: String(err && err.message ? err.message : err) });
      }
    });
  };
  revealTimer = setTimeout(revealMainWindow, REVEAL_FALLBACK_MS);
  if (typeof revealTimer.unref === "function") {
    revealTimer.unref();
  }
  // The app's document has arrived: its inline start screen draws on the next
  // frame. "dom-ready" comes only after the whole module graph of the entry
  // script ran, which kept the window off screen until then or for the full
  // REVEAL_FALLBACK_MS. An error page is not the app's origin and stays hidden.
  wc.on("did-navigate", (_event, url) => {
    if (revealed || !sameAppOrigin(url)) return;
    revealMainWindow();
  });
  wc.on("dom-ready", () => {
    if (revealed) return;
    if (initialLoadRetryTimer && !sameAppOrigin(wc.getURL())) return;
    revealMainWindow();
  });
  wc.on("did-fail-load", (_event, errorCode, _errorDescription, validatedURL, isMainFrame) => {
    const elapsedMs = Date.now() - initialLoadStartedAt;
    if (
      shouldRetryInitialLoad({
        errorCode,
        validatedURL,
        isMainFrame,
        bootTokenInjected,
        elapsedMs,
        appUrl: APP_URL,
      })
    ) {
      clearInitialLoadRetry();
      initialLoadRetryTimer = setTimeout(() => {
        initialLoadRetryTimer = null;
        loadMainAppUrl();
      }, INITIAL_LOAD_RETRY_DELAY_MS);
      if (typeof initialLoadRetryTimer.unref === "function") {
        initialLoadRetryTimer.unref();
      }
      return;
    }
    if (isMainFrame) {
      revealMainWindow();
    }
  });

  const surfaces = new BrowserSurfaceManager(win, view, {
    cdpPort: ALLOW_REMOTE_DEBUG ? CDP_PORT : 0,
    spellcheck: ENABLE_SPELLCHECK,
    onStateChange: (snapshot) => {
      if (!view.webContents.isDestroyed()) {
        view.webContents.send("dodaios:browser:state", snapshot);
      }
    },
    onShortcut: (payload) => {
      if (!view.webContents.isDestroyed()) {
        view.webContents.focus();
        view.webContents.send("dodaios:browser:shortcut", payload);
      }
    },
    onAnnotations: (payload) => {
      if (!view.webContents.isDestroyed()) {
        view.webContents.send("dodaios:browser:annotations", payload);
      }
    },
  });
  surfaceManager = surfaces;

  const broadcastMainActivity = wireWindowActivity(
    win,
    () => (!view.webContents.isDestroyed() ? view.webContents : null),
    (state) => {
      surfaces.setHostVisible(state.visible);
    },
  );
  const broadcastMainChrome = wireWindowChrome(
    win,
    () => (!view.webContents.isDestroyed() ? view.webContents : null),
    FRAMELESS,
  );

  keepOnApp(wc);
  // Native WebContentsView surfaces live in mainWindow.contentView above the
  // host UI. Hide them immediately on any main-frame reload/navigation or
  // renderer crash so they never linger over loading screens or other views;
  // tabs stay alive and re-attach once a mounted browser stage claims bounds.
  wc.on("did-start-navigation", (eventOrDetails, _url, isInPlaceArg, isMainFrameArg) => {
    const isMainFrame =
      typeof isMainFrameArg === "boolean"
        ? isMainFrameArg
        : Boolean(eventOrDetails && eventOrDetails.isMainFrame);
    const isInPlace =
      typeof isInPlaceArg === "boolean"
        ? isInPlaceArg
        : Boolean(eventOrDetails && eventOrDetails.isInPlace);
    if (isMainFrame && !isInPlace) {
      surfaces.hideAllSurfaces();
    }
  });
  wc.on("render-process-gone", () => {
    surfaces.hideAllSurfaces();
  });
  wc.on("did-finish-load", () => {
    if (!sameAppOrigin(wc.getURL())) {
      if (!initialLoadRetryTimer) {
        revealMainWindow();
      }
      return;
    }
    clearInitialLoadRetry();
    const first = !bootTokenInjected;
    bootTokenInjected = true;
    injectHostTokens(wc, first);
    revealMainWindow();
    broadcastMainActivity(true);
    broadcastMainChrome(true);
    const loadedPath = (() => {
      try {
        return new URL(wc.getURL()).pathname;
      } catch {
        return "";
      }
    })();
    if (first && loadedPath === "/" && Boolean(process.env.DODAIOS_SHELL_CONTROL_TOKEN) && !detachedWindows.has("quick-chat")) {
      // Prewarm the bar chat well after boot so the first click pops up
      // instantly without adding any work to the boot critical path.
      setTimeout(() => {
        if (detachedWindows.has("quick-chat") || !mainWindow || mainWindow.isDestroyed()) return;
        const { openBarChat } = require("./bar_chat");
        const fullUrl = new URL("/?view=quick-chat&solo=1", APP_URL).href;
        openBarChat({
          BrowserWindow, screen, windows: detachedWindows, title: `${WINDOW_TITLE} — Chat`,
          url: fullUrl, anchor: null, background: THEME_BG, prewarm: true,
          wireActivity: typeof wireWindowActivity === "function" ? wireWindowActivity : undefined,
          preload: path.join(__dirname, "preload.js"), keepOnApp, inject: injectHostTokens, emit: emitProtocolLine,
        });
      }, 4000).unref?.();
    }
  });

  win.on("resize", layoutMainView);
  win.on("maximize", layoutMainView);
  win.on("unmaximize", layoutMainView);
  win.on("enter-full-screen", layoutMainView);
  win.on("leave-full-screen", layoutMainView);
  win.on("closed", () => {
    clearInitialLoadRetry();
    if (revealTimer) {
      clearTimeout(revealTimer);
      revealTimer = null;
    }
    surfaces.destroyAll();
    if (surfaceManager === surfaces) {
      surfaceManager = null;
    }
    if (mainWindow === win) {
      mainWindow = null;
    }
    if (mainView === view) {
      mainView = null;
    }
    // Last: with no hidden helper left, Electron reports "window-all-closed".
    closeHiddenWindows(detachedWindows);
  });

  loadMainAppUrl();
}

function targetWindowForView(view) {
  if (view && detachedWindows.has(view)) {
    const win = detachedWindows.get(view);
    if (win && !win.isDestroyed()) return win;
  }
  return view === "canopy" ? null : mainWindow;
}

function targetWebContentsForView(view) {
  if (view && detachedWindows.has(view)) {
    const win = detachedWindows.get(view);
    if (win && !win.isDestroyed()) return win.webContents;
  }
  if (view === "canopy") return null;
  return mainView && !mainView.webContents.isDestroyed() ? mainView.webContents : null;
}

function runWindowCommand(action, view = null) {
  if (view === "quick-chat" && !detachedWindows.has(view)) {
    return { ok: false, reason: "no_window" };
  }
  const win = targetWindowForView(view);
  if (!win || win.isDestroyed()) {
    return { ok: false, reason: "no_window" };
  }
  if (view === "quick-chat" && action === "minimize") {
    win.hide();
    return { ok: true, maximized: false };
  }
  if (action === "minimize") {
    const wasMaximized = Boolean(win.isMaximized());
    win.minimize();
    return { ok: true, maximized: wasMaximized };
  }
  if (action === "maximize") {
    if (typeof win.isFullScreen === "function" && win.isFullScreen()) {
      win.setFullScreen(false);
      return { ok: true, maximized: Boolean(win.isMaximized()) };
    }
    if (win.isMaximized()) {
      win.unmaximize();
    } else {
      win.maximize();
    }
    return { ok: true, maximized: Boolean(win.isMaximized()) };
  }
  if (action === "close") {
    win.close();
    return { ok: true };
  }
  return { ok: false, reason: "unknown_action" };
}

function zoomWebContents(wc, factor) {
  if (!wc || wc.isDestroyed()) return { ok: false, reason: "no_window" };
  const clamped = clampZoom(factor);
  wc.setZoomFactor(clamped);
  // The native browser surfaces sit at page coordinates of the main window.
  if (surfaceManager && mainView && wc === mainView.webContents) {
    surfaceManager.syncAllBounds();
  }
  return { ok: true, zoom: clamped };
}

function setWindowZoom(factor, view = null) {
  return zoomWebContents(targetWebContentsForView(view), factor);
}

function recoverCampusWindow(win) {
  if (win.isDestroyed() || win.isMinimized() || win.isFullScreen() || win.isMaximized()) return;
  const bounds = canopyBounds(screen, mainWindow, win.getBounds());
  if (bounds) win.setBounds(bounds);
}

/** Never let contents that carry the preload bridge navigate to an outside page;
 * http(s) links open in the OS browser instead. */
function keepOnApp(wc) {
  wc.setWindowOpenHandler(({ url }) => {
    if (isAllowedWebUrl(url)) {
      void shell.openExternal(url);
    }
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, targetUrl) => {
    if (!sameAppOrigin(targetUrl)) {
      event.preventDefault();
      if (isAllowedWebUrl(targetUrl)) {
        void shell.openExternal(targetUrl);
      }
    }
  });
}

function openDetachedWindow(view, title, urlPath, anchor) {
  if (!view || typeof view !== "string") {
    return { ok: false, reason: "unknown_view" };
  }
  if (view === "canopy") urlPath = "/?view=canopy&solo=1";
  const fullUrl = new URL(urlPath || `/?view=${encodeURIComponent(view)}&solo=1`, APP_URL).href;
  if (view === "quick-chat") {
    const { openBarChat } = require("./bar_chat");
    return openBarChat({
      BrowserWindow, screen, windows: detachedWindows, title, url: fullUrl, anchor, background: THEME_BG,
      wireActivity: typeof wireWindowActivity === "function" ? wireWindowActivity : undefined,
      preload: path.join(__dirname, "preload.js"), keepOnApp, inject: injectHostTokens, emit: emitProtocolLine,
    });
  }
  const existing = detachedWindows.get(view);
  if (existing && !existing.isDestroyed()) {
    // Refocusing the live campus must preserve its WebRTC connection and camera.
    if (urlPath && view !== "canopy") {
      existing.loadURL(fullUrl).catch(() => {});
    }
    if (existing.isMinimized()) existing.restore();
    if (view === "canopy") recoverCampusWindow(existing);
    existing.show();
    existing.focus();
    return { ok: true, already_open: true, view };
  }
  const childOpts = {
    width: 1120,
    height: 760,
    title: title || `${WINDOW_TITLE} — ${view}`,
    backgroundColor: THEME_BG,
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: ENABLE_SPELLCHECK,
      backgroundThrottling: true,
    },
  };
  if (view === "canopy") {
    const bounds = canopyBounds(screen, mainWindow);
    Object.assign(childOpts, bounds, {
      minWidth: Math.min(720, bounds.width), minHeight: Math.min(480, bounds.height),
      frame: true, skipTaskbar: false,
    });
  }
  if (ICON_PATH && fs.existsSync(ICON_PATH)) {
    childOpts.icon = ICON_PATH;
  }
  const child = new BrowserWindow(childOpts);
  applyWindowIdentity(child, APP_IDENTITY);
  if (view === "canopy") {
    const recover = () => recoverCampusWindow(child);
    screen.on("display-removed", recover);
    child.once("closed", () => screen.removeListener("display-removed", recover));
    // A media frame must never navigate the privileged shell or spawn a second host.
    child.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    child.webContents.on("will-navigate", (event, url) => {
      if (!sameAppOrigin(url)) event.preventDefault();
    });
  } else {
    keepOnApp(child.webContents);
  }
  detachedWindows.set(view, child);
  let childRevealed = false;
  let childRevealTimer = null;
  const revealChild = () => {
    if (childRevealed) return;
    childRevealed = true;
    if (childRevealTimer) {
      clearTimeout(childRevealTimer);
      childRevealTimer = null;
    }
    if (!child.isDestroyed() && !child.isVisible()) {
      child.show();
    }
  };
  childRevealTimer = setTimeout(revealChild, REVEAL_FALLBACK_MS);
  if (typeof childRevealTimer.unref === "function") {
    childRevealTimer.unref();
  }
  child.once("ready-to-show", revealChild);
  const broadcastChildActivity = wireWindowActivity(child, () =>
    !child.isDestroyed() ? child.webContents : null,
  );
  child.webContents.on("did-finish-load", () => {
    injectHostTokens(child.webContents, false);
    revealChild();
    broadcastChildActivity(true);
  });
  child.on("closed", () => {
    if (childRevealTimer) {
      clearTimeout(childRevealTimer);
      childRevealTimer = null;
    }
    detachedWindows.delete(view);
  });
  child.loadURL(fullUrl).catch(() => {
    revealChild();
  });
  return { ok: true, view };
}

function registerIpc() {
  ipcMain.on("dodaios:desktop:start-drag", (event, filePath) => {
    if (!isDragPathAllowed(filePath)) return;
    const icon = ICON_PATH && fs.existsSync(ICON_PATH)
      ? nativeImage.createFromPath(ICON_PATH).resize({ width: 24, height: 24 })
      : nativeImage.createEmpty();
    event.sender.startDrag({ file: path.resolve(filePath), icon });
  });
  ipcMain.handle("dodaios:desktop:window-command", (_e, { action, view }) =>
    runWindowCommand(action, view),
  );
  ipcMain.handle("dodaios:desktop:get-window-chrome", (event) => {
    for (const win of detachedWindows.values()) {
      if (!win.isDestroyed() && win.webContents === event.sender) {
        return chromeSnapshot(win, false);
      }
    }
    return chromeSnapshot(mainWindow, FRAMELESS);
  });
  // The page that asks is the one zoomed: a detached window zooms itself
  // without having to name its view.
  ipcMain.handle("dodaios:desktop:set-zoom", (event, { factor }) =>
    zoomWebContents(event.sender, factor),
  );
  ipcMain.handle("dodaios:desktop:open-external", async (_e, { url }) => {
    if (!isAllowedWebUrl(url)) return { ok: false, reason: "bad_url" };
    try {
      await shell.openExternal(url);
      return { ok: true };
    } catch (err) {
      return {
        ok: false,
        reason: String(err && err.message ? err.message : err),
      };
    }
  });
  // Named on the choice between the app's browser and the person's own.
  ipcMain.handle("dodaios:desktop:default-browser", () => {
    try {
      return browserDisplayName(app.getApplicationNameForProtocol("https://example.com"));
    } catch (err) {
      console.warn("[dodaios] default browser name unavailable:", err);
      return "";
    }
  });
  ipcMain.handle("dodaios:desktop:get-window-activity", (event) => {
    for (const win of detachedWindows.values()) {
      if (!win.isDestroyed() && win.webContents === event.sender) {
        return windowActivitySnapshot(win);
      }
    }
    return windowActivitySnapshot(mainWindow);
  });
  ipcMain.handle("dodaios:desktop:set-accessibility", (_e, { enabled }) =>
    setAccessibilityEnabled(enabled),
  );

  ipcMain.handle("dodaios:browser:ensure", (_e, { surfaceId, partition, url }) =>
    surfaceManager ? surfaceManager.ensureSurface(surfaceId, { partition, url }) : null,
  );
  ipcMain.handle("dodaios:browser:set-bounds", (_e, { surfaceId, bounds, visible, occluded }) =>
    surfaceManager
      ? surfaceManager.setBounds(surfaceId, bounds, { visible, occluded })
      : { ok: false },
  );
  ipcMain.handle("dodaios:browser:set-visible", (_e, { surfaceId, visible }) =>
    surfaceManager ? surfaceManager.setVisible(surfaceId, visible) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:set-occluded", (_e, { surfaceId, occluded }) =>
    surfaceManager ? surfaceManager.setOccluded(surfaceId, occluded) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:hide-all", (event) => {
    // Only the main host renderer owns the embedded surfaces; a detached tool
    // window must never hide the main window's browser panel.
    if (!surfaceManager || !mainView || event.sender !== mainView.webContents) {
      return { ok: false, reason: "not_main_view" };
    }
    return surfaceManager.hideAllSurfaces();
  });
  ipcMain.handle("dodaios:browser:navigate", (_e, { surfaceId, url }) =>
    surfaceManager ? surfaceManager.navigate(surfaceId, url) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:new-tab", (_e, { surfaceId, url }) =>
    surfaceManager ? surfaceManager.newTab(surfaceId, url) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:switch-tab", (_e, { surfaceId, tabId }) =>
    surfaceManager ? surfaceManager.switchTab(surfaceId, tabId) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:close-tab", (_e, { surfaceId, tabId }) =>
    surfaceManager ? surfaceManager.closeTab(surfaceId, tabId) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:action", (_e, { surfaceId, op, args }) =>
    surfaceManager ? surfaceManager.action(surfaceId, op, args) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:capture-snapshot", (_e, { surfaceId }) =>
    surfaceManager ? surfaceManager.captureSnapshot(surfaceId) : { ok: false, dataUrl: "" },
  );
  ipcMain.handle("dodaios:browser:set-annotate-mode", (_e, { surfaceId, enabled, labels }) =>
    surfaceManager
      ? surfaceManager.setAnnotateMode(surfaceId, enabled, labels)
      : { ok: false, reason: "no_window" },
  );
  ipcMain.handle("dodaios:browser:sync-annotations", (_e, { surfaceId, annotations }) =>
    surfaceManager
      ? surfaceManager.syncAnnotations(surfaceId, annotations)
      : { ok: false, reason: "no_window" },
  );
  ipcMain.handle("dodaios:browser:focus-annotation", (_e, { surfaceId, annotationId }) =>
    surfaceManager
      ? surfaceManager.focusAnnotation(surfaceId, annotationId)
      : { ok: false, reason: "no_window" },
  );
  ipcMain.handle("dodaios:browser:capture-annotated", (_e, { surfaceId }) =>
    surfaceManager
      ? surfaceManager.captureAnnotatedSnapshot(surfaceId)
      : { ok: false, dataUrl: "", annotations: [], url: "", title: "" },
  );
  ipcMain.handle("dodaios:browser:get-state", (_e, { surfaceId }) =>
    surfaceManager ? surfaceManager.getSurfaceSnapshot(surfaceId) : null,
  );
  ipcMain.handle("dodaios:browser:get-cdp-target", (_e, { surfaceId }) =>
    surfaceManager ? surfaceManager.getCdpTargetInfo(surfaceId) : { ok: false },
  );
  ipcMain.handle("dodaios:browser:destroy", (_e, { surfaceId }) => {
    if (surfaceManager) surfaceManager.destroySurface(surfaceId);
    return { ok: true };
  });
}

async function startControlServer() {
  controlServer = createControlServer({
    token: CONTROL_TOKEN,
    handlers: {
      "GET /health": () => ({
        ok: true,
        shell: "electron",
        pid: process.pid,
        cdpUrl: ALLOW_REMOTE_DEBUG && CDP_PORT > 0 ? `http://127.0.0.1:${CDP_PORT}` : "",
      }),
      "GET /window/chrome": () => chromeSnapshot(mainWindow),
      "POST /window/focus": () => focusMainWindow(),
      "POST /window/command": (body) => runWindowCommand(body.action, body.view || null),
      "POST /window/zoom": (body) => setWindowZoom(body.factor, body.view || null),
      "POST /window/fullscreen": (body) => {
        if (!mainWindow || mainWindow.isDestroyed()) return { ok: false, reason: "no_window" };
        mainWindow.setFullScreen(Boolean(body.enabled));
        return { ok: true, fullscreen: mainWindow.isFullScreen() };
      },
      "POST /window/detach": (body) => openDetachedWindow(body.view, body.title, body.url_path, body.anchor),
      "GET /window/detached": () => ({
        ok: true,
        views: Array.from(detachedWindows.keys()),
      }),
      "POST /window/reattach": (body) => {
        const win = detachedWindows.get(body.view);
        if (win && !win.isDestroyed()) win.close();
        return { ok: true, view: body.view };
      },
      "POST /window/reload": () => {
        if (surfaceManager) {
          surfaceManager.hideAllSurfaces();
        }
        if (mainView && !mainView.webContents.isDestroyed()) {
          mainView.webContents.reloadIgnoringCache();
        }
        for (const win of detachedWindows.values()) {
          if (!win.isDestroyed()) win.webContents.reloadIgnoringCache();
        }
        return { ok: true };
      },
      "GET /browser/surfaces": () => ({
        ok: true,
        surfaces: surfaceManager ? surfaceManager.listSurfaces() : [],
      }),
      "POST /browser/hide-all": () =>
        surfaceManager ? surfaceManager.hideAllSurfaces() : { ok: false, reason: "no_window" },
      "POST /browser/ensure-surface": async (body) => {
        if (!surfaceManager) return { ok: false, reason: "no_window" };
        const state = surfaceManager.ensureSurface(body.surface_id, {
          partition: body.partition,
          url: body.url,
        });
        const cdp = await surfaceManager.getCdpTargetInfo(body.surface_id);
        return { ok: true, state, cdp };
      },
      "POST /browser/navigate": (body) =>
        surfaceManager
          ? surfaceManager.navigate(body.surface_id, body.url)
          : { ok: false, reason: "no_window" },
      "POST /browser/action": (body) =>
        surfaceManager
          ? surfaceManager.action(body.surface_id, body.op, body.args || {})
          : { ok: false, reason: "no_window" },
      "POST /browser/bounds": (body) =>
        surfaceManager
          ? surfaceManager.setBounds(body.surface_id, body.bounds, {
              visible: body.visible,
              occluded: body.occluded,
            })
          : { ok: false, reason: "no_window" },
      "POST /browser/new-tab": (body) =>
        surfaceManager
          ? surfaceManager.newTab(body.surface_id, body.url || "")
          : { ok: false, reason: "no_window" },
      "POST /browser/switch-tab": (body) =>
        surfaceManager
          ? surfaceManager.switchTab(body.surface_id, body.tab_id)
          : { ok: false, reason: "no_window" },
      "POST /browser/close-tab": (body) =>
        surfaceManager
          ? surfaceManager.closeTab(body.surface_id, body.tab_id)
          : { ok: false, reason: "no_window" },
      "POST /browser/snapshot": (body) =>
        surfaceManager
          ? surfaceManager.captureSnapshot(body.surface_id)
          : { ok: false, dataUrl: "" },
      "POST /browser/cdp-target": (body) =>
        surfaceManager
          ? surfaceManager.getCdpTargetInfo(body.surface_id)
          : { ok: false, reason: "no_window" },
      "GET /shell/accessibility": () => ({
        ok: true,
        enabled:
          typeof app.isAccessibilitySupportEnabled === "function"
            ? Boolean(app.isAccessibilitySupportEnabled())
            : false,
      }),
      "POST /shell/accessibility": (body) => setAccessibilityEnabled(Boolean(body && body.enabled)),
      "POST /shell/shutdown": () => {
        isQuitting = true;
        setImmediate(() => app.quit());
        return { ok: true };
      },
    },
  });
  return controlServer.listen();
}

if (process.env.DODAIOS_SHELL_TEST_IMPORT_ONLY !== "1") {
  if (process.env.DODAIOS_SHELL_WATCH_STDIN === "1") {
    watchLauncher(app, process.stdin);
  }
  app.on("before-quit", () => {
    isQuitting = true;
  });
  app.whenReady().then(async () => {
    applyMacDockIcon(app, nativeImage, APP_IDENTITY);
    Menu.setApplicationMenu(Menu.buildFromTemplate(appMenuTemplate(process.platform)));
    registerIpc();
    // Bind the loopback control server BEFORE creating the main window so Python
    // receives the ready handshake immediately without waiting on renderer init.
    const listening = await startControlServer();
    createMainWindow();
    // Register macOS Dock activation only after initial boot created mainWindow,
    // so an early activate during await startControlServer() cannot race it.
    app.on("activate", () => {
      if (!isQuitting) {
        focusMainWindow();
      }
    });
    emitProtocolLine({
      kind: "ready",
      pid: process.pid,
      control_url: listening.url,
      cdp_url: ALLOW_REMOTE_DEBUG && CDP_PORT > 0 ? `http://127.0.0.1:${CDP_PORT}` : "",
    });
  });

  app.on("window-all-closed", () => {
    isQuitting = true;
    if (controlServer) {
      void controlServer.close();
    }
    app.quit();
  });
}

module.exports = {
  INITIAL_LOAD_RETRY_DELAY_MS,
  INITIAL_LOAD_RETRY_WINDOW_MS,
  TRANSIENT_LOAD_ERROR_CODES,
  createMainWindow,
  openDetachedWindow,
  sameAppOrigin,
  shouldRetryInitialLoad,
};
