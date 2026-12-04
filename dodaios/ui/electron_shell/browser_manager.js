"use strict";

const { BrowserWindow, Menu, WebContentsView, clipboard, session, shell } = require("electron");
const crypto = require("node:crypto");
const { isAllowedWebUrl, sanitizeChromeUserAgent, shouldOpenAsAuthPopup } = require("./user_agent");

const DEFAULT_ZOOM_MIN = 0.25;
const DEFAULT_ZOOM_MAX = 3.0;
const MAX_TABS_PER_SURFACE = 24;

function clampZoom(factor) {
  const value = Number(factor);
  if (!Number.isFinite(value)) return 1.0;
  return Math.round(Math.min(DEFAULT_ZOOM_MAX, Math.max(DEFAULT_ZOOM_MIN, value)) * 100) / 100;
}

function canGoBack(wc) {
  if (!wc || wc.isDestroyed()) return false;
  if (wc.navigationHistory && typeof wc.navigationHistory.canGoBack === "function") {
    return wc.navigationHistory.canGoBack();
  }
  return typeof wc.canGoBack === "function" ? wc.canGoBack() : false;
}

function canGoForward(wc) {
  if (!wc || wc.isDestroyed()) return false;
  if (wc.navigationHistory && typeof wc.navigationHistory.canGoForward === "function") {
    return wc.navigationHistory.canGoForward();
  }
  return typeof wc.canGoForward === "function" ? wc.canGoForward() : false;
}

function goBack(wc) {
  if (!canGoBack(wc)) return false;
  if (wc.navigationHistory && typeof wc.navigationHistory.goBack === "function") {
    wc.navigationHistory.goBack();
    return true;
  }
  wc.goBack();
  return true;
}

function goForward(wc) {
  if (!canGoForward(wc)) return false;
  if (wc.navigationHistory && typeof wc.navigationHistory.goForward === "function") {
    wc.navigationHistory.goForward();
    return true;
  }
  wc.goForward();
  return true;
}

/**
 * Manages real Chromium `WebContentsView` surfaces embedded inside the main
 * `BaseWindow`. Each named surface (e.g. `ide-browser`, `agent:jarvis`) holds
 * its own tab strip, isolated persistent session partition, native context
 * menu, DevTools, Find-in-Page, per-tab zoom, and DPI-accurate bounds.
 */
class BrowserSurfaceManager {
  constructor(hostWindow, mainView, { onStateChange, onShortcut, cdpPort = 0 } = {}) {
    this.hostWindow = hostWindow;
    this.mainView = mainView;
    this.onStateChange = onStateChange || (() => {});
    this.onShortcut = onShortcut || (() => {});
    this.cdpPort = Number(cdpPort) || 0;
    this.surfaces = new Map();
    this.authPopups = new Set();
    this.configuredPartitions = new Set();
  }

  _partitionFor(surfaceId, customPartition) {
    if (typeof customPartition === "string" && customPartition.startsWith("persist:dodaios-")) {
      return customPartition;
    }
    const safe = String(surfaceId || "ide-browser").replace(/[^a-zA-Z0-9._-]/g, "_");
    return `persist:dodaios-browser-${safe}`;
  }

  _configureSession(partition) {
    const ses = session.fromPartition(partition);
    if (this.configuredPartitions.has(partition)) {
      return ses;
    }
    this.configuredPartitions.add(partition);
    const cleanUa = sanitizeChromeUserAgent(ses.getUserAgent());
    if (cleanUa) {
      ses.setUserAgent(cleanUa);
    }
    // Never grant silent hardware permissions to untrusted web pages; deny
    // silently unless explicitly handled, while keeping clipboard/fullscreen smooth.
    ses.setPermissionRequestHandler((_webContents, permission, callback) => {
      const allowed = new Set(["clipboard-read", "clipboard-sanitized-write", "fullscreen"]);
      callback(allowed.has(permission));
    });
    return ses;
  }

  _scaledBounds(bounds) {
    if (!bounds) return { x: 0, y: 0, width: 0, height: 0 };
    let hostZoom = 1.0;
    try {
      if (this.mainView && !this.mainView.webContents.isDestroyed()) {
        hostZoom = this.mainView.webContents.getZoomFactor() || 1.0;
      }
    } catch {
      hostZoom = 1.0;
    }
    const x = Math.max(0, Math.round((Number(bounds.x) || 0) * hostZoom));
    const y = Math.max(0, Math.round((Number(bounds.y) || 0) * hostZoom));
    const width = Math.max(0, Math.round((Number(bounds.width) || 0) * hostZoom));
    const height = Math.max(0, Math.round((Number(bounds.height) || 0) * hostZoom));
    return { x, y, width, height };
  }

