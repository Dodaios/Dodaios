"use strict";

const { BrowserWindow, Menu, WebContentsView, clipboard, session, shell } = require("electron");
const crypto = require("node:crypto");
const { isAllowedWebUrl, sanitizeChromeUserAgent, shouldOpenAsAuthPopup } = require("./user_agent");
const { buildAnnotationOverlayScript } = require("./annotation_overlay");

const MAX_ANNOTATIONS_PER_TAB = 50;

function sanitizeAnnotationList(list) {
  if (!Array.isArray(list)) return [];
  const out = [];
  for (const raw of list.slice(0, MAX_ANNOTATIONS_PER_TAB)) {
    if (!raw || typeof raw !== "object") continue;
    const comment = typeof raw.comment === "string" ? raw.comment.trim().slice(0, 4000) : "";
    if (!comment) continue;
    const rect = raw.rect && typeof raw.rect === "object"
      ? {
          x: Number(raw.rect.x) || 0,
          y: Number(raw.rect.y) || 0,
          width: Math.max(1, Number(raw.rect.width) || 1),
          height: Math.max(1, Number(raw.rect.height) || 1),
        }
      : { x: 0, y: 0, width: 1, height: 1 };
    const pageRect = raw.pageRect && typeof raw.pageRect === "object"
      ? {
          x: Number(raw.pageRect.x) || 0,
          y: Number(raw.pageRect.y) || 0,
          width: Math.max(1, Number(raw.pageRect.width) || 1),
          height: Math.max(1, Number(raw.pageRect.height) || 1),
        }
      : { ...rect };
    out.push({
      ...raw,
      id: typeof raw.id === "string" && raw.id ? raw.id.slice(0, 80) : `ann_${out.length + 1}`,
      number: out.length + 1,
      kind: raw.kind === "region" ? "region" : "element",
      url: typeof raw.url === "string" ? raw.url.slice(0, 4096) : "",
      pageTitle: typeof raw.pageTitle === "string" ? raw.pageTitle.slice(0, 512) : "",
      comment,
      rect,
      pageRect,
      createdAt: Number(raw.createdAt) || Date.now(),
    });
  }
  return out;
}

