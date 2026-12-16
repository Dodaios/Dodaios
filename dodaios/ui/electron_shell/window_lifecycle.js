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
    if (win.isVisible()) continue;
    win.destroy();
    closed += 1;
  }
  return closed;
}

module.exports = { closeHiddenWindows };
