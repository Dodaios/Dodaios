"use strict";

const { contextBridge, ipcRenderer, webUtils } = require("electron");

// Announce the native desktop shell synchronously before page scripts mount.
contextBridge.exposeInMainWorld("__JARVIS_EMBEDDED_DESKTOP", true);
contextBridge.exposeInMainWorld("__DODAIOS_SHELL", "electron");
contextBridge.exposeInMainWorld("__DODAIOS_NATIVE_TEXT_MENU", true);

if (new URLSearchParams(location.search).get("view") === "quick-chat") {
  window.addEventListener("dodaios:bar-ready", () => ipcRenderer.send("dodaios:bar-ready"));
  let currentTicket;
  ipcRenderer.on("dodaios:bar-expand", (_event, rect, ticket) => {
    currentTicket = ticket;
    const root = document.documentElement;
    for (const key of ["x", "y", "width", "height"]) {
      root.style.setProperty("--bar-" + key, rect[key] + "px");
    }
    window.dispatchEvent(new Event("dodaios:bar-expand"));
    // A native show event alone says nothing about the rendered document.
    // Wait for the actual composer and the end of the reveal animation.
    const deadline = performance.now() + 11500;
    function confirmPaint() {
      if (currentTicket !== ticket || performance.now() > deadline) return;
      const panel = document.querySelector(".quick-chat");
      const field = panel?.querySelector(".dodaios-composer-textarea, [data-jarvis-chat-input]");
      if (document.visibilityState === "visible" && panel?.dataset.phase === "open" &&
          field?.getBoundingClientRect().height > 0 &&
          field.checkVisibility({ opacityProperty: true, visibilityProperty: true })) {
        ipcRenderer.send("dodaios:bar-painted", ticket);
        return;
      }
      setTimeout(confirmPaint, 60);
    }
    requestAnimationFrame(() => requestAnimationFrame(confirmPaint));
  });
}

function markElectronShell() {
  if (document.documentElement) {
    document.documentElement.dataset.dodaiosShell = "electron";
  }
}
if (document.documentElement) {
  markElectronShell();
} else {
  window.addEventListener("DOMContentLoaded", markElectronShell, { once: true });
}

// Native drag-and-drop path resolution: resolve OS file paths via Electron's
// sandbox-safe webUtils.getPathForFile and dispatch the exact `jarvis-native-drop`
// CustomEvent that Dodaios's frontend (`src/lib/nativeDrop.ts`) listens for.
window.addEventListener(
  "drop",
  (event) => {
    const files = event.dataTransfer && event.dataTransfer.files;
    if (!files || files.length === 0) return;
    const paths = [];
    const names = [];
    for (const file of Array.from(files)) {
      try {
        const resolved = webUtils.getPathForFile(file);
        if (resolved) {
          paths.push(resolved);
          names.push(file.name || "");
        }
      } catch {
        // Non-file drop payload; ignore gracefully.
      }
    }
    if (paths.length > 0) {
      queueMicrotask(() => {
        window.dispatchEvent(
          new CustomEvent("jarvis-native-drop", { detail: { paths, names } }),
        );
      });
    }
  },
  true,
);

contextBridge.exposeInMainWorld("dodaiosDesktop", {
  shell: "electron",
  startFileDrag: (filePath) => {
    if (typeof filePath !== "string" || !filePath) return false;
    ipcRenderer.send("dodaios:desktop:start-drag", filePath);
    return true;
  },
  windowCommand: (action, view = null) =>
    ipcRenderer.invoke("dodaios:desktop:window-command", { action, view }),
  getWindowChrome: () =>
    ipcRenderer.invoke("dodaios:desktop:get-window-chrome"),
  onWindowChromeChange: (listener) => {
    if (typeof listener !== "function") return () => {};
    const wrapped = (_event, chrome) => listener(chrome);
    ipcRenderer.on("dodaios:desktop:window-chrome", wrapped);
    return () => ipcRenderer.removeListener("dodaios:desktop:window-chrome", wrapped);
  },
  setZoom: (factor, view = null) =>
    ipcRenderer.invoke("dodaios:desktop:set-zoom", { factor, view }),
  openExternal: (url) =>
    ipcRenderer.invoke("dodaios:desktop:open-external", { url }),
  getWindowActivity: () =>
    ipcRenderer.invoke("dodaios:desktop:get-window-activity"),
  setAccessibility: (enabled) =>
    ipcRenderer.invoke("dodaios:desktop:set-accessibility", { enabled: Boolean(enabled) }),
  onWindowActivity: (listener) => {
    if (typeof listener !== "function") return () => {};
    const wrapped = (_event, state) => listener(state);
    ipcRenderer.on("dodaios:desktop:window-activity", wrapped);
    return () => ipcRenderer.removeListener("dodaios:desktop:window-activity", wrapped);
  },
});

