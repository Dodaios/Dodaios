"use strict";

// All coordinates here are desktop DIPs. Keep the whole pill inside the
// expanded window, even on a display to the left of the primary screen.
function barLayout(area, anchor, size = [424, 476]) {
  const width = Math.min(size[0], area.width);
  const height = Math.min(size[1], area.height);
  const bar = anchor || {
    x: area.x + Math.floor((area.width - 158) / 2),
    y: area.y + area.height - 46,
    width: 158, height: 34,
  };
  const x = Math.max(area.x, Math.min(
    Math.round(bar.x + (bar.width - width) / 2), area.x + area.width - width,
  ));
  const y = Math.max(area.y, Math.min(bar.y + bar.height - height, area.y + area.height - height));
  return {
    bounds: { x, y, width, height },
    origin: { x: bar.x - x, y: bar.y - y, width: bar.width, height: bar.height },
  };
}

function locate(screen, anchor, size) {
  // Tk reports physical pixels on Windows. The hosted macOS bar uses points.
  const rect = anchor && process.platform === "win32" ? screen.screenToDipRect(null, anchor) : anchor;
  const display = rect ? screen.getDisplayMatching(rect) : screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  return barLayout(display.workArea, rect, size);
}

const SURFACE_HEX = /^#[0-9a-f]{6}$/i;

function openBarChat({ BrowserWindow, screen, windows, title, url, anchor, preload, keepOnApp, inject, emit, background, wireActivity, prewarm = false }) {
  const existing = windows.get("quick-chat");
  if (existing && !existing.isDestroyed()) {
    if (!prewarm) existing.expandFromBar(anchor);
    return { ok: true, already_open: true, view: "quick-chat" };
  }

  const win = new BrowserWindow({
    ...locate(screen, anchor).bounds, title,
    minWidth: 340, minHeight: 360, frame: false, alwaysOnTop: true,
    // A transparent Windows surface can remain completely clear after
    // show() even while it owns focus. Use a regular composited window.
    show: false, transparent: process.platform !== "win32",
    backgroundColor: process.platform === "win32" ? (background || "#181818") : "#00000000",
    skipTaskbar: true, autoHideMenuBar: true,
    webPreferences: { preload, contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  windows.set("quick-chat", win);
  keepOnApp(win.webContents);
  // Like all hidden-on-creation tools, this window initially reports
  // inactive. The renderer must hear its own show/restore, even when the
  // main window stays minimized, or the reveal freezes at opacity zero.
  const activity = wireActivity?.(win, () => !win.isDestroyed() ? win.webContents : null);
  let ready = false;
  let visible = false;
  let shouldReveal = !prewarm;
  let current = anchor;
  let generation = 0;
  let paintTimeout;
  let resizeTimer;
  let resizing = false;
  let lastSurface = "";
  function endResize() {
    clearTimeout(resizeTimer);
    resizing = false;
    if (!win.isDestroyed() && !win.webContents.isDestroyed?.() && visible) {
      win.webContents.setBackgroundThrottling?.(true);
    }
  }
  function beginResize() {
    if (win.isDestroyed() || win.webContents.isDestroyed?.()) return;
    resizing = true;
    win.webContents.setBackgroundThrottling?.(false);
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(endResize, 250);
  }
  function releaseBar() {
    generation++;
    clearTimeout(paintTimeout);
    clearTimeout(resizeTimer);
    resizing = false;
    if (!win.isDestroyed() && !win.webContents.isDestroyed?.()) {
      win.webContents.setBackgroundThrottling?.(true);
    }
    setVisible(false);
  }
  function setVisible(next) {
    if (visible === next) return;
    visible = next;
    emit({ kind: "chat_visibility", visible });
  }
  win.expandFromBar = (rect) => {
    shouldReveal = true;
    current = rect;
    if (!ready || win.isDestroyed()) return;
    if (win.isMinimized()) win.restore();
    if (!win.isVisible() || !visible) {
      const { bounds, origin } = locate(screen, rect, win.getSize());
      win.setBounds(bounds);
      // A hidden Chromium renderer may suspend animation frames. Let the
      // initial frame run even when another app owns keyboard focus.
      win.webContents.setBackgroundThrottling?.(false);
      if (!win.isVisible()) win.show();
      const ticket = ++generation;
      clearTimeout(paintTimeout);
      paintTimeout = setTimeout(() => {
        if (generation !== ticket || win.isDestroyed() || visible) return;
        // Never take the native bar away for a hung or unpainted document.
        win.hide();
        releaseBar();
      }, 12000);
      activity?.(true);
      win.webContents.send("dodaios:bar-expand", origin, ticket);
      win.webContents.invalidate();
    }
    win.focus();
  };
  // Do not withdraw the native pill for a blank webview. A locked session
  // may need to show the authentication page before React mounts the chat.
  function reveal() {
    clearTimeout(fallback);
    ready = true;
    if (shouldReveal) {
      win.expandFromBar(current);
    } else if (!win.isDestroyed() && !win.webContents.isDestroyed?.()) {
      // Prewarmed in the background: throttle until the person clicks the bar.
      win.webContents.setBackgroundThrottling?.(true);
    }
  }
  const fallback = setTimeout(reveal, 5000);
  win.webContents.ipc.on("dodaios:bar-ready", () => {
    if (!ready) reveal();
    else if (shouldReveal && !visible && win.isVisible()) win.expandFromBar(current);
  });
  win.webContents.on("did-finish-load", () => {
    inject(win.webContents, false);
    activity?.(true);
  });
  win.webContents.ipc.on("dodaios:bar-surface", (_event, color) => {
    if (process.platform !== "win32" || win.isDestroyed()) return;
    if (typeof color !== "string" || !SURFACE_HEX.test(color) || color === lastSurface) return;
    lastSurface = color;
    win.setBackgroundColor?.(color);
  });
  win.webContents.ipc.on("dodaios:bar-painted", (_event, ticket) => {
    if (ticket !== generation || win.isDestroyed() || !win.isVisible() || win.isMinimized()) return;
    clearTimeout(paintTimeout);
    if (!resizing) win.webContents.setBackgroundThrottling?.(true);
    setVisible(true);
  });
  win.on("will-resize", beginResize);
  win.on("resize", beginResize);
  win.on("resized", endResize);
  win.on("hide", releaseBar);
  win.on("minimize", releaseBar);
  win.on("restore", () => win.expandFromBar(current));
  win.on("closed", () => {
    clearTimeout(fallback);
    clearTimeout(resizeTimer);
    windows.delete("quick-chat");
    releaseBar();
  });
  win.webContents.on("render-process-gone", () => { if (!win.isDestroyed()) win.destroy(); });
  win.loadURL(url).catch((error) => {
    console.error("Could not load the bar chat", error);
    if (!win.isDestroyed()) win.destroy();
  });
  return { ok: true, view: "quick-chat" };
}

module.exports = { barLayout, openBarChat };