  ensureSurface(surfaceId, { partition, url } = {}) {
    const id = String(surfaceId || "ide-browser");
    let surface = this.surfaces.get(id);
    if (!surface) {
      const resolvedPartition = this._partitionFor(id, partition);
      this._configureSession(resolvedPartition);
      surface = {
        id,
        partition: resolvedPartition,
        tabs: [],
        activeTabId: null,
        bounds: { x: 0, y: 0, width: 0, height: 0 },
        visible: false,
        occluded: false,
        inputMode: "interactive",
        findResult: null,
      };
      this.surfaces.set(id, surface);
    }
    if (surface.tabs.length === 0) {
      this._createTab(surface, url || "");
    } else if (url && isAllowedWebUrl(url)) {
      const active = this._activeTab(surface);
      if (active && (!active.url || active.url === "about:blank")) {
        this._loadUrlOnTab(surface, active, url);
      }
    }
    this._syncVisibility(surface);
    this._emitState(surface);
    return this.getSurfaceSnapshot(id);
  }

  _activeTab(surface) {
    if (!surface) return null;
    return surface.tabs.find((t) => t.id === surface.activeTabId) || surface.tabs[0] || null;
  }

  _createTab(surface, initialUrl = "") {
    if (surface.tabs.length >= MAX_TABS_PER_SURFACE) {
      const active = this._activeTab(surface);
      if (active && initialUrl && isAllowedWebUrl(initialUrl)) {
        this._loadUrlOnTab(surface, active, initialUrl);
      }
      return active;
    }
    const tabId = `tab_${crypto.randomBytes(6).toString("hex")}`;
    const view = new WebContentsView({
      webPreferences: {
        partition: surface.partition,
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        spellcheck: true,
        navigateOnDragDrop: false,
      },
    });
    const wc = view.webContents;
    const cleanUa = sanitizeChromeUserAgent(wc.getUserAgent());
    if (cleanUa) {
      wc.setUserAgent(cleanUa);
    }
    const tab = {
      id: tabId,
      view,
      url: isAllowedWebUrl(initialUrl) ? initialUrl : "about:blank",
      title: "",
      favicon: "",
      isLoading: false,
      canGoBack: false,
      canGoForward: false,
      zoomFactor: 1.0,
      devToolsOpen: false,
      attached: false,
      errorText: "",
    };
    this._wireTabEvents(surface, tab);
    surface.tabs.push(tab);
    surface.activeTabId = tab.id;
    if (isAllowedWebUrl(initialUrl)) {
      this._loadUrlOnTab(surface, tab, initialUrl);
    }
    this._syncVisibility(surface);
    this._emitState(surface);
    return tab;
  }

