/**
 * Native multi-tab Chromium in-app browser driven by Dodaios's thin Electron
 * desktop shell (`BaseWindow` + `WebContentsView`).
 *
 * Renders live web content directly through Electron's compositor at native
 * monitor DPI and refresh rate — real mouse-drag text selection, native
 * spellcheck/context menu, OAuth popups, Find-in-Page, Zoom, DevTools, and
 * full multi-tab navigation.
 *
 * Host overlays (modals, command palettes, Radix popovers) stay cleanly on top
 * via `useBrowserOcclusion`: right before hiding the native view, a PNG
 * snapshot is captured and shown in place with zero white flash.
 */
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Code2,
  ExternalLink,
  Globe,
  Loader2,
  Lock,
  MessageSquarePlus,
  Plus,
  RotateCw,
  Search,
  X,
} from "lucide-react";
import { useT } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useNavSidebarStore } from "@/store/navSidebar";
import { useTilingStore } from "@/store/tiling";
import {
  getElectronBrowserBridge,
  useBrowserOcclusion,
  type BrowserAnnotation,
  type BrowserAnnotationDraft,
  type ElectronBrowserState,
  type ElectronBrowserTab,
} from "@/lib/electronBrowser";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import { browserShortcuts, readBrowserInput, wordFromBrokenAddress } from "./browserAddress";
import {
  burnAnnotationsOntoImageDataUrl,
  resolveActiveComposerTarget,
  useBrowserAnnotationsStore,
} from "./browserAnnotations";
import { BrowserAnnotationComposer } from "./BrowserAnnotationComposer";
import { BrowserAnnotationsBar } from "./BrowserAnnotationsBar";
import { FallbackAnnotationOverlay } from "./FallbackAnnotationOverlay";
import { useOnScreen } from "./browserViewport";
import { useIdeBrowserLinkStore } from "./ideBrowserLinks";
import { useNativeBrowserArea } from "./nativeBrowserArea";

const URL_KEY = "jarvis.agenticIde.browserUrl.v1";
const SURFACE_ID = "ide-browser";
const iconBtn =
  "shrink-0 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-40";

function restoredAddress(): string {
  try {
    const value = localStorage.getItem(URL_KEY) || "";
    return /^https?:\/\//i.test(value) ? value : "";
  } catch {
    return "";
  }
}

