"use strict";

// Electron quits on "window-all-closed", and a window that is not on screen
// still counts as open. The bar chat is created hidden a few seconds after
// the first load and hides again when it is dismissed, so closing the main
// window left the shell and the Python backend running with nothing to
// click. The next launch then found an app that was "already running" and
// had no window to bring forward.
//
// A helper window nobody can see has no reason to outlive the main window.
// One the person can see, including a minimized one in the taskbar, stays:
// closing it is their decision.
function closeHiddenWindows(windows) {
  let closed = 0;
  for (const win of [...windows.values()]) {
    if (!win || win.isDestroyed()) continue;
    if (win.isVisible() || win.isMinimized?.()) continue;
    win.destroy();
    closed += 1;
  }
  return closed;
}

// Electron reports both the window rectangle and work areas in desktop DIPs.
// Prefer a second display on first open, but keep a manually placed window if
// enough of its title bar is still on a connected screen to drag it.
function canopyBounds(screen, main, current = null) {
  const displays = screen.getAllDisplays();
  if (current && displays.some(({ workArea: area }) =>
    current.y >= area.y - 8 && current.y + 24 <= area.y + area.height &&
    current.x + current.width >= area.x + 96 && current.x <= area.x + area.width - 96
  )) return null;
  const home = main && !main.isDestroyed()
    ? screen.getDisplayMatching(main.getBounds())
    : screen.getPrimaryDisplay();
  const other = displays.find((d) =>
    d.id !== home.id && d.workArea.width >= 720 && d.workArea.height >= 480 &&
    (d.bounds.x !== home.bounds.x || d.bounds.y !== home.bounds.y)
  );
  const area = (other || home).workArea;
  const chrome = 76; // Native caption and the player's 44-DIP toolbar.
  const available = Math.min(area.width - 48, (area.height - chrome - 44) * 16 / 9);
  const preferred = Math.min(other ? area.width * 0.94 : 1360, available);
  const width = Math.min(area.width, Math.max(720, Math.floor(preferred)));
  const height = Math.min(area.height, Math.max(480, Math.round(width * 9 / 16) + chrome));
  return {
    x: area.x + Math.floor((area.width - width) / 2),
    y: area.y + Math.floor((area.height - height) / 2),
    width, height,
  };
}

function focusOrReopenMainWindow({
  app,
  getMainWindow,
  createMainWindow,
  layoutMainView,
  isQuitting,
  platform = process.platform,
}) {
  if (typeof isQuitting === "function" && isQuitting()) {
    return { ok: false, focused: false, reason: "quitting" };
  }
  let win = typeof getMainWindow === "function" ? getMainWindow() : null;
  let reopened = false;
  if (!win || win.isDestroyed()) {
    if (typeof createMainWindow !== "function") {
      return { ok: false, focused: false, reason: "no_window" };
    }
    createMainWindow({ focusOnReveal: true });
    win = typeof getMainWindow === "function" ? getMainWindow() : null;
    reopened = true;
    if (!win || win.isDestroyed()) {
      return { ok: false, focused: false, reason: "no_window" };
    }
  }
  if (platform === "darwin" && app && typeof app.show === "function") {
    app.show();
  }
  if (typeof win.isMinimized === "function" && win.isMinimized()) {
    win.restore();
  }
  win.show();
  if (platform === "darwin" && app && typeof app.focus === "function") {
    app.focus({ steal: true });
  }
  if (typeof win.focus === "function") {
    win.focus();
  }
  if (typeof layoutMainView === "function") {
    layoutMainView();
  }
  return reopened
    ? { ok: true, focused: true, reopened: true }
    : { ok: true, focused: true };
}

function watchLauncher(app, input) {
  input.once("end", () => app.quit());
  input.resume();
}

module.exports = { canopyBounds, closeHiddenWindows, focusOrReopenMainWindow, watchLauncher };
