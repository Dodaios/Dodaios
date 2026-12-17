import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { ThemeProvider } from "./hooks/useTheme";
import { ViewErrorBoundary } from "./components/ViewErrorBoundary";
import { AuthGate } from "./components/AuthGate";
import { loadThreadTree } from "./components/agentic/LazyIdeProjectTree";
import { sectionPrefetch } from "./lib/sectionPrefetch";
import { useNavSidebarStore } from "./store/navSidebar";
import { installPreloadRecovery } from "./lib/preloadRecovery";
import {
  BUNDLE_CHANGED_EVENT,
  POLL_MS,
  bundleFingerprint,
  installBundleWatch,
} from "./lib/bundleWatch";
import { reloadHeld, setReloadHold } from "./lib/reloadHold";
import { useEventStore } from "./store/events";
import { AGENT_PROVIDER_PREFS_KEY, SUBSCRIPTION_CHANGED } from "./lib/subscriptionEvents";
import { browserSafeReloadDeps, reloadWhenServable } from "./lib/safeReload";
import { loadUiLocale, useI18nStore } from "./i18n";
import { installDomMutationGuard } from "./lib/domMutationGuard";
import { installSelectAllScope } from "./lib/selectAllScope";
import { installExternalLinkGuard } from "./lib/externalLinkGuard";
import { hideAllNativeBrowserSurfaces } from "./lib/electronBrowser";
import { isWindowPaused } from "./lib/windowActivity";
import { installBootRequestGate } from "./lib/bootRequestGate";
import "./index.css";

// Before anything asks: first-screen reads go first, repeats are sent once.
installBootRequestGate();

// Eagerly attach unified window-activity listeners so `html[data-window-paused="true"]`
// pauses CSS animations in every window (including solo and fullscreen views).
void isWindowPaused();

// Lazy-loaded so `DesignBackdrop` and `designBackdrop.css` never bloat the
// startup entry JS or CSS when the user runs the default theme.
const DesignLayer = React.lazy(() =>
  import("./components/designs/DesignLayer").then((m) => ({ default: m.DesignLayer })),
);

// Immediately hide any native Electron WebContentsView left visible by a
// previous document before a reload or crash. Because Electron IPC is FIFO,
// this clears stale views before React mounts loading screens (such as
// "Loading projects..."), and a mounted browser stage re-shows itself once its
// DOM box is actually on screen.
void hideAllNativeBrowserSurfaces();

// Before React touches the page: a translator or extension that rewrites
// nodes under the app must cost one stale label, not the whole view.
installDomMutationGuard();

// A link in text written elsewhere (a model's reasoning, a README) opens in
// the person's browser instead of replacing this window with another site.
installExternalLinkGuard();

// Reload once when a lazy chunk 404s after a live frontend rebuild.
installPreloadRecovery({
  storage: sessionStorage,
  reload: () => reloadWhenServable(browserSafeReloadDeps({ held: reloadHeld })),
  defer: (fn, ms) => {
    window.setTimeout(fn, ms);
  },
});

// A typed reply streams into this document the way a call does, so it holds
// reloads too. `chatThinking` always ends: the reply, an error, or the turn's
// timeout clears it (lib/chat).
useEventStore.subscribe((state, previous) => {
  if (state.chatThinking !== previous.chatThinking) {
    setReloadHold("typed-chat-reply", state.chatThinking);
  }
});
{
  let lastInput: number | null = null;
  const noteInput = () => {
    lastInput = Date.now();
  };
  for (const kind of ["keydown", "pointerdown"] as const) {
    window.addEventListener(kind, noteInput, { capture: true, passive: true });
  }
  const fetchTimeoutMs = Math.min(POLL_MS - 500, 10_000);
  installBundleWatch({
    // The loaded document's own fingerprint — skips a redundant boot-time GET /.
    baseline: bundleFingerprint(document.head.innerHTML),
    fetchIndex: () =>
      fetch("/", {
        cache: "no-store",
        headers: { Accept: "text/html" },
        signal:
          typeof AbortSignal.timeout === "function"
            ? AbortSignal.timeout(fetchTimeoutMs)
            : undefined,
      }).then((response) => (response.ok ? response.text() : "")),
    reload: () => reloadWhenServable(browserSafeReloadDeps({ held: reloadHeld })),
    idleFor: () => (lastInput === null ? null : Date.now() - lastInput),
    held: reloadHeld,
    visible: () => document.visibilityState !== "hidden",
    every: (fn, ms) => window.setInterval(fn, ms),
    stop: (handle) => window.clearInterval(handle),
    subscribeSignal: (trigger) => {
      let lastWakeCheck = Date.now();
      const onBundleEvent = () => trigger();
      const onVisibility = () => {
        if (document.visibilityState === "hidden") return;
        const now = Date.now();
        if (now - lastWakeCheck < 30_000) return;
        lastWakeCheck = now;
        trigger();
      };
      window.addEventListener(BUNDLE_CHANGED_EVENT, onBundleEvent);
      document.addEventListener("visibilitychange", onVisibility);
      return () => {
        window.removeEventListener(BUNDLE_CHANGED_EVENT, onBundleEvent);
        document.removeEventListener("visibilitychange", onVisibility);
      };
    },
  });
}

