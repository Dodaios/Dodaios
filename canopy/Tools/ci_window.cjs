// Run with Node from the checked-out shell's dependency tree. No account or GPU required.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { once } = require("node:events");
const { setTimeout: delay } = require("node:timers/promises");
const { spawnSync } = require("node:child_process");
const { createRequire } = require("node:module");

const shell = path.resolve(__dirname, "../../dodaios/ui/electron_shell");
const route = "/?view=canopy&solo=1";

if (!process.versions.electron) {
  const electron = createRequire(path.join(shell, "package.json"))("electron");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "canopy-window-"));
  // Keep the platform's display and loader settings. The test must not inherit
  // any signed-in session, shell overrides, debugging flags or Node hooks.
  const allowed = new Set([
    "PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT",
    "LOCALAPPDATA", "APPDATA", "USERPROFILE", "PROGRAMFILES", "COMMONPROGRAMFILES",
    "HOME", "USER", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "DISPLAY", "XAUTHORITY",
    "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY",
    "LD_LIBRARY_PATH", "XDG_DATA_DIRS",
  ]);
  const platformEnv = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => allowed.has(key.toUpperCase())),
  );
  const child = spawnSync(electron, [__filename], {
    stdio: "inherit",
    // On Windows a hidden process startup can suppress the first ShowWindow.
    // The test intentionally exercises real window visibility on hosted runners.
    windowsHide: process.env.GITHUB_ACTIONS !== "true",
    timeout: 90000,
    env: { ...platformEnv, DODAIOS_ELECTRON_USER_DATA: home, DODAIOS_SHELL_TEST_IMPORT_ONLY: "1" },
  });
  if (child.error) throw child.error;
  assert.equal(child.status, 0);
} else {
  const { app, BrowserWindow } = require("electron");
  async function expectVisible(window) {
    const deadline = Date.now() + 8000;
    while (!window.isDestroyed() && !window.isVisible() && Date.now() < deadline) {
      await delay(50);
    }
    assert.equal(window.isDestroyed(), false);
    assert.equal(window.isVisible(), true);
    assert.equal(window.isMinimized(), false);
  }
  app.setPath("userData", process.env.DODAIOS_ELECTRON_USER_DATA);
  app.disableHardwareAcceleration();
  const server = http.createServer((request, response) => {
    response.writeHead(request.url === route ? 200 : 404, {
      "Content-Type": "text/html",
      "Content-Security-Policy": "default-src 'none'",
    });
    response.end("<!doctype html><title>Canopy</title><p>Window test</p>");
  });
  async function check() {
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const origin = "http://127.0.0.1:" + server.address().port;
    process.env.DODAIOS_APP_URL = origin;
    const { openDetachedWindow } = require(path.join(shell, "main.js"));
    await app.whenReady();
    const parent = new BrowserWindow({ show: false });
    const children = () => BrowserWindow.getAllWindows().filter((win) => win !== parent);
    const open = () => openDetachedWindow("canopy", "Canopy", route);
    const first = openDetachedWindow("canopy", "Canopy", "https://example.invalid/");
    assert.equal(first.ok, true);
    assert.equal(children().length, 1);
    const [child] = children();
    assert.equal(child.getParentWindow(), null);
    assert.equal(child.isModal(), false);
    assert.equal(child.isFullScreen(), false);
    assert.equal(child.isAlwaysOnTop(), false);
    assert.equal(child.isMinimizable(), true);
    assert.equal(child.isMaximizable(), true);
    assert.equal(child.isResizable(), true);
    const prefs = child.webContents.getLastWebPreferences();
    assert.equal(prefs.sandbox, true);
    assert.equal(prefs.contextIsolation, true);
    assert.equal(prefs.nodeIntegration, false);
    await once(child.webContents, "did-finish-load");
    assert.equal(child.webContents.getURL(), origin + route);
    await expectVisible(child);
    const isolated = await child.webContents.executeJavaScript(
      "window.__witness = 421; typeof require === 'undefined' && window.opener === null && window.__DODAIOS_SHELL === 'electron'",
    );
    assert.equal(isolated, true);
    let reloads = 0;
    child.webContents.on("did-start-loading", () => { reloads += 1; });
    child.hide();
    assert.equal(open().already_open, true);
    assert.equal(children().length, 1);
    assert.equal(children()[0], child);
    await expectVisible(child);
    assert.equal(await child.webContents.executeJavaScript("window.__witness"), 421);
    assert.equal(reloads, 0);
    const closed = once(child, "closed");
    child.close();
    await closed;
    assert.equal(children().length, 0);
    assert.equal(parent.isDestroyed(), false);
    assert.equal(open().ok, true);
    const [next] = children();
    assert.notEqual(next, child);
    await once(next.webContents, "did-finish-load");
    assert.equal(next.webContents.getURL(), origin + route);
    await expectVisible(next);
    next.destroy();
    parent.destroy();
    console.log("Verified a separate, reusable Electron campus window on", process.platform);
  }
  check().then(() => app.exit(0)).catch((error) => {
    console.error(error);
    app.exit(1);
  }).finally(() => server.close());
}
