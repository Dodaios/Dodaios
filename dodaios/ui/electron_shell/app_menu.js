"use strict";

/**
 * The application menu of the desktop shell: Electron's default menu without
 * its three zoom entries.
 *
 * Electron installs a default menu when an app sets none, and its View menu
 * carries "Zoom In" (Ctrl/Cmd + Plus), "Zoom Out" (Ctrl/Cmd + -) and "Actual
 * Size" (Ctrl/Cmd + 0). Those accelerators zoom the page in their own steps
 * (100 %, 109 %, 120 % ...), with no size bubble and nothing remembered, and
 * they fire whenever the page leaves the key alone: with the app's zoom
 * switched off, or before the app's zoom has answered. Electron has no such
 * fallback for Ctrl + wheel or for the pressed wheel, so the keys then seemed
 * to work while the wheel did nothing. Whole-window zoom belongs to the page
 * alone (see `dodaios/ui/web/frontend/src/hooks/useAppZoom.ts`); every other
 * entry of the default menu stays, so no other shortcut changes.
 *
 * Kept free of `require("electron")` so `node --test` can check the template.
 */

/** Electron's View menu, minus resetZoom, zoomIn and zoomOut. */
function viewMenu() {
  return {
    label: "View",
    submenu: [
      { role: "reload" },
      { role: "forceReload" },
      { role: "toggleDevTools" },
      { type: "separator" },
      { role: "togglefullscreen" },
    ],
  };
}

/**
 * The menu template for `platform` (`process.platform`). On macOS the app and
 * Edit menus also carry Cmd + C / V / X / A / Z for text fields: a Mac app
 * without them cannot copy or paste.
 */
function appMenuTemplate(platform) {
  const template = [];
  if (platform === "darwin") template.push({ role: "appMenu" });
  template.push({ role: "fileMenu" }, { role: "editMenu" }, viewMenu(), { role: "windowMenu" });
  return template;
}

const ZOOM_ROLES = new Set(["zoomin", "zoomout", "resetzoom"]);

/** Every role in `template`, nested submenus included, lower-cased. */
function menuRoles(template) {
  const roles = [];
  const walk = (items) => {
    for (const item of items) {
      if (typeof item.role === "string") roles.push(item.role.toLowerCase());
      if (Array.isArray(item.submenu)) walk(item.submenu);
    }
  };
  walk(template);
  return roles;
}

module.exports = { appMenuTemplate, menuRoles, ZOOM_ROLES };
