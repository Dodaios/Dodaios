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

function openBarChat({ BrowserWindow, screen, windows, title, url, anchor, preload, inject, emit }) {
  const existing = windows.get("quick-chat");
  if (existing && !existing.isDestroyed()) {
    existing.expandFromBar(anchor);
    return { ok: true, already_open: true, view: "quick-chat" };
  }

  const win = new BrowserWindow({
    ...locate(screen, anchor).bounds, title,
    minWidth: 340, minHeight: 360, frame: false, alwaysOnTop: true,
    show: false, transparent: true, backgroundColor: "#00000000",
    skipTaskbar: true, autoHideMenuBar: true,
    webPreferences: { preload, contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  windows.set("quick-chat", win);
  let ready = false;
  let visible = false;
  let current = anchor;
  function setVisible(next) {
    if (visible === next) return;
    visible = next;
    emit({ kind: "chat_visibility", visible });
  }
  win.expandFromBar = (rect) => {
    current = rect;
    if (!ready || win.isDestroyed()) return;
    if (win.isMinimized()) win.restore();
    if (!win.isVisible()) {
      const { bounds, origin } = locate(screen, rect, win.getSize());
      win.setBounds(bounds);
      win.webContents.send("dodaios:bar-expand", origin);
      win.show();
    }
    win.focus();
  };
  // Do not withdraw the native pill for a blank webview. A locked session
  // may need to show the authentication page before React mounts the chat.
  function reveal() {
    clearTimeout(fallback);
    ready = true;
    win.expandFromBar(current);
  }
  const fallback = setTimeout(reveal, 5000);
  win.webContents.ipc.on("dodaios:bar-ready", () => {
    if (!ready) reveal();
  });
  win.webContents.on("did-finish-load", () => inject(win.webContents, false));
  win.on("show", () => setVisible(true));
  win.on("hide", () => setVisible(false));
  win.on("minimize", () => setVisible(false));
  win.on("restore", () => setVisible(true));
  win.on("closed", () => {
    clearTimeout(fallback);
    windows.delete("quick-chat");
    setVisible(false);
  });
  win.webContents.on("render-process-gone", () => { if (!win.isDestroyed()) win.destroy(); });
  win.loadURL(url).catch((error) => {
    console.error("Could not load the bar chat", error);
    if (!win.isDestroyed()) win.destroy();
  });
  return { ok: true, view: "quick-chat" };
}

module.exports = { barLayout, openBarChat };