  _wireTabEvents(surface, tab) {
    const wc = tab.view.webContents;
    const syncNav = () => {
      if (wc.isDestroyed()) return;
      const currentUrl = wc.getURL();
      if (currentUrl) tab.url = currentUrl;
      tab.canGoBack = canGoBack(wc);
      tab.canGoForward = canGoForward(wc);
      tab.zoomFactor = clampZoom(wc.getZoomFactor());
      this._emitState(surface);
    };

    wc.on("did-start-loading", () => {
      tab.isLoading = true;
      tab.errorText = "";
      this._emitState(surface);
    });
    wc.on("did-stop-loading", () => {
      tab.isLoading = false;
      syncNav();
    });
    wc.on("did-navigate", (_event, url) => {
      tab.url = url;
      tab.errorText = "";
      syncNav();
    });
    wc.on("did-navigate-in-page", (_event, url) => {
      tab.url = url;
      syncNav();
    });
    wc.on("page-title-updated", (_event, title) => {
      tab.title = String(title || "");
      this._emitState(surface);
    });
    wc.on("page-favicon-updated", (_event, favicons) => {
      tab.favicon = Array.isArray(favicons) && favicons[0] ? String(favicons[0]) : "";
      this._emitState(surface);
    });
    wc.on("did-fail-load", (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      // -3 is ERR_ABORTED (normal on redirect or user reload/stop)
      if (!isMainFrame || errorCode === -3) return;
      tab.isLoading = false;
      tab.errorText = `${errorDescription || "Load failed"} (${errorCode}) — ${validatedURL || tab.url}`;
      this._emitState(surface);
    });
    wc.on("devtools-opened", () => {
      tab.devToolsOpen = true;
      this._emitState(surface);
    });
    wc.on("devtools-closed", () => {
      tab.devToolsOpen = false;
      this._emitState(surface);
    });
    wc.on("found-in-page", (_event, result) => {
      if (surface.activeTabId !== tab.id) return;
      surface.findResult = {
        activeMatchOrdinal: result.activeMatchOrdinal || 0,
        matches: result.matches || 0,
        finalUpdate: Boolean(result.finalUpdate),
      };
      this._emitState(surface);
    });

    // Block dangerous schemes on direct navigation while permitting http(s)/about:blank.
    wc.on("will-navigate", (event, targetUrl) => {
      if (targetUrl !== "about:blank" && !isAllowedWebUrl(targetUrl)) {
        event.preventDefault();
      }
    });

    // Open target="_blank" / middle-click links inside a new tab of this surface,
    // except OAuth/auth popups which need a child window sharing the session partition.
    wc.setWindowOpenHandler(({ url, features }) => {
      if (!isAllowedWebUrl(url)) {
        return { action: "deny" };
      }
      if (shouldOpenAsAuthPopup(url, features)) {
        return {
          action: "allow",
          overrideBrowserWindowOptions: {
            width: 520,
            height: 680,
            autoHideMenuBar: true,
            webPreferences: {
              partition: surface.partition,
              contextIsolation: true,
              nodeIntegration: false,
              sandbox: true,
            },
          },
        };
      }
      this._createTab(surface, url);
      return { action: "deny" };
    });

    wc.on("did-create-window", (childWin) => {
      this.authPopups.add(childWin);
      const childUa = sanitizeChromeUserAgent(childWin.webContents.getUserAgent());
      if (childUa) childWin.webContents.setUserAgent(childUa);
      childWin.on("closed", () => this.authPopups.delete(childWin));
    });

    // Native right-click context menu (Copy, Paste, Spellcheck, Open in New Tab, Inspect Element)
    wc.on("context-menu", (_event, params) => {
      this._showContextMenu(surface, tab, params);
    });

    // Browser keyboard shortcuts forwarded cleanly to the host or executed natively.
    wc.on("before-input-event", (event, input) => {
      if (input.type !== "keyDown") return;
      const mod = process.platform === "darwin" ? input.meta : input.control;
      const key = String(input.key || "").toLowerCase();
      if (mod && !input.alt && !input.shift) {
        if (key === "l") {
          event.preventDefault();
          this.onShortcut({ surfaceId: surface.id, action: "focus-address" });
          return;
        }
        if (key === "f") {
          event.preventDefault();
          this.onShortcut({ surfaceId: surface.id, action: "find" });
          return;
        }
        if (key === "t") {
          event.preventDefault();
          this._createTab(surface, "");
          this.onShortcut({ surfaceId: surface.id, action: "focus-address" });
          return;
        }
        if (key === "w") {
          event.preventDefault();
          if (surface.tabs.length > 1) {
            this.closeTab(surface.id, tab.id);
          }
          return;
        }
        if (key === "r") {
          event.preventDefault();
          wc.reload();
          return;
        }
        if (key === "=" || key === "+") {
          event.preventDefault();
          this.setZoom(surface.id, tab.zoomFactor + 0.1);
          return;
        }
        if (key === "-") {
          event.preventDefault();
          this.setZoom(surface.id, tab.zoomFactor - 0.1);
          return;
        }
        if (key === "0") {
          event.preventDefault();
          this.setZoom(surface.id, 1.0);
          return;
        }
      }
      if (key === "f5") {
        event.preventDefault();
        wc.reload();
      } else if (key === "f12" || (mod && input.shift && key === "i")) {
        event.preventDefault();
        this.toggleDevTools(surface.id);
      } else if (input.alt && key === "arrowleft") {
        event.preventDefault();
        goBack(wc);
      } else if (input.alt && key === "arrowright") {
        event.preventDefault();
        goForward(wc);
      }
    });

    // Support hardware Mouse Back/Forward side buttons (Windows/Linux app-command)
    wc.on("zoom-changed", (_event, direction) => {
      const delta = direction === "in" ? 0.1 : -0.1;
      this.setZoom(surface.id, tab.zoomFactor + delta);
    });
  }