const DEFAULT_ZOOM_MIN = 0.25;
const DEFAULT_ZOOM_MAX = 3.0;
const MAX_TABS_PER_SURFACE = 24;
const DEFAULT_HIBERNATE_AFTER_MS = 15 * 60 * 1000;
const HIBERNATE_SWEEP_INTERVAL_MS = 60 * 1000;
const HIDDEN_FRAME_RATE = 1;
const ACTIVE_FRAME_RATE = 60;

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
  constructor(
    hostWindow,
    mainView,
    {
      onStateChange,
      onShortcut,
      onAnnotations,
      cdpPort = 0,
      hibernateAfterMs = DEFAULT_HIBERNATE_AFTER_MS,
      sweepIntervalMs = HIBERNATE_SWEEP_INTERVAL_MS,
      spellcheck = false,
    } = {},
  ) {
    this.hostWindow = hostWindow;
    this.mainView = mainView;
    this.onStateChange = onStateChange || (() => {});
    this.onShortcut = onShortcut || (() => {});
    this.onAnnotations = onAnnotations || (() => {});
    this.cdpPort = Number(cdpPort) || 0;
    this.hibernateAfterMs = Math.max(0, Number(hibernateAfterMs) || 0);
    this.sweepIntervalMs = Math.max(1000, Number(sweepIntervalMs) || HIBERNATE_SWEEP_INTERVAL_MS);
    this.spellcheck = Boolean(spellcheck);
    this.hostVisible = true;
    this.surfaces = new Map();
    this.authPopups = new Set();
    this.configuredPartitions = new Set();
    this._hibernateTimer = null;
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
    let x = Math.max(0, Math.round((Number(bounds.x) || 0) * hostZoom));
    let y = Math.max(0, Math.round((Number(bounds.y) || 0) * hostZoom));
    let width = Math.max(0, Math.round((Number(bounds.width) || 0) * hostZoom));
    let height = Math.max(0, Math.round((Number(bounds.height) || 0) * hostZoom));
    // Clamp native child view bounds to the host window's content area so a
    // stale or shrinking layout never leaves a view overflowing the frame.
    if (this.hostWindow && !this.hostWindow.isDestroyed() && typeof this.hostWindow.getContentSize === "function") {
      const [contentW, contentH] = this.hostWindow.getContentSize();
      if (Number.isFinite(contentW) && contentW > 0 && Number.isFinite(contentH) && contentH > 0) {
        x = Math.min(x, contentW);
        y = Math.min(y, contentH);
        width = Math.min(width, Math.max(0, contentW - x));
        height = Math.min(height, Math.max(0, contentH - y));
      }
    }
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

  _buildTabView(surface) {
    const view = new WebContentsView({
      webPreferences: {
        partition: surface.partition,
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        spellcheck: this.spellcheck,
        backgroundThrottling: true,
        navigateOnDragDrop: false,
      },
    });
    const wc = view.webContents;
    const cleanUa = sanitizeChromeUserAgent(wc.getUserAgent());
    if (cleanUa) {
      wc.setUserAgent(cleanUa);
    }
    if (typeof wc.setBackgroundThrottling === "function") {
      wc.setBackgroundThrottling(true);
    }
    return view;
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
    const view = this._buildTabView(surface);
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
      hibernated: false,
      hiddenSince: 0,
      autoMuted: false,
      errorText: "",
      annotateMode: false,
      annotPrefix: "",
      annotLabels: {},
      annotations: [],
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

  _tabWebContents(tab) {
    if (!tab || tab.hibernated || !tab.view || !tab.view.webContents) return null;
    return tab.view.webContents.isDestroyed() ? null : tab.view.webContents;
  }

  _reviveTab(surface, tab) {
    if (!tab || !tab.hibernated) return this._tabWebContents(tab);
    const view = this._buildTabView(surface);
    tab.view = view;
    tab.hibernated = false;
    tab.attached = false;
    tab.autoMuted = false;
    tab.hiddenSince = 0;
    this._wireTabEvents(surface, tab);
    const wc = view.webContents;
    if (tab.zoomFactor !== 1.0 && typeof wc.setZoomFactor === "function") {
      wc.setZoomFactor(tab.zoomFactor);
    }
    if (tab.url && isAllowedWebUrl(tab.url)) {
      this._loadUrlOnTab(surface, tab, tab.url);
    }
    return wc;
  }

  _applyTabPowerState(tab, isVisible) {
    const wc = this._tabWebContents(tab);
    if (!wc) return;
    if (typeof wc.setBackgroundThrottling === "function") {
      // A visible side panel is on screen. Leaving the throttle on pauses
      // that page's loading spinners until the next click.
      wc.setBackgroundThrottling(!isVisible);
    }
    if (isVisible) {
      tab.hiddenSince = 0;
      if (typeof wc.setFrameRate === "function") {
        wc.setFrameRate(ACTIVE_FRAME_RATE);
      }
      if (tab.autoMuted && typeof wc.setAudioMuted === "function") {
        wc.setAudioMuted(false);
        tab.autoMuted = false;
      }
    } else {
      if (!tab.hiddenSince) {
        tab.hiddenSince = Date.now();
      }
      if (typeof wc.setFrameRate === "function") {
        wc.setFrameRate(HIDDEN_FRAME_RATE);
      }
      if (typeof wc.setAudioMuted === "function") {
        const alreadyMuted = typeof wc.isAudioMuted === "function" ? wc.isAudioMuted() : false;
        if (!alreadyMuted) {
          wc.setAudioMuted(true);
          tab.autoMuted = true;
        }
      }
    }
  }

  _syncHibernateTimer() {
    if (this.hibernateAfterMs <= 0) return;
    let hasHiddenLiveTab = false;
    for (const surface of this.surfaces.values()) {
      for (const tab of surface.tabs) {
        if (!tab.hibernated && tab.hiddenSince > 0 && this._tabWebContents(tab)) {
          hasHiddenLiveTab = true;
          break;
        }
      }
      if (hasHiddenLiveTab) break;
    }
    if (hasHiddenLiveTab && !this._hibernateTimer) {
      this._hibernateTimer = setInterval(() => this.hibernateIdleTabs(), this.sweepIntervalMs);
      if (typeof this._hibernateTimer.unref === "function") {
        this._hibernateTimer.unref();
      }
    } else if (!hasHiddenLiveTab && this._hibernateTimer) {
      clearInterval(this._hibernateTimer);
      this._hibernateTimer = null;
    }
  }

  hibernateIdleTabs(nowMs = Date.now()) {
    if (this.hibernateAfterMs <= 0) return 0;
    let hibernatedCount = 0;
    for (const surface of this.surfaces.values()) {
      const surfaceVisible =
        this.hostVisible && surface.visible && !surface.occluded;
      let changed = false;
      for (const tab of surface.tabs) {
        if (tab.hibernated || !tab.hiddenSince) continue;
        if (surfaceVisible && tab.id === surface.activeTabId) continue;
        if (tab.devToolsOpen || tab.annotateMode) continue;
        if (nowMs - tab.hiddenSince < this.hibernateAfterMs) continue;
        if (!tab.url || tab.url === "about:blank") continue;
        if (tab.attached && this.hostWindow && !this.hostWindow.isDestroyed()) {
          this.hostWindow.contentView.removeChildView(tab.view);
          tab.attached = false;
        }
        const wc = this._tabWebContents(tab);
        if (wc) {
          wc.close();
        }
        tab.view = null;
        tab.hibernated = true;
        tab.isLoading = false;
        tab.autoMuted = false;
        hibernatedCount += 1;
        changed = true;
      }
      if (changed) {
        this._emitState(surface);
      }
    }
    this._syncHibernateTimer();
    return hibernatedCount;
  }

  setHostVisible(visible) {
    const next = Boolean(visible);
    if (this.hostVisible === next) return;
    this.hostVisible = next;
    this.syncAllBounds();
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
    wc.on("did-finish-load", () => {
      if (tab.annotateMode || tab.annotations.length > 0) {
        void this._injectAnnotationOverlay(surface, tab);
      }
    });
    wc.on("console-message", (eventOrDetails, _level, messageArg) => {
      if (!tab.annotPrefix) return;
      const msg =
        typeof messageArg === "string"
          ? messageArg
          : eventOrDetails && typeof eventOrDetails.message === "string"
            ? eventOrDetails.message
            : "";
      if (!msg || !msg.startsWith(tab.annotPrefix)) return;
      try {
        const payload = JSON.parse(msg.slice(tab.annotPrefix.length));
        if (!payload || typeof payload !== "object") return;
        if (payload.type === "update") {
          tab.annotations = sanitizeAnnotationList(payload.annotations);
          this._emitAnnotations(surface, tab);
          this._emitState(surface);
        } else if (payload.type === "draft" && payload.draft && typeof payload.draft === "object") {
          if (this.mainView && !this.mainView.webContents.isDestroyed()) {
            this.mainView.webContents.focus();
          }
          this._emitAnnotations(surface, tab, payload.draft);
        } else if (payload.type === "exit") {
          tab.annotateMode = false;
          this._emitAnnotations(surface, tab, null);
          this._emitState(surface);
        }
      } catch {
        // Ignore malformed annotation messages.
      }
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
      } else if (mod && input.shift && key === "a") {
        event.preventDefault();
        this.onShortcut({ surfaceId: surface.id, action: "toggle-annotate" });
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
    const zoom = wc.getZoomFactor() || 1;
    const cssX = Math.round((Number(params.x) || 0) / zoom);
    const cssY = Math.round((Number(params.y) || 0) / zoom);
    const annotCount = Array.isArray(tab.annotations) ? tab.annotations.length : 0;

    // Top-level annotation actions so users can comment on any element or manage
    // comments directly via right-click without reaching for the toolbar.
    template.push(
      {
        label: "Comment on this element…",
        click: () => {
          void this.annotateAtPoint(surface.id, cssX, cssY);
        },
      },
      {
        label: tab.annotateMode ? "Exit Annotation Mode" : "Start Annotation Mode",
        type: "checkbox",
        checked: Boolean(tab.annotateMode),
        click: () => {
          void this.setAnnotateMode(surface.id, !tab.annotateMode);
        },
      },
    );
    if (annotCount > 0) {
      template.push(
        {
          label:
            annotCount === 1
              ? "Attach 1 comment to prompt"
              : `Attach ${annotCount} comments to prompt`,
          click: () => {
            this.onShortcut({ surfaceId: surface.id, action: "attach-annotations" });
          },
        },
        {
          label: "Clear comments",
          click: () => {
            void this.syncAnnotations(surface.id, []);
          },
        },
      );
    }
    template.push({ type: "separator" });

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
    if (tab.hibernated) {
      this._reviveTab(surface, tab);
    }
    const wc = this._tabWebContents(tab);
    if (!wc) return false;
    tab.errorText = "";
    tab.isLoading = true;
    this._emitState(surface);
    wc.loadURL(url).catch((err) => {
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
      this.hostVisible &&
      surface.visible &&
      !surface.occluded &&
      scaled.width > 0 &&
      scaled.height > 0;
    for (const tab of surface.tabs) {
      const isActive = tab.id === surface.activeTabId;
      const showThis = shouldShow && isActive;
      if (showThis) {
        if (tab.hibernated) {
          this._reviveTab(surface, tab);
        }
        if (tab.view) {
          if (!tab.attached) {
            this.hostWindow.contentView.addChildView(tab.view);
            tab.attached = true;
          }
          tab.view.setBounds(scaled);
          if (typeof tab.view.setVisible === "function") {
            tab.view.setVisible(true);
          }
          this._applyTabPowerState(tab, true);
        }
      } else {
        if (tab.view) {
          if (typeof tab.view.setVisible === "function") {
            tab.view.setVisible(false);
          }
          if (tab.attached) {
            this.hostWindow.contentView.removeChildView(tab.view);
            tab.attached = false;
          }
          this._applyTabPowerState(tab, false);
        }
      }
    }
    this._syncHibernateTimer();
  }

  syncAllBounds() {
    for (const surface of this.surfaces.values()) {
      this._syncVisibility(surface);
    }
  }

  /**
   * Detach and hide every native browser surface without destroying its tabs
   * or session state. Called whenever the host renderer reloads, navigates to
   * a new document, or crashes so stale WebContentsViews never stay layered
   * over loading screens or unrelated views.
   */
  hideAllSurfaces() {
    for (const surface of this.surfaces.values()) {
      surface.visible = false;
      surface.occluded = false;
      this._syncVisibility(surface);
      this._emitState(surface);
    }
    return { ok: true };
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
    if (!isAllowedWebUrl(url)) {
      return { ok: false, reason: "bad_url" };
    }
    const id = String(surfaceId);
    if (!this.surfaces.has(id)) {
      this.ensureSurface(id, { url });
      return { ok: true, state: this.getSurfaceSnapshot(id) };
    }
    const surface = this.surfaces.get(id);
    const active = this._activeTab(surface);
    if (!active) {
      this._createTab(surface, url);
      return { ok: true, state: this.getSurfaceSnapshot(id) };
    }
    this._loadUrlOnTab(surface, active, url);
    return { ok: true, state: this.getSurfaceSnapshot(id) };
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
    this._emitAnnotations(surface, target);
    this._emitState(surface);
    return { ok: true, state: this.getSurfaceSnapshot(surfaceId) };
  }

  closeTab(surfaceId, tabId) {
    const surface = this.surfaces.get(String(surfaceId));
    if (!surface) return { ok: false, reason: "unknown_surface" };
    const index = surface.tabs.findIndex((t) => t.id === tabId);
    if (index === -1) return { ok: false, reason: "unknown_tab" };
    const [removed] = surface.tabs.splice(index, 1);
    if (removed.attached && removed.view && !this.hostWindow.isDestroyed()) {
      this.hostWindow.contentView.removeChildView(removed.view);
    }
    const removedWc = this._tabWebContents(removed);
    if (removedWc) {
      removedWc.close();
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
    if (active && active.hibernated) {
      this._reviveTab(surface, active);
    }
    const wc = this._tabWebContents(active);
    if (!active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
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
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    const clamped = clampZoom(factor);
    wc.setZoomFactor(clamped);
    active.zoomFactor = clamped;
    this._emitState(surface);
    return { ok: true, zoomFactor: clamped };
  }

  toggleDevTools(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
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
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    const query = String(text || "");
    if (!query) {
      wc.stopFindInPage("clearSelection");
      surface.findResult = null;
      this._emitState(surface);
      return { ok: true };
    }
    wc.findInPage(query, {
      forward: options.forward !== false,
      findNext: Boolean(options.findNext),
      matchCase: Boolean(options.matchCase),
    });
    return { ok: true };
  }

  async captureSnapshot(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, dataUrl: "" };
    }
    try {
      const image = await wc.capturePage();
      return { ok: true, dataUrl: image.toDataURL() };
    } catch {
      return { ok: false, dataUrl: "" };
    }
  }

  _ensureAnnotPrefix(tab) {
    if (!tab.annotPrefix) {
      tab.annotPrefix = `__DODAIOS_ANNOT_${crypto.randomBytes(8).toString("hex")}__`;
    }
    return tab.annotPrefix;
  }

  async _injectAnnotationOverlay(surface, tab) {
    const wc = this._tabWebContents(tab);
    if (!tab || !wc) return false;
    const prefix = this._ensureAnnotPrefix(tab);
    const script = buildAnnotationOverlayScript({
      channelPrefix: prefix,
      initialAnnotations: tab.annotations,
      active: tab.annotateMode,
      labels: tab.annotLabels,
    });
    try {
      await wc.executeJavaScript(script, true);
      return true;
    } catch {
      return false;
    }
  }

  _emitAnnotations(surface, tab, draft = undefined) {
    if (!surface || !tab) return;
    const payload = {
      surfaceId: surface.id,
      tabId: tab.id,
      annotateMode: Boolean(tab.annotateMode),
      annotations: tab.annotations.slice(),
    };
    if (draft !== undefined) {
      payload.draft = draft;
    }
    this.onAnnotations(payload);
  }

  async setAnnotateMode(surfaceId, enabled, labels = {}) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    active.annotateMode = Boolean(enabled);
    if (labels && typeof labels === "object") {
      active.annotLabels = { ...active.annotLabels, ...labels };
    }
    if (active.annotateMode) {
      await this._injectAnnotationOverlay(surface, active);
    } else if (active.annotPrefix) {
      const key = JSON.stringify(active.annotPrefix);
      await wc
        .executeJavaScript(`window[${key}] && window[${key}].setActive(false);`, true)
        .catch(() => {});
    }
    this._emitAnnotations(surface, active);
    this._emitState(surface);
    return {
      ok: true,
      annotateMode: active.annotateMode,
      annotations: active.annotations.slice(),
    };
  }

  async annotateAtPoint(surfaceId, x, y) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    active.annotateMode = true;
    await this._injectAnnotationOverlay(surface, active);
    const key = JSON.stringify(active.annotPrefix);
    const px = Number(x) || 0;
    const py = Number(y) || 0;
    await wc
      .executeJavaScript(`window[${key}] && window[${key}].annotateAtPoint(${px}, ${py});`, true)
      .catch(() => {});
    this._emitAnnotations(surface, active);
    this._emitState(surface);
    return { ok: true };
  }

  async syncAnnotations(surfaceId, annotations) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    active.annotations = sanitizeAnnotationList(annotations);
    if (active.annotPrefix) {
      const key = JSON.stringify(active.annotPrefix);
      const serialized = JSON.stringify(active.annotations);
      await wc
        .executeJavaScript(
          `if (window[${key}]) { window[${key}].clearDraft && window[${key}].clearDraft(); window[${key}].syncAnnotations(${serialized}); }`,
          true,
        )
        .catch(() => {});
    }
    this._emitAnnotations(surface, active);
    this._emitState(surface);
    return { ok: true, annotations: active.annotations.slice() };
  }

  async focusAnnotation(surfaceId, annotationId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
    await this._injectAnnotationOverlay(surface, active);
    const key = JSON.stringify(active.annotPrefix);
    const idJson = JSON.stringify(String(annotationId || ""));
    await wc
      .executeJavaScript(`window[${key}] && window[${key}].focusAnnotation(${idJson});`, true)
      .catch(() => {});
    return { ok: true };
  }

  async captureAnnotatedSnapshot(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, dataUrl: "", annotations: [], url: "", title: "" };
    }
    await this._injectAnnotationOverlay(surface, active);
    const key = JSON.stringify(active.annotPrefix);
    try {
      await wc
        .executeJavaScript(
          `new Promise((resolve) => {
            if (window[${key}]) window[${key}].setCaptureMode(true);
            requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)));
          })`,
          true,
        )
        .catch(() => {});
      const image = await wc.capturePage();
      return {
        ok: true,
        dataUrl: image.toDataURL(),
        annotations: active.annotations.slice(),
        url: active.url || "",
        title: active.title || "",
      };
    } catch {
      return {
        ok: false,
        dataUrl: "",
        annotations: active.annotations.slice(),
        url: active.url || "",
        title: active.title || "",
      };
    } finally {
      if (!wc.isDestroyed()) {
        await wc
          .executeJavaScript(`window[${key}] && window[${key}].setCaptureMode(false);`, true)
          .catch(() => {});
      }
    }
  }

  async getCdpTargetInfo(surfaceId) {
    const surface = this.surfaces.get(String(surfaceId));
    const active = this._activeTab(surface);
    if (active && active.hibernated) {
      this._reviveTab(surface, active);
    }
    const wc = this._tabWebContents(active);
    if (!surface || !active || !wc) {
      return { ok: false, reason: "no_active_tab" };
    }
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
      annotateMode: active ? Boolean(active.annotateMode) : false,
      annotationCount: active ? active.annotations.length : 0,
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
      if (tab.attached && tab.view && !this.hostWindow.isDestroyed()) {
        this.hostWindow.contentView.removeChildView(tab.view);
      }
      const wc = this._tabWebContents(tab);
      if (wc) {
        wc.close();
      }
    }
    this.surfaces.delete(String(surfaceId));
    this._syncHibernateTimer();
  }

  destroyAll() {
    if (this._hibernateTimer) {
      clearInterval(this._hibernateTimer);
      this._hibernateTimer = null;
    }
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
