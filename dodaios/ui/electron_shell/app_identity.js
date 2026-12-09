"use strict";

const fs = require("node:fs");

function readEnvStr(env, name, fallback = "") {
  const value = env ? env[name] : undefined;
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

/**
 * Read OS desktop identity hints forwarded by the Python launcher.
 *
 * The Electron shell runs as a separate child process, so it does not inherit
 * the Python host's Windows AppUserModelID, Linux WM_CLASS, or macOS Dock icon.
 * Applying the exact same instance identity keeps the running window grouped
 * with the user's pinned taskbar / dock launcher instead of spawning a second
 * duplicate icon.
 */
function readDesktopIdentity(env = process.env) {
  const windowTitle = readEnvStr(env, "DODAIOS_WINDOW_TITLE", "Dodaios");
  const appName = readEnvStr(env, "DODAIOS_APP_NAME", windowTitle);
  return {
    appName,
    appUserModelId: readEnvStr(env, "DODAIOS_APP_USER_MODEL_ID", ""),
    relaunchCommand: readEnvStr(env, "DODAIOS_RELAUNCH_COMMAND", ""),
    relaunchDisplayName: readEnvStr(env, "DODAIOS_RELAUNCH_DISPLAY_NAME", appName),
    iconPath: readEnvStr(env, "DODAIOS_ICON_PATH", ""),
    linuxWmClass: readEnvStr(env, "DODAIOS_LINUX_WM_CLASS", ""),
    linuxDesktopName: readEnvStr(env, "DODAIOS_LINUX_DESKTOP_NAME", ""),
  };
}

/**
 * Apply process-level desktop identity before `app.whenReady()` and before any
 * window is created. Must run before `app.setPath("userData", ...)` so an
 * explicit profile directory always takes precedence over Electron's appName
 * default.
 */
function applyProcessIdentity(app, identity, platform = process.platform) {
  if (!app || !identity) return;
  if (identity.appName && typeof app.setName === "function") {
    app.setName(identity.appName);
  }
  if (
    platform === "win32" &&
    identity.appUserModelId &&
    typeof app.setAppUserModelId === "function"
  ) {
    app.setAppUserModelId(identity.appUserModelId);
  }
  if (platform === "linux") {
    if (
      identity.linuxWmClass &&
      app.commandLine &&
      typeof app.commandLine.appendSwitch === "function" &&
      (typeof app.commandLine.hasSwitch !== "function" || !app.commandLine.hasSwitch("class"))
    ) {
      app.commandLine.appendSwitch("class", identity.linuxWmClass);
    }
    if (identity.linuxDesktopName && typeof app.setDesktopName === "function") {
      app.setDesktopName(identity.linuxDesktopName);
    }
  }
}

/**
 * Build the Win32 `setAppDetails` payload for an Electron window so taskbar
 * grouping, pinning, jump-list labels, and icon resolution all point back to
 * the Dodaios launcher rather than the raw `electron.exe` runtime binary.
 */
function buildWindowsAppDetails(identity, { existsSync = fs.existsSync } = {}) {
  if (!identity) return null;
  const details = {};
  if (identity.appUserModelId) {
    details.appId = identity.appUserModelId;
  }
  if (identity.iconPath && existsSync(identity.iconPath)) {
    details.appIconPath = identity.iconPath;
    details.appIconIndex = 0;
  }
  if (identity.relaunchCommand) {
    details.relaunchCommand = identity.relaunchCommand;
    if (identity.relaunchDisplayName) {
      details.relaunchDisplayName = identity.relaunchDisplayName;
    }
  }
  return Object.keys(details).length > 0 ? details : null;
}

/**
 * Stamp per-window Windows taskbar identity before showing `win`.
 */
function applyWindowIdentity(
  win,
  identity,
  { platform = process.platform, existsSync = fs.existsSync } = {},
) {
  if (platform !== "win32" || !win || typeof win.setAppDetails !== "function") {
    return false;
  }
  const details = buildWindowsAppDetails(identity, { existsSync });
  if (!details) return false;
  try {
    win.setAppDetails(details);
    return true;
  } catch (err) {
    process.stderr.write(
      `[dodaios-electron] setAppDetails failed: ${err && err.message ? err.message : String(err)}\n`,
    );
    return false;
  }
}

/**
 * Apply the Dodaios mascot icon to the macOS Dock once Electron is ready.
 */
function applyMacDockIcon(
  app,
  nativeImage,
  identity,
  { platform = process.platform, existsSync = fs.existsSync } = {},
) {
  if (
    platform !== "darwin" ||
    !app ||
    !nativeImage ||
    !identity ||
    !identity.iconPath ||
    !existsSync(identity.iconPath) ||
    !app.dock ||
    typeof app.dock.setIcon !== "function"
  ) {
    return false;
  }
  try {
    const image = nativeImage.createFromPath(identity.iconPath);
    if (!image || (typeof image.isEmpty === "function" && image.isEmpty())) {
      return false;
    }
    app.dock.setIcon(image);
    return true;
  } catch (err) {
    process.stderr.write(
      `[dodaios-electron] dock.setIcon failed: ${err && err.message ? err.message : String(err)}\n`,
    );
    return false;
  }
}

module.exports = {
  readDesktopIdentity,
  applyProcessIdentity,
  buildWindowsAppDetails,
  applyWindowIdentity,
  applyMacDockIcon,
};