  _showContextMenu(surface, tab, params) {
    const wc = tab.view.webContents;
    if (wc.isDestroyed()) return;
    const template = [];

    if (params.misspelledWord && Array.isArray(params.dictionarySuggestions)) {
      for (const suggestion of params.dictionarySuggestions.slice(0, 5)) {
        template.push({
          label: suggestion,
          click: () => wc.replaceMisspelling(suggestion),
        });
      }
      if (template.length > 0) template.push({ type: "separator" });
    }

    if (params.linkURL && isAllowedWebUrl(params.linkURL)) {
      template.push(
        {
          label: "Open Link in New Tab",
          click: () => this._createTab(surface, params.linkURL),
        },
        {
          label: "Open Link in External Browser",
          click: () => void shell.openExternal(params.linkURL),
        },
        {
          label: "Copy Link Address",
          click: () => clipboard.writeText(params.linkURL),
        },
        { type: "separator" },
      );
    }

    if (params.selectionText) {
      template.push({ label: "Copy", role: "copy" });
    }
    if (params.isEditable) {
      template.push(
        { label: "Cut", role: "cut", enabled: Boolean(params.editFlags && params.editFlags.canCut) },
        { label: "Copy", role: "copy", enabled: Boolean(params.editFlags && params.editFlags.canCopy) },
        { label: "Paste", role: "paste", enabled: Boolean(params.editFlags && params.editFlags.canPaste) },
        { label: "Select All", role: "selectAll" },
        { type: "separator" },
      );
    } else if (params.selectionText) {
      template.push({ label: "Select All", role: "selectAll" }, { type: "separator" });
    }

    if (params.mediaType === "image" && params.srcURL) {
      template.push(
        { label: "Copy Image", click: () => wc.copyImageAt(params.x, params.y) },
        { label: "Copy Image Address", click: () => clipboard.writeText(params.srcURL) },
        { type: "separator" },
      );
    }

    template.push(
      { label: "Back", enabled: canGoBack(wc), click: () => goBack(wc) },
      { label: "Forward", enabled: canGoForward(wc), click: () => goForward(wc) },
      { label: "Reload", click: () => wc.reload() },
      { type: "separator" },
      {
        label: "Inspect Element",
        click: () => {
          if (!wc.isDevToolsOpened()) {
            wc.openDevTools({ mode: "detach" });
          }
          wc.inspectElement(params.x, params.y);
        },
      },
    );

    const menu = Menu.buildFromTemplate(template);
    menu.popup({ window: this.hostWindow });
  }

  _loadUrlOnTab(surface, tab, url) {
    if (!tab || tab.view.webContents.isDestroyed()) return false;
    if (!isAllowedWebUrl(url)) return false;
    tab.url = url;
    tab.errorText = "";
    tab.isLoading = true;
    this._emitState(surface);
    tab.view.webContents.loadURL(url).catch((err) => {
      if (err && err.code === "ERR_ABORTED") return;
      tab.isLoading = false;
      tab.errorText = err ? String(err.message || err) : "Navigation failed";
      this._emitState(surface);
    });
    return true;
  }

  _syncVisibility(surface) {
    if (!this.hostWindow || this.hostWindow.isDestroyed()) return;
    const scaled = this._scaledBounds(surface.bounds);
    const shouldShow =
      surface.visible && !surface.occluded && scaled.width > 0 && scaled.height > 0;
    for (const tab of surface.tabs) {
      const isActive = tab.id === surface.activeTabId;
      const showThis = shouldShow && isActive;
      if (showThis) {
        if (!tab.attached) {
          this.hostWindow.contentView.addChildView(tab.view);
          tab.attached = true;
        }
        tab.view.setBounds(scaled);
        if (typeof tab.view.setVisible === "function") {
          tab.view.setVisible(true);
        }
      } else {
        if (typeof tab.view.setVisible === "function") {
          tab.view.setVisible(false);
        }
        if (tab.attached) {
          this.hostWindow.contentView.removeChildView(tab.view);
          tab.attached = false;
        }
      }
    }
  }

  syncAllBounds() {
    for (const surface of this.surfaces.values()) {
      this._syncVisibility(surface);
    }
  }