// Defer non-critical background diagnostics & timezone sync past the initial
// paint + auth/bootstrap burst so they never contend for HTTP/1.1 sockets.
window.setTimeout(() => {
  void import("./lib/uiStallWatch").then(({ watchUiStalls }) => {
    watchUiStalls((payload) => {
      void fetch("/api/diagnostics/ui-stall", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: true,
      }).catch(() => undefined);
    }, () => useEventStore.getState().activeSection);
  });

  try {
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (timezone) {
      void fetch("/api/tasks/client-timezone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ timezone }),
      }).catch(() => undefined);
    }
  } catch {
    // A runtime without Intl zone data simply leaves voice routines to ask.
  }
}, 1500);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      // Sections are unmounted on every switch, so their queries go inactive
      // the moment you leave one. Half an hour keeps the last answer on screen
      // while any refetch runs behind it.
      gcTime: 30 * 60_000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

// A subscription signed in or out changes which models every picker offers.
window.addEventListener(SUBSCRIPTION_CHANGED, () => {
  for (const queryKey of [
    AGENT_PROVIDER_PREFS_KEY,
    ["agent-chat"],
    ["society", "providers"],
    ["society", "model-menu"],
    ["live-profile"],
    ["live-subscription-accounts"],
    ["live-options"],
    ["gemini-live-access"],
  ]) {
    void queryClient.invalidateQueries({ queryKey });
  }
});

// The appshot editor's own desktop window (a click on the corner card) loads
// just the editor, not the app around it. Lazy, so the app never carries it.
const AppshotEditorWindow = React.lazy(() =>
  import("./views/AppshotEditorWindow").then((m) => ({ default: m.AppshotEditorWindow })),
);
// "Select all" outside a text field selects the conversation, not the window.
installSelectAllScope();

const toolView = new URLSearchParams(window.location.search).get("view");
const isQuickChat = toolView === "quick-chat" && useEventStore.getState().solo;
const QuickChatWindow = React.lazy(() => import("./views/QuickChatWindow"));
const isEditorWindow = toolView === "appshot-editor";
const isCampusWindow = toolView === "canopy" && useEventStore.getState().solo;
const CanopyWindow = React.lazy(() => import("./views/CanopyWindow"));
const CallTranscriptWindow = React.lazy(() => import("./views/CallTranscriptWindow"));

// Overlap slow server startup with the visible window's static chunks.
// Only mounted views behind AuthGate may start reading chat or project data.
function warmChatAssets(): void {
  if (isCampusWindow) return;
  const { solo, activeSection } = useEventStore.getState();
  if (!solo && !useNavSidebarStore.getState().collapsed && !isEditorWindow && toolView !== "call-transcript") {
    void loadThreadTree().catch(() => { /* React.lazy retries when the sidebar mounts. */ });
  }
  if (activeSection === "agentic-ide" || activeSection === "agentic-ide-classic" || activeSection === "chat-workspace") {
    void sectionPrefetch.prefetchChunkOnly(activeSection);
  }
}

function renderApp(): void {
  ReactDOM.createRoot(document.getElementById("root")!).render(
    <React.StrictMode>
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ViewErrorBoundary
            viewName="App"
            resetKey="root"
            onRecover={() => window.location.reload()}
          >
            <AuthGate onSlowCheck={warmChatAssets} quiet={isQuickChat || isEditorWindow || isCampusWindow || toolView === "call-transcript"}>
              {isCampusWindow ? (
                <React.Suspense fallback={<div className="fixed inset-0 bg-background" />}>
                  <CanopyWindow />
                </React.Suspense>
              ) : isEditorWindow ? (
                <React.Suspense
                  fallback={
                    <div className="fixed inset-0 bg-popover" data-testid="appshot-editor-window" />
                  }
                >
                  <AppshotEditorWindow />
                </React.Suspense>
              ) : isQuickChat ? (
                <React.Suspense fallback={null}><QuickChatWindow /></React.Suspense>
              ) : toolView === "call-transcript" ? (
                <React.Suspense fallback={null}><CallTranscriptWindow /></React.Suspense>
              ) : (
                <>
                  <App />
                  <React.Suspense fallback={null}>
                    <DesignLayer />
                  </React.Suspense>
                </>
              )}
            </AuthGate>
          </ViewErrorBoundary>
        </ThemeProvider>
      </QueryClientProvider>
    </React.StrictMode>,
  );
}

void loadUiLocale(useI18nStore.getState().ui)
  .catch((error: unknown) => console.warn("Stored interface language could not be loaded", error))
  .finally(renderApp);