contextBridge.exposeInMainWorld("dodaiosBrowser", {
  ensureSurface: (surfaceId, options = {}) =>
    ipcRenderer.invoke("dodaios:browser:ensure", { surfaceId, ...options }),
  setBounds: (surfaceId, bounds, options = {}) =>
    ipcRenderer.invoke("dodaios:browser:set-bounds", { surfaceId, bounds, ...options }),
  setVisible: (surfaceId, visible) =>
    ipcRenderer.invoke("dodaios:browser:set-visible", { surfaceId, visible }),
  setOccluded: (surfaceId, occluded) =>
    ipcRenderer.invoke("dodaios:browser:set-occluded", { surfaceId, occluded }),
  hideAll: () => ipcRenderer.invoke("dodaios:browser:hide-all"),
  navigate: (surfaceId, url) =>
    ipcRenderer.invoke("dodaios:browser:navigate", { surfaceId, url }),
  newTab: (surfaceId, url = "") =>
    ipcRenderer.invoke("dodaios:browser:new-tab", { surfaceId, url }),
  switchTab: (surfaceId, tabId) =>
    ipcRenderer.invoke("dodaios:browser:switch-tab", { surfaceId, tabId }),
  closeTab: (surfaceId, tabId) =>
    ipcRenderer.invoke("dodaios:browser:close-tab", { surfaceId, tabId }),
  action: (surfaceId, op, args = {}) =>
    ipcRenderer.invoke("dodaios:browser:action", { surfaceId, op, args }),
  captureSnapshot: (surfaceId) =>
    ipcRenderer.invoke("dodaios:browser:capture-snapshot", { surfaceId }),
  setAnnotateMode: (surfaceId, enabled, labels = {}) =>
    ipcRenderer.invoke("dodaios:browser:set-annotate-mode", { surfaceId, enabled, labels }),
  syncAnnotations: (surfaceId, annotations) =>
    ipcRenderer.invoke("dodaios:browser:sync-annotations", { surfaceId, annotations }),
  focusAnnotation: (surfaceId, annotationId) =>
    ipcRenderer.invoke("dodaios:browser:focus-annotation", { surfaceId, annotationId }),
  captureAnnotatedSnapshot: (surfaceId) =>
    ipcRenderer.invoke("dodaios:browser:capture-annotated", { surfaceId }),
  getState: (surfaceId) =>
    ipcRenderer.invoke("dodaios:browser:get-state", { surfaceId }),
  getCdpTarget: (surfaceId) =>
    ipcRenderer.invoke("dodaios:browser:get-cdp-target", { surfaceId }),
  destroySurface: (surfaceId) =>
    ipcRenderer.invoke("dodaios:browser:destroy", { surfaceId }),
  onState: (listener) => {
    if (typeof listener !== "function") return () => {};
    const wrapped = (_event, state) => listener(state);
    ipcRenderer.on("dodaios:browser:state", wrapped);
    return () => ipcRenderer.removeListener("dodaios:browser:state", wrapped);
  },
  onShortcut: (listener) => {
    if (typeof listener !== "function") return () => {};
    const wrapped = (_event, payload) => listener(payload);
    ipcRenderer.on("dodaios:browser:shortcut", wrapped);
    return () => ipcRenderer.removeListener("dodaios:browser:shortcut", wrapped);
  },
  onAnnotations: (listener) => {
    if (typeof listener !== "function") return () => {};
    const wrapped = (_event, payload) => listener(payload);
    ipcRenderer.on("dodaios:browser:annotations", wrapped);
    return () => ipcRenderer.removeListener("dodaios:browser:annotations", wrapped);
  },
});