  setBounds(surfaceId, bounds, { visible, occluded } = {}) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    if (bounds && typeof bounds === "object") {
      surface.bounds = {
        x: Number(bounds.x) || 0,
        y: Number(bounds.y) || 0,
        width: Math.max(0, Number(bounds.width) || 0),
        height: Math.max(0, Number(bounds.height) || 0),
      };
    }
    if (typeof visible === "boolean") surface.visible = visible;
    if (typeof occluded === "boolean") surface.occluded = occluded;
    this._syncVisibility(surface);
    return { ok: true };
  }

  setVisible(surfaceId, visible) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    surface.visible = Boolean(visible);
    this._syncVisibility(surface);
    return { ok: true };
  }

  setOccluded(surfaceId, occluded) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    surface.occluded = Boolean(occluded);
    this._syncVisibility(surface);
    return { ok: true };
  }

  navigate(surfaceId, url) {
    const surface = this.surfaces.get(String(surfaceId)) || this.ensureSurface(surfaceId);
    const active = this._activeTab(this.surfaces.get(String(surfaceId)));
    if (!active || !isAllowedWebUrl(url)) {
      return { ok: false, reason: "bad_url" };
    }
    this._loadUrlOnTab(this.surfaces.get(String(surfaceId)), active, url);
    return { ok: true, state: this.getSurfaceSnapshot(surfaceId) };
  }

  newTab(surfaceId, url = "") {
    if (!this.surfaces.has(String(surfaceId))) {
      this.ensureSurface(surfaceId, { url });
      return { ok: true, state: this.getSurfaceSnapshot(surfaceId) };
    }
    const surface = this.surfaces.get(String(surfaceId));
    const tab = this._createTab(surface, url);
    return { ok: Boolean(tab), tabId: tab ? tab.id : null, state: this.getSurfaceSnapshot(surfaceId) };
  }

  switchTab(surfaceId, tabId) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    const target = surface.tabs.find((t) => t.id === tabId);
    if (!target) return { ok: false, reason: "unknown_tab" };
    surface.activeTabId = target.id;
    surface.findResult = null;
    this._syncVisibility(surface);
    this._emitState(surface);
    return { ok: true, state: this.getSurfaceSnapshot(surfaceId) };
  }

  closeTab(surfaceId, tabId) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    const index = surface.tabs.findIndex((t) => t.id === tabId);
    if (index === -1) return { ok: false, reason: "unknown_tab" };
    const [removed] = surface.tabs.splice(index, 1);
    if (removed.attached && !this.hostWindow.isDestroyed()) {
      this.hostWindow.contentView.removeChildView(removed.view);
    }
    if (!removed.view.webContents.isDestroyed()) {
      removed.view.webContents.close();
    }
    if (surface.tabs.length === 0) {
      surface.activeTabId = null;
    } else if (surface.activeTabId === removed.id) {
      const next = surface.tabs[Math.min(index, surface.tabs.length - 1)];
      surface.activeTabId = next.id;
    }
    surface.findResult = null;
    this._syncVisibility(surface);
    this._emitState(surface);
    return { ok: true, state: this.getSurfaceSnapshot(surfaceId) };
  }

  action(surfaceId, op, args = {}) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    const active = this._activeTab(surface);
    if (!active || active.view.webContents.isDestroyed()) {
      return { ok: false, reason: "no_active_tab" };
    }
    const wc = active.view.webContents;
    switch (op) {
      case "back":
        return { ok: goBack(wc) };
      case "forward":
        return { ok: goForward(wc) };
      case "reload":
        wc.reload();
        return { ok: true };
      case "stop":
        wc.stop();
        return { ok: true };
      case "zoom":
        return this.setZoom(surfaceId, args.factor);
      case "devtools":
        return this.toggleDevTools(surfaceId);
      case "find":
        return this.findInPage(surfaceId, args.text, args);
      case "stop-find":
        wc.stopFindInPage("clearSelection");
        surface.findResult = null;
        this._emitState(surface);
        return { ok: true };
      case "focus":
        wc.focus();
        return { ok: true };
      default:
        return { ok: false, reason: "unknown_action" };
    }
  }

  setZoom(surfaceId, factor) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (!surface || !active || active.view.webContents.isDestroyed()) {
      return { ok: false, reason: "no_active_tab" };
    }
    const clamped = clampZoom(factor);
    active.view.webContents.setZoomFactor(clamped);
    active.zoomFactor = clamped;
    this._emitState(surface);
    return { ok: true, zoomFactor: clamped };
  }

  toggleDevTools(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (!surface || !active || active.view.webContents.isDestroyed()) {
      return { ok: false, reason: "no_active_tab" };
    }
    const wc = active.view.webContents;
    if (wc.isDevToolsOpened()) {
      wc.closeDevTools();
      active.devToolsOpen = false;
    } else {
      wc.openDevTools({ mode: "detach" });
      active.devToolsOpen = true;
    }
    this._emitState(surface);
    return { ok: true, devToolsOpen: active.devToolsOpen };
  }

  findInPage(surfaceId, text, options = {}) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (!surface || !active || active.view.webContents.isDestroyed()) {
      return { ok: false, reason: "no_active_tab" };
    }
    const query = String(text || "");
    if (!query) {
      active.view.webContents.stopFindInPage("clearSelection");
      surface.findResult = null;
      this._emitState(surface);
      return { ok: true };
    }
    active.view.webContents.findInPage(query, {
      forward: options.forward !== false,
      findNext: Boolean(options.findNext),
      matchCase: Boolean(options.matchCase),
    });
    return { ok: true };
  }

  async captureSnapshot(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (!surface || !active || active.view.webContents.isDestroyed()) {
      return { ok: false, dataUrl: "" };
    }
    try {
      const image = await active.view.webContents.capturePage();
      return { ok: true, dataUrl: image.toDataURL() };
    } catch {
      return { ok: false, dataUrl: "" };
    }
  }

  async getCdpTargetInfo(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (!surface || !active || active.view.webContents.isDestroyed()) {
      return { ok: false, reason: "no_active_tab" };
    }
    const wc = active.view.webContents;
    let targetId = "";
    try {
      if (!wc.debugger.isAttached()) {
        wc.debugger.attach("1.3");
      }
      const info = await wc.debugger.sendCommand("Target.getTargetInfo");
      targetId = info && info.targetInfo ? String(info.targetInfo.targetId || "") : "";
      wc.debugger.detach();
    } catch {
      targetId = "";
    }
    return {
      ok: true,
      surfaceId: surface.id,
      tabId: active.id,
      url: active.url,
      cdpUrl: this.cdpPort > 0 ? `http://127.0.0.1:${this.cdpPort}` : "",
      cdpTargetId: targetId,
      partition: surface.partition,
    };
  }

  getSurfaceSnapshot(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return null;
    const active = this._activeTab(surface);
    return {
      surfaceId: surface.id,
      partition: surface.partition,
      visible: surface.visible,
      occluded: surface.occluded,
      activeTabId: active ? active.id : null,
      url: active ? active.url : "",
      title: active ? active.title : "",
      favicon: active ? active.favicon : "",
      isLoading: active ? active.isLoading : false,
      canGoBack: active ? active.canGoBack : false,
      canGoForward: active ? active.canGoForward : false,
      zoomFactor: active ? active.zoomFactor : 1.0,
      devToolsOpen: active ? active.devToolsOpen : false,
      errorText: active ? active.errorText : "",
      findResult: surface.findResult,
      cdpUrl: this.cdpPort > 0 ? `http://127.0.0.1:${this.cdpPort}` : "",
      tabs: surface.tabs.map((t) => ({
        id: t.id,
        url: t.url,
        title: t.title,
        favicon: t.favicon,
        isLoading: t.isLoading,
      })),
    };
  }

  listSurfaces() {
    return Array.from(this.surfaces.keys()).map((id) => this.getSurfaceSnapshot(id));
  }

  _emitState(surface) {
    const snap = this.getSurfaceSnapshot(surface.id);
    if (snap) {
      this.onStateChange(snap);
    }
  }

  destroySurface(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return;
    for (const tab of surface.tabs) {
      if (tab.attached && !this.hostWindow.isDestroyed()) {
        this.hostWindow.contentView.removeChildView(tab.view);
      }
      if (!tab.view.webContents.isDestroyed()) {
        tab.view.webContents.close();
      }
    }
    this.surfaces.delete(String(surfaceId));
  }

  destroyAll() {
    for (const popup of this.authPopups) {
      if (!popup.isDestroyed()) popup.close();
    }
    this.authPopups.clear();
    for (const id of Array.from(this.surfaces.keys())) {
      this.destroySurface(id);
    }
  }
}

module.exports = { BrowserSurfaceManager, clampZoom };