function remember(url: string): void {
  if (!/^https?:\/\//i.test(url)) return;
  try {
    localStorage.setItem(URL_KEY, url);
  } catch {
    // Browsing still works when storage is unavailable.
  }
}

function tabLabel(tab: ElectronBrowserTab, fallback: string): string {
  if (tab.title && tab.title.trim()) return tab.title.trim();
  if (tab.url && tab.url !== "about:blank") {
    try {
      return new URL(tab.url).host.replace(/^www\./, "") || tab.url;
    } catch {
      return tab.url;
    }
  }
  return fallback;
}

export function NativeElectronBrowser() {
  const t = useT();
  const bridge = getElectronBrowserBridge();
  const active = useContext(SidePanelOnScreen);
  const stageRef = useRef<HTMLDivElement>(null);
  const addressRef = useRef<HTMLInputElement>(null);
  const findInputRef = useRef<HTMLInputElement>(null);
  const visible = useOnScreen(stageRef);

  const [initialUrl] = useState(() => {
    const stored = restoredAddress();
    return wordFromBrokenAddress(stored) ? "" : stored;
  });
  const [surface, setSurface] = useState<ElectronBrowserState | null>(null);
  const [address, setAddress] = useState(() => {
    const stored = restoredAddress();
    return wordFromBrokenAddress(stored) || stored;
  });
  const [findOpen, setFindOpen] = useState(false);
  const [findQuery, setFindQuery] = useState("");
  const [annotateMode, setAnnotateMode] = useState(false);
  const [snapshotAnnotateMode, setSnapshotAnnotateMode] = useState(false);
  const [annotations, setAnnotations] = useState<BrowserAnnotation[]>([]);
  const [activeDraft, setActiveDraft] = useState<BrowserAnnotationDraft | null>(null);
  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  const [attachingAnnotations, setAttachingAnnotations] = useState(false);
  const [snapshotUrl, setSnapshotUrl] = useState("");
  const prevOccludedRef = useRef(false);
  const annotateModeRef = useRef(false);
  annotateModeRef.current = annotateMode;
  const attachRef = useRef<() => void>(() => {});
  const toggleAnnotateRef = useRef<() => void>(() => {});
  const sentNonce = useBrowserAnnotationsStore((state) => state.sentNonce);
  const lastSentNonceRef = useRef(sentNonce);
  const liveBundleId = `live:${SURFACE_ID}:${surface?.activeTabId ?? "default"}`;

  const pending = useIdeBrowserLinkStore((store) => store.pending);
  const sidePanelLayout = useIdeSidePanelStore((store) => store.layout);
  const sidePanelMaximized = useIdeSidePanelStore((store) => store.maximized);
  const tilingTree = useTilingStore((store) => store.tree);
  const tilingMaximizedId = useTilingStore((store) => store.maximizedId);
  const navCollapsed = useNavSidebarStore((store) => store.collapsed);

  const currentUrl = surface?.url && surface.url !== "about:blank" ? surface.url : "";
  const showStartPage = !currentUrl;
  const showingNative = Boolean(bridge && active && visible && !showStartPage);
  const domOccluded = useBrowserOcclusion(stageRef, showingNative);
  const occluded = domOccluded || snapshotAnnotateMode || Boolean(activeDraft);

  // Initialize surface and subscribe to native browser state + keyboard shortcuts.
  useEffect(() => {
    if (!bridge) return undefined;
    let mounted = true;
    const hideOnUnload = () => {
      void bridge.setVisible(SURFACE_ID, false);
    };
    window.addEventListener("pagehide", hideOnUnload);
    window.addEventListener("beforeunload", hideOnUnload);

    const unsubState = bridge.onState((next) => {
      if (!mounted || next.surfaceId !== SURFACE_ID) return;
      setSurface(next);
      if (next.url && next.url !== "about:blank") {
        remember(next.url);
        if (document.activeElement !== addressRef.current) {
          setAddress(next.url);
        }
      } else if (document.activeElement !== addressRef.current) {
        setAddress("");
      }
    });

    const unsubShortcut = bridge.onShortcut((payload) => {
      if (!mounted || payload.surfaceId !== SURFACE_ID) return;
      if (payload.action === "focus-address") {
        addressRef.current?.focus();
        addressRef.current?.select();
      } else if (payload.action === "find") {
        setFindOpen(true);
        window.requestAnimationFrame(() => {
          findInputRef.current?.focus();
          findInputRef.current?.select();
        });
      } else if (payload.action === "toggle-annotate") {
        toggleAnnotateRef.current();
      } else if (payload.action === "attach-annotations") {
        attachRef.current();
      }
    });

    const unsubAnnotations = bridge.onAnnotations
      ? bridge.onAnnotations((payload) => {
          if (!mounted || payload.surfaceId !== SURFACE_ID) return;
          setAnnotateMode(Boolean(payload.annotateMode));
          setAnnotations(Array.isArray(payload.annotations) ? payload.annotations : []);
          if (payload.draft !== undefined) {
            setActiveDraft(payload.draft);
          }
        })
      : () => {};

    void bridge
      .ensureSurface(SURFACE_ID, { url: initialUrl || undefined })
      .then((snap) => {
        if (!mounted || !snap) return;
        setSurface(snap);
        if (typeof snap.annotateMode === "boolean") {
          setAnnotateMode(snap.annotateMode);
        }
        if (snap.url && snap.url !== "about:blank" && document.activeElement !== addressRef.current) {
          setAddress(snap.url);
        }
      });

    return () => {
      mounted = false;
      window.removeEventListener("pagehide", hideOnUnload);
      window.removeEventListener("beforeunload", hideOnUnload);
      unsubState();
      unsubShortcut();
      unsubAnnotations();
      void bridge.setVisible(SURFACE_ID, false);
      useNativeBrowserArea.getState().setArea(SURFACE_ID, null);
    };
  }, [bridge, initialUrl]);

  // When the user sends their prompt in ThreadComposer, clear the sent pins on the browser tab.
  useEffect(() => {
    if (sentNonce === lastSentNonceRef.current) return;
    lastSentNonceRef.current = sentNonce;
    setAnnotations([]);
    setActiveDraft(null);
    setAnnotateMode(false);
    setSnapshotAnnotateMode(false);
    if (bridge?.syncAnnotations) {
      void bridge.syncAnnotations(SURFACE_ID, []).catch(() => {});
    }
    if (bridge?.setAnnotateMode) {
      void bridge.setAnnotateMode(SURFACE_ID, false).catch(() => {});
    }
  }, [sentNonce, bridge]);

  // Open links queued from the IDE or chat directly in the native Chromium surface.
  useEffect(() => {
    if (!pending || !bridge) return;
    useIdeBrowserLinkStore.getState().take(pending.id);
    remember(pending.url);
    setAddress(pending.url);
    const activeUrl = surface?.url || "";
    if (!activeUrl || activeUrl === "about:blank") {
      void bridge.navigate(SURFACE_ID, pending.url);
    } else {
      void bridge.newTab(SURFACE_ID, pending.url);
    }
  }, [pending, bridge, surface?.url]);

  // Capture a crisp PNG snapshot when occluded by a modal/popover so there is no white flash.
  // Visibility/occlusion itself is applied immediately by `syncBounds` so dialogs
  // are never covered while a snapshot is in flight.
  useEffect(() => {
    if (!bridge) return undefined;
    const wasOccluded = prevOccludedRef.current;
    prevOccludedRef.current = occluded;
    let cancelled = false;
    if (occluded && !wasOccluded && showingNative) {
      void bridge.captureSnapshot(SURFACE_ID).then((res) => {
        if (cancelled) return;
        if (res.ok && res.dataUrl) setSnapshotUrl(res.dataUrl);
      });
    } else if (!occluded) {
      setSnapshotUrl("");
    }
    return () => {
      cancelled = true;
    };
  }, [bridge, occluded, showingNative]);

  // Sync stage DOM bounds continuously to the Electron WebContentsView + ToastLayer avoidance.
  const syncBounds = useCallback(() => {
    if (!bridge) return;
    const el = stageRef.current;
    if (!el || !showingNative) {
      void bridge.setVisible(SURFACE_ID, false);
      useNativeBrowserArea.getState().setArea(SURFACE_ID, null);
      return;
    }
    const rect = el.getBoundingClientRect();
    const offViewport =
      rect.right <= 0 ||
      rect.bottom <= 0 ||
      rect.left >= window.innerWidth ||
      rect.top >= window.innerHeight;
    if (rect.width < 2 || rect.height < 2 || offViewport) {
      void bridge.setVisible(SURFACE_ID, false);
      useNativeBrowserArea.getState().setArea(SURFACE_ID, null);
      return;
    }
    void bridge.setBounds(
      SURFACE_ID,
      { x: rect.left, y: rect.top, width: rect.width, height: rect.height },
      { visible: true, occluded },
    );
    useNativeBrowserArea.getState().setArea(
      SURFACE_ID,
      occluded
        ? null
        : { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom },
    );
  }, [bridge, showingNative, occluded]);

  useEffect(() => {
    syncBounds();
    const rafId = window.requestAnimationFrame(syncBounds);
    const el = stageRef.current;
    if (!el) {
      return () => {
        window.cancelAnimationFrame(rafId);
      };
    }
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(syncBounds) : null;
    ro?.observe(el);
    window.addEventListener("resize", syncBounds);
    window.addEventListener("scroll", syncBounds, true);
    window.addEventListener("transitionend", syncBounds, true);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", syncBounds);
      window.removeEventListener("scroll", syncBounds, true);
      window.removeEventListener("transitionend", syncBounds, true);
    };
  }, [
    syncBounds,
    findOpen,
    annotateMode,
    annotations.length,
    Boolean(activeDraft),
    surface?.tabs.length,
    surface?.errorText,
    sidePanelLayout,
    sidePanelMaximized,
    tilingTree,
    tilingMaximizedId,
    navCollapsed,
  ]);

  const openUrl = useCallback(
    (nextUrl: string) => {
      if (!bridge) return;
      remember(nextUrl);
      setAddress(nextUrl);
      void bridge.navigate(SURFACE_ID, nextUrl);
    },
    [bridge],
  );

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const parsed = readBrowserInput(address);
    if (!parsed) return;
    addressRef.current?.blur();
    openUrl(parsed.url);
  };

  const handleFindChange = (value: string) => {
    setFindQuery(value);
    if (!bridge) return;
    if (!value) {
      void bridge.action(SURFACE_ID, "stop-find");
    } else {
      void bridge.action(SURFACE_ID, "find", { text: value, forward: true, findNext: false });
    }
  };

  const stepFind = (forward: boolean) => {
    if (!bridge || !findQuery) return;
    void bridge.action(SURFACE_ID, "find", { text: findQuery, forward, findNext: true });
  };

  const closeFind = () => {
    setFindOpen(false);
    setFindQuery("");
    if (bridge) void bridge.action(SURFACE_ID, "stop-find");
  };

  const toggleAnnotate = useCallback(() => {
    if (!bridge || showStartPage) return;
    const next = !annotateMode;
    if (!next) {
      setAnnotateMode(false);
      setSnapshotAnnotateMode(false);
      setActiveDraft(null);
      if (bridge.setAnnotateMode) {
        void bridge.setAnnotateMode(SURFACE_ID, false).catch(() => {});
      }
      return;
    }

    const enterSnapshotFallback = () => {
      setSnapshotAnnotateMode(true);
      setAnnotateMode(true);
    };

    if (!bridge.setAnnotateMode) {
      enterSnapshotFallback();
      return;
    }

    setAnnotateMode(true);
    void bridge
      .setAnnotateMode(SURFACE_ID, true, {
        placeholder: t("ide_side_panel.browser.annotate_placeholder"),
        save: t("ide_side_panel.browser.annotate_save"),
        cancel: t("ide_side_panel.browser.annotate_cancel"),
        delete: t("ide_side_panel.browser.annotate_delete"),
        regionLabel: t("ide_side_panel.browser.annotate_region"),
        hint: t("ide_side_panel.browser.annotate_hint"),
      })
      .then((res) => {
        if (!res || !res.ok) {
          enterSnapshotFallback();
        } else {
          setSnapshotAnnotateMode(false);
        }
      })
      .catch(() => {
        // Older Electron main process without the new IPC handler: fall back
        // seamlessly to annotating over a captured snapshot right away.
        enterSnapshotFallback();
      });
  }, [bridge, annotateMode, showStartPage, t]);
  toggleAnnotateRef.current = toggleAnnotate;

  /**
   * Automatically attach & keep the current browser comments synced live in the
   * active Dodaios prompt composer (including an up-to-date annotated PNG).
   */
  const syncLiveToComposer = useCallback(
    async (nextList: BrowserAnnotation[], { closeAfter = false } = {}) => {
      const target = resolveActiveComposerTarget();
      if (!target) return;
      if (nextList.length === 0) {
        useBrowserAnnotationsStore.getState().removeBundle(target, liveBundleId);
        return;
      }
      // Immediately reflect text/comments in the composer with zero lag.
      useBrowserAnnotationsStore.getState().upsertLiveBundle(target, {
        id: liveBundleId,
        url: currentUrl,
        pageTitle: surface?.title || "",
        annotations: nextList,
      });
      if (!bridge) return;
      setAttachingAnnotations(true);
      try {
        let screenshotDataUrl = "";
        let capturedUrl = currentUrl;
        let capturedTitle = surface?.title || "";
        if (snapshotAnnotateMode) {
          const stageRect = stageRef.current?.getBoundingClientRect();
          screenshotDataUrl = await burnAnnotationsOntoImageDataUrl(
            snapshotUrl,
            nextList,
            stageRect?.width ?? 0,
            stageRect?.height ?? 0,
          );
        } else if (bridge.captureAnnotatedSnapshot) {
          try {
            const res = await bridge.captureAnnotatedSnapshot(SURFACE_ID);
            if (res.ok) {
              screenshotDataUrl = res.dataUrl || "";
              if (res.url) capturedUrl = res.url;
              if (res.title) capturedTitle = res.title;
            }
          } catch {
            const fallbackSnap = await bridge.captureSnapshot(SURFACE_ID).catch(() => ({ ok: false, dataUrl: "" }));
            if (fallbackSnap.ok && fallbackSnap.dataUrl) {
              const stageRect = stageRef.current?.getBoundingClientRect();
              screenshotDataUrl = await burnAnnotationsOntoImageDataUrl(
                fallbackSnap.dataUrl,
                nextList,
                stageRect?.width ?? 0,
                stageRect?.height ?? 0,
              );
            }
          }
        }
        useBrowserAnnotationsStore.getState().upsertLiveBundle(target, {
          id: liveBundleId,
          url: capturedUrl,
          pageTitle: capturedTitle,
          annotations: nextList,
          screenshotDataUrl: screenshotDataUrl || undefined,
        });
        if (closeAfter) {
          setAnnotateMode(false);
          setSnapshotAnnotateMode(false);
          if (!snapshotAnnotateMode && bridge.setAnnotateMode) {
            void bridge.setAnnotateMode(SURFACE_ID, false).catch(() => {});
          }
        }
      } finally {
        setAttachingAnnotations(false);
      }
    },
    [bridge, currentUrl, liveBundleId, snapshotAnnotateMode, snapshotUrl, surface?.title],
  );

  const saveDraftComment = useCallback(
    (comment: string) => {
      if (!activeDraft) return;
      let next: BrowserAnnotation[];
      if (activeDraft.mode === "edit" && activeDraft.annotationId) {
        next = annotations.map((a) =>
          a.id === activeDraft.annotationId ? { ...a, comment } : a,
        );
      } else {
        const id = `ann_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
        const item: BrowserAnnotation = {
          id,
          number: annotations.length + 1,
          kind: activeDraft.kind,
          url: activeDraft.url || currentUrl,
          pageTitle: activeDraft.pageTitle || surface?.title || "",
          comment,
          rect: activeDraft.rect,
          pageRect: activeDraft.pageRect,
          viewport: activeDraft.viewport,
          ...(activeDraft.element ? { element: activeDraft.element } : {}),
          ...(activeDraft.regionElements?.length
            ? { regionElements: activeDraft.regionElements }
            : {}),
          createdAt: Date.now(),
        };
        next = [...annotations, item];
      }
      setAnnotations(next);
      setActiveDraft(null);
      if (!snapshotAnnotateMode && bridge?.syncAnnotations) {
        void bridge
          .syncAnnotations(SURFACE_ID, next)
          .catch(() => {})
          .finally(() => {
            void syncLiveToComposer(next);
          });
      } else {
        void syncLiveToComposer(next);
      }
    },
    [activeDraft, annotations, bridge, currentUrl, snapshotAnnotateMode, surface?.title, syncLiveToComposer],
  );

  const cancelDraftComment = useCallback(() => {
    setActiveDraft(null);
    if (!snapshotAnnotateMode && bridge?.syncAnnotations) {
      void bridge.syncAnnotations(SURFACE_ID, annotations).catch(() => {});
    }
  }, [annotations, bridge, snapshotAnnotateMode]);

  const removeAnnotation = useCallback(
    (id: string) => {
      const next = annotations
        .filter((a) => a.id !== id)
        .map((a, idx) => ({ ...a, number: idx + 1 }));
      setAnnotations(next);
      if (activeDraft?.annotationId === id) setActiveDraft(null);
      if (!snapshotAnnotateMode && bridge?.syncAnnotations) {
        void bridge
          .syncAnnotations(SURFACE_ID, next)
          .catch(() => {})
          .finally(() => {
            void syncLiveToComposer(next);
          });
      } else {
        void syncLiveToComposer(next);
      }
    },
    [annotations, activeDraft?.annotationId, bridge, snapshotAnnotateMode, syncLiveToComposer],
  );

  const clearAnnotations = useCallback(() => {
    setAnnotations([]);
    setActiveDraft(null);
    if (!snapshotAnnotateMode && bridge?.syncAnnotations) {
      void bridge.syncAnnotations(SURFACE_ID, []).catch(() => {});
    }
    void syncLiveToComposer([]);
  }, [bridge, snapshotAnnotateMode, syncLiveToComposer]);

  const focusAnnotation = useCallback(
    (id: string) => {
      if (snapshotAnnotateMode) {
        setHighlightedId(id);
        window.setTimeout(() => setHighlightedId(null), 900);
        return;
      }
      if (bridge?.focusAnnotation) {
        void bridge.focusAnnotation(SURFACE_ID, id).catch(() => {});
      }
    },
    [bridge, snapshotAnnotateMode],
  );

  const attachAnnotationsToPrompt = useCallback(async () => {
    if (annotations.length === 0 || attachingAnnotations) return;
    await syncLiveToComposer(annotations, { closeAfter: true });
  }, [annotations, attachingAnnotations, syncLiveToComposer]);
  attachRef.current = () => void attachAnnotationsToPrompt();

  const tabs = surface?.tabs ?? [];
  const zoomPercent = Math.round((surface?.zoomFactor ?? 1) * 100);
  const isHttps = currentUrl.startsWith("https://");
  const title = t("ide_side_panel.tabs.browser");
  const untitledTab = t("ide_side_panel.browser.untitled_tab");

  return (
    <section
      data-testid="ide-browser-tab"
      data-browser-engine="electron-webcontentsview"
      className="flex h-full min-h-0 flex-col bg-background"
    >
      {/* Multi-tab strip */}
      <div
        role="tablist"
        aria-label={title}
        className="flex h-9 shrink-0 items-center gap-1 overflow-x-auto border-b border-border/60 bg-muted/30 px-1.5"
        onDoubleClick={(e) => {
          if (e.target === e.currentTarget && bridge) {
            void bridge.newTab(SURFACE_ID, "");
          }
        }}
      >
        {tabs.map((tab) => {
          const isActive = tab.id === surface?.activeTabId;
          const label = tabLabel(tab, untitledTab);
          return (
            <div
              key={tab.id}
              role="tab"
              aria-selected={isActive}
              data-testid="electron-browser-tab"
              onClick={() => bridge && void bridge.switchTab(SURFACE_ID, tab.id)}
              onAuxClick={(e) => {
                if (e.button === 1 && bridge) {
                  e.preventDefault();
                  void bridge.closeTab(SURFACE_ID, tab.id);
                }
              }}
              className={`group flex h-7 max-w-[200px] min-w-[92px] cursor-pointer items-center gap-1.5 rounded-md px-2 text-xs transition-colors ${
                isActive
                  ? "bg-background text-foreground shadow-xs ring-1 ring-border/70"
                  : "text-muted-foreground hover:bg-secondary/70 hover:text-foreground"
              }`}
              title={tab.url || label}
            >
              {tab.isLoading ? (
                <Loader2 size={12} className="shrink-0 animate-spin text-muted-foreground" />
              ) : tab.favicon ? (
                <img
                  src={tab.favicon}
                  alt=""
                  className="h-3.5 w-3.5 shrink-0 rounded-xs object-contain"
                  referrerPolicy="no-referrer"
                />
              ) : (
                <Globe size={12} className="shrink-0 text-muted-foreground" />
              )}
              <span className="min-w-0 flex-1 truncate">{label}</span>
              <button
                type="button"
                aria-label={t("ide_side_panel.browser.close_tab")}
                onClick={(e) => {
                  e.stopPropagation();
                  if (bridge) void bridge.closeTab(SURFACE_ID, tab.id);
                }}
                className="shrink-0 rounded p-0.5 opacity-60 transition-opacity hover:bg-secondary hover:opacity-100"
              >
                <X size={11} />
              </button>
            </div>
          );
        })}
        <button
          type="button"
          data-testid="electron-browser-new-tab"
          className={iconBtn}
          aria-label={t("ide_side_panel.browser.new_tab")}
          title={t("ide_side_panel.browser.new_tab")}
          onClick={() => {
            if (!bridge) return;
            void bridge.newTab(SURFACE_ID, "");
            window.requestAnimationFrame(() => addressRef.current?.focus());
          }}
        >
          <Plus size={14} />
        </button>
      </div>

      {/* Navigation toolbar */}
      <form
        className="flex h-10 shrink-0 items-center gap-1 border-b border-border/60 px-2"
        onSubmit={handleSubmit}
      >
        <button
          type="button"
          className={iconBtn}
          aria-label={t("topbar.nav_back")}
          title={t("topbar.nav_back")}
          disabled={!surface?.canGoBack}
          onClick={() => bridge && void bridge.action(SURFACE_ID, "back")}
        >
          <ArrowLeft size={15} />
        </button>
        <button
          type="button"
          className={iconBtn}
          aria-label={t("topbar.nav_forward")}
          title={t("topbar.nav_forward")}
          disabled={!surface?.canGoForward}
          onClick={() => bridge && void bridge.action(SURFACE_ID, "forward")}
        >
          <ArrowRight size={15} />
        </button>
        <button
          type="button"
          className={iconBtn}
          aria-label={
            surface?.isLoading
              ? t("ide_side_panel.browser.stop")
              : t("ide_side_panel.browser.reload")
          }
          title={
            surface?.isLoading
              ? t("ide_side_panel.browser.stop")
              : t("ide_side_panel.browser.reload")
          }
          disabled={showStartPage}
          onClick={() =>
            bridge && void bridge.action(SURFACE_ID, surface?.isLoading ? "stop" : "reload")
          }
        >
          {surface?.isLoading ? <X size={15} /> : <RotateCw size={15} />}
        </button>

        <div className="flex h-7 min-w-0 flex-1 items-center gap-1.5 rounded-md border border-border/70 bg-background px-2 focus-within:ring-1 focus-within:ring-ring">
          {isHttps ? (
            <Lock size={12} className="shrink-0 text-emerald-500" aria-hidden />
          ) : (
            <Globe size={12} className="shrink-0 text-muted-foreground" aria-hidden />
          )}
          <input
            ref={addressRef}
            data-testid="ide-browser-address"
            className="h-full min-w-0 flex-1 bg-transparent text-sm outline-none"
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            onFocus={(event) => event.target.select()}
            aria-label={t("ide_side_panel.browser.address")}
            placeholder={t("ide_side_panel.browser.placeholder")}
            autoComplete="off"
            spellCheck={false}
          />
          {zoomPercent !== 100 && !showStartPage && (
            <button
              type="button"
              data-testid="electron-browser-zoom-reset"
              onClick={() => bridge && void bridge.action(SURFACE_ID, "zoom", { factor: 1.0 })}
              title={t("ide_side_panel.browser.zoom_reset")}
              className="shrink-0 rounded bg-secondary px-1.5 py-0.5 text-[11px] font-medium text-foreground hover:bg-secondary/80"
            >
              {zoomPercent}%
            </button>
          )}
        </div>

        <button
          type="button"
          data-testid="electron-browser-annotate-toggle"
          className={`${iconBtn} relative ${
            annotateMode || annotations.length > 0
              ? "bg-secondary text-foreground"
              : ""
          }`}
          disabled={showStartPage}
          aria-pressed={annotateMode}
          aria-label={t("ide_side_panel.browser.annotate")}
          title={t("ide_side_panel.browser.annotate_title")}
          onClick={toggleAnnotate}
        >
          <MessageSquarePlus size={14} />
          {annotations.length > 0 && (
            <span
              data-testid="electron-browser-annotate-count"
              className="absolute -right-0.5 -top-0.5 inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-foreground px-1 text-[9px] font-semibold tabular-nums text-background"
            >
              {annotations.length}
            </span>
          )}
        </button>
        <button
          type="button"
          data-testid="electron-browser-find-toggle"
          className={`${iconBtn} ${findOpen ? "bg-secondary text-foreground" : ""}`}
          disabled={showStartPage}
          aria-label={t("ide_side_panel.browser.find")}
          title={t("ide_side_panel.browser.find")}
          onClick={() => {
            if (findOpen) {
              closeFind();
            } else {
              setFindOpen(true);
              window.requestAnimationFrame(() => findInputRef.current?.focus());
            }
          }}
        >
          <Search size={14} />
        </button>
        <button
          type="button"
          data-testid="electron-browser-devtools"
          className={`${iconBtn} ${surface?.devToolsOpen ? "bg-secondary text-foreground" : ""}`}
          disabled={showStartPage}
          aria-label={t("ide_side_panel.browser.devtools")}
          title={t("ide_side_panel.browser.devtools")}
          onClick={() => bridge && void bridge.action(SURFACE_ID, "devtools")}
        >
          <Code2 size={14} />
        </button>
        <button
          type="button"
          className={iconBtn}
          disabled={!currentUrl}
          aria-label={t("ide_side_panel.browser.open_external")}
          title={t("ide_side_panel.browser.open_external")}
          onClick={() => currentUrl && void openExternalUrl(currentUrl)}
        >
          <ExternalLink size={14} />
        </button>
      </form>

      {/* Inline Visual Annotations bar */}
      {!showStartPage && (
        <BrowserAnnotationsBar
          annotateMode={annotateMode}
          annotations={annotations}
          attaching={attachingAnnotations}
          onFocus={focusAnnotation}
          onRemove={removeAnnotation}
          onClear={clearAnnotations}
          onAttach={() => void attachAnnotationsToPrompt()}
          onToggleMode={toggleAnnotate}
        />
      )}

      {/* Inline Find-in-Page bar */}
      {findOpen && !showStartPage && (
        <div
          data-testid="electron-browser-find-bar"
          className="flex h-9 shrink-0 items-center gap-1.5 border-b border-border/60 bg-muted/40 px-2.5 text-xs"
        >
          <Search size={13} className="shrink-0 text-muted-foreground" aria-hidden />
          <input
            ref={findInputRef}
            data-testid="electron-browser-find-input"
            value={findQuery}
            onChange={(e) => handleFindChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                stepFind(!e.shiftKey);
              } else if (e.key === "Escape") {
                e.preventDefault();
                closeFind();
              }
            }}
            placeholder={t("ide_side_panel.browser.find_placeholder")}
            className="h-6 min-w-0 flex-1 rounded border border-border/70 bg-background px-2 text-xs outline-none focus:ring-1 focus:ring-ring"
          />
          {findQuery && surface?.findResult && (
            <span className="shrink-0 tabular-nums text-muted-foreground">
              {surface.findResult.activeMatchOrdinal}/{surface.findResult.matches}
            </span>
          )}
          <button
            type="button"
            className={iconBtn}
            aria-label={t("ide_side_panel.browser.find_prev")}
            onClick={() => stepFind(false)}
          >
            <ChevronUp size={14} />
          </button>
          <button
            type="button"
            className={iconBtn}
            aria-label={t("ide_side_panel.browser.find_next")}
            onClick={() => stepFind(true)}
          >
            <ChevronDown size={14} />
          </button>
          <button
            type="button"
            className={iconBtn}
            aria-label={t("ide_side_panel.browser.close_tab")}
            onClick={closeFind}
          >
            <X size={13} />
          </button>
        </div>
      )}

      {surface?.errorText && (
        <p role="alert" className="border-b border-destructive/30 bg-destructive/10 px-3 py-1.5 text-xs text-destructive">
          {surface.errorText}
        </p>
      )}

      {/* Stage area: native Chromium WebContentsView overlays this rect directly */}
      <div
        ref={stageRef}
        data-testid="electron-browser-stage"
        className="relative min-h-0 flex-1 overflow-hidden bg-background"
      >
        {showStartPage ? (
          <div className="flex h-full flex-col overflow-y-auto bg-gradient-to-b from-muted/40 to-background p-4">
            <div className="mx-auto my-auto w-full max-w-lg py-5">
              <h2 className="mb-5 flex items-center gap-3 text-2xl font-semibold tracking-tight">
                <Globe aria-hidden size={26} className="text-muted-foreground" />
                {title}
              </h2>
              <form
                onSubmit={handleSubmit}
                className="flex h-12 items-center rounded-xl border border-border bg-background px-3 shadow-sm focus-within:ring-2 focus-within:ring-ring"
              >
                <Search size={16} aria-hidden className="shrink-0 text-muted-foreground" />
                <input
                  className="h-full min-w-0 flex-1 rounded-md bg-transparent px-2 text-sm outline-none"
                  value={address}
                  onChange={(event) => setAddress(event.target.value)}
                  aria-label={t("ide_side_panel.browser.address")}
                  placeholder={t("ide_side_panel.browser.placeholder")}
                  autoComplete="off"
                  spellCheck={false}
                />
                <button
                  type="submit"
                  className={iconBtn}
                  disabled={!address.trim()}
                  aria-label={t("ide_side_panel.browser.address")}
                >
                  <ArrowRight size={16} />
                </button>
              </form>
              <div className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-2">
                {browserShortcuts.map((site) => (
                  <button
                    key={site.name}
                    type="button"
                    onClick={() => openUrl(site.url)}
                    title={site.url}
                    className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-3 py-2 text-sm hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {site.name}
                    <ArrowUpRight size={14} aria-hidden className="text-muted-foreground" />
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <>
            {occluded && snapshotUrl && (
              <img
                src={snapshotUrl}
                alt=""
                data-testid="electron-browser-occlusion-snapshot"
                className="pointer-events-none h-full w-full object-cover"
              />
            )}
            {snapshotAnnotateMode && (
              <FallbackAnnotationOverlay
                active={annotateMode}
                url={currentUrl}
                annotations={annotations}
                activeDraft={activeDraft}
                highlightedId={highlightedId}
                onSelectDraft={setActiveDraft}
                onAttach={() => void attachAnnotationsToPrompt()}
                onClear={clearAnnotations}
                onExit={toggleAnnotate}
              />
            )}
            {activeDraft && (
              <div
                className="pointer-events-auto absolute inset-0 z-25"
                onPointerDown={() => cancelDraftComment()}
              >
                {!snapshotAnnotateMode && (
                  <div
                    className="pointer-events-none absolute rounded border-2 border-dashed border-foreground/70 bg-foreground/[0.06]"
                    style={{
                      left: activeDraft.rect.x,
                      top: activeDraft.rect.y,
                      width: Math.max(12, activeDraft.rect.width),
                      height: Math.max(12, activeDraft.rect.height),
                    }}
                  />
                )}
                <BrowserAnnotationComposer
                  draft={activeDraft}
                  nextNumber={annotations.length + 1}
                  containerWidth={stageRef.current?.clientWidth ?? 0}
                  containerHeight={stageRef.current?.clientHeight ?? 0}
                  onSave={saveDraftComment}
                  onDelete={
                    activeDraft.mode === "edit" && activeDraft.annotationId
                      ? () => removeAnnotation(activeDraft.annotationId!)
                      : undefined
                  }
                  onCancel={cancelDraftComment}
                />
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
