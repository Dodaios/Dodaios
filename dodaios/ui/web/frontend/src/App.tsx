import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";

import { useEventStore } from "@/store/events";
import { listenForQuickChat } from "@/lib/quickChat";
import { useWebSocket } from "@/hooks/useWebSocket";
import { usePresenceDriver } from "@/components/presence/usePresenceDriver";
import { useBrainStatus } from "@/hooks/useBrainStatus";
import { useVoiceStatus } from "@/hooks/useVoiceStatus";
import { useVoiceStateResync } from "@/hooks/useVoiceStateResync";
import { useAssistantNameSeed } from "@/hooks/useAssistantNameSeed";
import { useCodingMode } from "@/hooks/useCodingMode";
import { useFileDropGuard } from "@/hooks/useFileDropGuard";
import { useSectionUrlMemory } from "@/hooks/useSectionUrlMemory";
import { useGridSectionLayout } from "@/components/agentic/threads/openCodingThread";
import { useSocietyWarmup } from "@/hooks/useSocietyWarmup";
import {
  Sidebar,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_RAIL_AT_WIDTH,
  SIDEBAR_RAIL_WIDTH,
  SIDEBAR_WIDTH_STORAGE_KEY,
} from "@/components/layout/Sidebar";
import { PaneResizer } from "@/components/layout/PaneResizer";
import { useResizablePane } from "@/hooks/useResizablePane";
import { TopBar } from "@/components/layout/TopBar";
import { MobileNavDrawer, useMobileViewport } from "@/components/layout/MobileNavDrawer";
import { InputIsolationBanner } from "@/components/layout/InputIsolationBanner";
import { VoiceWarmingBanner } from "@/components/layout/VoiceWarmingBanner";
import { MainView } from "@/components/layout/MainView";
import { ToastLayer } from "@/components/ToastLayer";
import { HtmlOpenDialog } from "@/components/agentic/threads/HtmlOpenDialog";
import { DevinGateHost } from "@/components/agentic/threads/devin/DevinGateHost";
import { AppshotEditorHost } from "@/components/appshot/AppshotEditorHost";
import { useCommandPaletteStore } from "@/components/command/commandPaletteStore";
import { useCommandPaletteHotkey } from "@/components/command/useCommandPaletteHotkey";
import { useMacWindowCloseFallback } from "@/lib/macWindowClose";
import {
  hydrateReplyLanguage,
  hydrateSubtitleLanguage,
  hydrateUiLanguage,
  normalizeSubtitleLanguage,
  normalizeUiLanguage,
  useI18nStore,
  useT,
} from "@/i18n";
import { shouldOpenShortcutOverlay } from "@/lib/shortcutOverlayTrigger";
import { appChord } from "@/store/appChordSettings";
import { eventMatchesChord } from "@/lib/quickSwitchChord";
import { useQuickSwitchSettings } from "@/store/quickSwitchSettings";
import { useAppZoom } from "@/hooks/useAppZoom";
import { useQuickSwitcher } from "@/store/quickSwitcher";
import { useCreateAgentDialog } from "@/components/society/create/createAgentStore";
import { useMissionDrag } from "@/store/missionDrag";
import { useNodePeek } from "@/store/nodePeek";
import { installDictationFocusTracker } from "@/lib/dictationTarget";
import { cn } from "@/lib/utils";
import { useSectionFullscreen } from "@/lib/fullscreenSections";
import { useNavSidebarStore } from "@/store/navSidebar";
import { resumeOpeningChats } from "@/store/agentChatPeers";
import { takeBootstrap } from "@/lib/bootSnapshot";
import { useLinkChoiceStore } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";

/*
 * Lazy shell chrome & overlays — kept out of the startup entry chunk so
 * WebRTC/AudioWorklet (`realtimeAudio.ts`), clipboard/context-menu machinery,
 * drag-drop presence dock, node peek frame, and dialogs are never parsed before
 * the user's first paint.
 */
const ShortcutOverlay = lazy(() =>
  import("@/components/ShortcutOverlay").then((m) => ({ default: m.ShortcutOverlay })),
);
const CreateAgentDialog = lazy(() =>
  import("@/components/society/create/CreateAgentDialog").then((m) => ({ default: m.CreateAgentDialogHost })),
);
const QuickSwitcher = lazy(() =>
  import("@/components/QuickSwitcher").then((m) => ({ default: m.QuickSwitcher })),
);
const BrowserRealtimeControl = lazy(() =>
  import("@/components/voice/BrowserRealtimeControl").then((m) => ({ default: m.BrowserRealtimeControl })),
);
const SubscriptionRealtimeTransportBroker = lazy(() =>
  import("@/components/voice/SubscriptionRealtimeTransportBroker").then((m) => ({
    default: m.SubscriptionRealtimeTransportBroker,
  })),
);
const EditContextMenu = lazy(() =>
  import("@/components/EditContextMenu").then((m) => ({ default: m.EditContextMenu })),
);
const DodaiosDock = lazy(() =>
  import("@/components/DodaiosDock").then((m) => ({ default: m.DodaiosDock })),
);
const NodePeekHost = lazy(() =>
  import("@/components/nodes/peek/NodePeekHost").then((m) => ({ default: m.NodePeekHost })),
);
const OnboardingGate = lazy(() =>
  import("@/components/onboarding/OnboardingGate").then((m) => ({ default: m.OnboardingGate })),
);
const PluginReconnectHost = lazy(() =>
  import("@/components/PluginReconnectHost").then((m) => ({ default: m.PluginReconnectHost })),
);
const CliConnectPoller = lazy(() =>
  import("@/components/CliConnectPoller").then((m) => ({ default: m.CliConnectPoller })),
);
const ZoomIndicator = lazy(() =>
  import("@/components/ZoomIndicator").then((m) => ({ default: m.ZoomIndicator })),
);
const LinkOpenDialog = lazy(() =>
  import("@/components/LinkOpenDialog").then((m) => ({ default: m.LinkOpenDialog })),
);
const GlobalCommandPalette = lazy(() =>
  import("@/components/command/GlobalCommandPalette").then((m) => ({ default: m.GlobalCommandPalette })),
);

/** Asks where a clicked link opens; the dialog loads the first time a link asks. */
function LinkOpenDialogHost() {
  const asking = useLinkChoiceStore((s) => s.asking !== null);
  return asking ? <Suspense fallback={null}><LinkOpenDialog /></Suspense> : null;
}

/** Loads the palette when its always-on hotkey/store opens it. */
function CommandPaletteHost() {
  const open = useCommandPaletteStore((s) => s.open);
  const [mounted, setMounted] = useState(false);
  useEffect(() => {
    if (open) setMounted(true);
  }, [open]);
  return mounted ? <Suspense fallback={null}><GlobalCommandPalette /></Suspense> : null;
}

/** Wait until the browser has painted the shell before mounting idle background overlays. */
function useIdleShellReady(delayMs = 350): boolean {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let idleHandle: number | undefined;
    const timer = window.setTimeout(() => {
      if (typeof window.requestIdleCallback === "function") {
        idleHandle = window.requestIdleCallback(() => setReady(true), { timeout: 1200 });
      } else {
        setReady(true);
      }
    }, delayMs);
    return () => {
      window.clearTimeout(timer);
      if (idleHandle !== undefined && typeof window.cancelIdleCallback === "function") {
        window.cancelIdleCallback(idleHandle);
      }
    };
  }, [delayMs]);
  return ready;
}

/**
 * The surface the active section is drawn on.
 *
 * Exported for its own test: rendering the whole shell to assert one class
 * would drag in the WebSocket and the onboarding gate.
 */
export function SectionStage({
  visualization,
  children,
}: {
  visualization: boolean;
  children: React.ReactNode;
}) {
  return (
    <div
      className={cn(
        "min-h-0 flex-1",
        visualization ? "jarvis-visualization-stage" : "jarvis-section-stage",
      )}
      data-testid={visualization ? "jarvis-visualization-stage" : "jarvis-section-stage"}
    >
      {children}
    </div>
  );
}

export default function App() {
  const t = useT();
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const idleReady = useIdleShellReady(350);
  const [contextMenuWanted, setContextMenuWanted] = useState(false);
  const [dockWanted, setDockWanted] = useState(false);

  // Hydrate initial shell state from the consolidated `/api/ui/bootstrap`
  // endpoint when available, gracefully falling back to individual settings
  // endpoints on older backends or mocked test environments.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        // Usually already on its way since main.tsx loaded (lib/bootSnapshot.ts).
        const res = (await takeBootstrap()) ?? await fetch("/api/ui/bootstrap", {
          cache: "no-store",
          credentials: "same-origin",
        });
        if (!res.ok || cancelled) throw new Error("bootstrap unavailable");
        resumeOpeningChats();
        const data = (await res.json()) as {
          appearance?: { theme?: unknown };
          ui_language?: { language?: unknown } | string;
          reply_language?: { language?: unknown } | string;
          subtitle_language?: { language?: unknown } | string;
          voice_status?: { ready?: unknown };
        };
        if (cancelled) return;

        const uiRaw =
          typeof data.ui_language === "string" ? data.ui_language : data.ui_language?.language;
        const uiNorm = normalizeUiLanguage(uiRaw);
        if (uiNorm) {
          useI18nStore.getState().setUi(uiNorm, { push: false });
        } else {
          void hydrateUiLanguage();
        }

        const replyRaw =
          typeof data.reply_language === "string"
            ? data.reply_language
            : data.reply_language?.language;
        if (
          replyRaw === "auto" ||
          replyRaw === "en" ||
          replyRaw === "de" ||
          replyRaw === "es" ||
          replyRaw === "pt"
        ) {
          useI18nStore.getState().setReply(replyRaw, { push: false });
        } else {
          void hydrateReplyLanguage();
        }

        const subtitleRaw =
          typeof data.subtitle_language === "string"
            ? data.subtitle_language
            : data.subtitle_language?.language;
        const subtitleNorm = normalizeSubtitleLanguage(subtitleRaw);
        if (subtitleNorm) {
          useI18nStore.getState().setSubtitle(subtitleNorm, { push: false });
        } else {
          void hydrateSubtitleLanguage();
        }

        const theme = data.appearance?.theme;
        if (theme === "dark" || theme === "light" || theme === "system") {
          window.dispatchEvent(new CustomEvent("jarvis:theme-changed", { detail: { theme } }));
        }
        if (typeof data.voice_status?.ready === "boolean") {
          useEventStore.getState().setVoiceReady(data.voice_status.ready);
        }
      } catch {
        if (cancelled) return;
        void hydrateUiLanguage();
        void hydrateReplyLanguage();
        void hydrateSubtitleLanguage();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Wake lazy context menu or drag dock early if the user interacts before idle.
  useEffect(() => {
    if (idleReady || contextMenuWanted) return;
    const onContext = () => setContextMenuWanted(true);
    document.addEventListener("contextmenu", onContext, { capture: true, once: true });
    return () => document.removeEventListener("contextmenu", onContext, { capture: true });
  }, [idleReady, contextMenuWanted]);

  useEffect(() => {
    if (idleReady || dockWanted) return;
    const onDrag = () => setDockWanted(true);
    window.addEventListener("dragenter", onDrag, { capture: true, once: true });
    return () => window.removeEventListener("dragenter", onDrag, { capture: true });
  }, [idleReady, dockWanted]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!shouldOpenShortcutOverlay(event, appChord("shortcut_overlay"))) return;
      event.preventDefault();
      setShortcutsOpen(true);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const switcherOpen = useQuickSwitcher((s) => s.open);
  const createAgentOpen = useCreateAgentDialog((s) => s.open);
  const switcherEnabled = useQuickSwitchSettings((s) => s.enabled);
  const switcherCombo = useQuickSwitchSettings((s) => s.combo);
  useEffect(() => {
    if (!switcherEnabled) {
      useQuickSwitcher.getState().hide();
      return;
    }
    if (!switcherCombo) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.repeat || !eventMatchesChord(event, switcherCombo)) return;
      if (document.querySelector('[data-keybind-recording="true"]')) return;
      const inEditor = event.target instanceof Element && event.target.closest(".monaco-editor");
      const ctrlSpace = event.code === "Space" && event.ctrlKey && !event.altKey && !event.shiftKey && !event.metaKey;
      if (inEditor && ctrlSpace) return;
      event.preventDefault();
      event.stopPropagation();
      useQuickSwitcher.getState().toggle();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [switcherEnabled, switcherCombo]);

  useMacWindowCloseFallback();
  useWebSocket();
  useCommandPaletteHotkey();
  // The assistant's face everywhere reads one presence (store/presence).
  usePresenceDriver();
  useEffect(() => {
    if (!useEventStore.getState().solo) return listenForQuickChat();
  }, []);
  useBrainStatus();
  useVoiceStatus();
  useVoiceStateResync();
  useAssistantNameSeed();
  useCodingMode();
  useFileDropGuard();
  useAppZoom();
  useSectionUrlMemory();
  useGridSectionLayout();
  useSocietyWarmup();

  useEffect(() => installDictationFocusTracker(), []);

  const sidebar = useResizablePane({
    storageKey: SIDEBAR_WIDTH_STORAGE_KEY,
    defaultSize: SIDEBAR_DEFAULT_WIDTH,
    min: SIDEBAR_RAIL_WIDTH,
    max: 520,
  });

  const navCollapsed = useNavSidebarStore((state) => state.collapsed);
  const sidebarNarrow = sidebar.size < SIDEBAR_RAIL_AT_WIDTH;
  const widenNonce = useNavSidebarStore((state) => state.widenNonce);
  const resetSidebar = sidebar.reset;
  useEffect(() => useNavSidebarStore.setState({ narrow: sidebarNarrow }), [sidebarNarrow]);
  useEffect(() => {
    if (widenNonce > 0) resetSidebar();
  }, [widenNonce, resetSidebar]);
  const startSidebarResize = useCallback(
    (event: React.PointerEvent) => {
      if (navCollapsed) useNavSidebarStore.getState().setCollapsed(false);
      sidebar.startResize(event);
    },
    [navCollapsed, sidebar],
  );

  const activeSection = useEventStore((s) => s.activeSection);
  const mobileViewport = useMobileViewport();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mobileNavTriggerRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!mobileViewport) setMobileNavOpen(false);
  }, [mobileViewport]);
  useEffect(() => {
    setMobileNavOpen(false);
  }, [activeSection]);
  const voiceState = useEventStore((s) => s.voiceState);
  const cliConnectCoach = useEventStore((s) => s.cliConnectCoach);
  const sectionFullscreen = useSectionFullscreen();
  const solo = useEventStore((s) => s.solo);
  const missionDragging = useMissionDrag((s) => s.dragging);
  const hasNodePeek = useNodePeek((s) => s.peek !== null);

  const brokerMounted = !solo;
  const voiceChromeReady = idleReady || voiceState !== "idle";
  const editMenuReady = idleReady || contextMenuWanted;
  const dockReady = idleReady || dockWanted || missionDragging;
  const peekReady = idleReady || hasNodePeek;
  const visualizationActive = activeSection === "visualization";

  if (solo) {
    return (
      <div className="jarvis-nav-surface relative isolate flex h-screen w-screen overflow-hidden text-foreground">
        {voiceChromeReady && (
          <Suspense fallback={null}>
            {brokerMounted && <SubscriptionRealtimeTransportBroker />}
            <BrowserRealtimeControl controlOnly />
          </Suspense>
        )}
        <TopBar />
        <main className="relative flex min-w-0 flex-1 flex-col">
          <div className="h-8 shrink-0" />
          <div className="jarvis-sheet relative flex min-h-0 min-w-0 flex-1 flex-col">
            <SectionStage visualization={visualizationActive}>
              <MainView />
            </SectionStage>
            {peekReady && (
              <Suspense fallback={null}>
                <NodePeekHost />
              </Suspense>
            )}
          </div>
        </main>
        <ToastLayer />
        <HtmlOpenDialog />
        <DevinGateHost />
        <AppshotEditorHost />
        <LinkOpenDialogHost />
        {editMenuReady && (
          <Suspense fallback={null}>
            <EditContextMenu />
          </Suspense>
        )}
        {idleReady && (
          <Suspense fallback={null}>
            <ZoomIndicator />
          </Suspense>
        )}
        {shortcutsOpen && (
          <Suspense fallback={null}>
            <ShortcutOverlay open onOpenChange={setShortcutsOpen} />
          </Suspense>
        )}
        <CommandPaletteHost />
      </div>
    );
  }

  return (
    <div className={cn("relative isolate flex h-screen w-screen overflow-hidden text-foreground", sectionFullscreen ? "jarvis-nav-surface" : "bg-background")}>
      {voiceChromeReady && (
        <Suspense fallback={null}>
          {brokerMounted && <SubscriptionRealtimeTransportBroker />}
          <BrowserRealtimeControl controlOnly />
        </Suspense>
      )}

      {!sectionFullscreen && !mobileViewport && (
        <>
          <Sidebar
            width={sidebar.size}
            collapsed={navCollapsed}
          />

          {!navCollapsed && !sidebarNarrow && (
            <PaneResizer
              showLine={false}
              className="z-30 -mx-[3px]"
              orientation="vertical"
              onPointerDown={startSidebarResize}
              onDoubleClick={sidebar.reset}
              onNudge={sidebar.nudge}
              active={sidebar.isResizing}
              title={t("sidebar.resize_hint")}
            />
          )}
        </>
      )}

      <MobileNavDrawer
        open={mobileViewport && mobileNavOpen}
        onClose={() => setMobileNavOpen(false)}
        returnFocusTo={mobileNavTriggerRef}
      />

      <main className="relative flex min-w-0 flex-1 flex-col">
        {!(sectionFullscreen && activeSection === "agents") && <div className="h-8 shrink-0" data-testid="caption-rule" />}
        <div className={sectionFullscreen ? "relative flex min-h-0 min-w-0 flex-1 flex-col" : "jarvis-sheet relative flex min-h-0 min-w-0 flex-1 flex-col"}>
          <InputIsolationBanner />
          <TopBar
            onOpenNavigation={
              mobileViewport
                ? () => {
                    mobileNavTriggerRef.current = document.activeElement as HTMLElement | null;
                    setMobileNavOpen(true);
                  }
                : undefined
            }
          />
          {!(["agentic-ide", "chat-workspace", "agentic-ide-classic"].includes(activeSection)) && <VoiceWarmingBanner />}
          <SectionStage visualization={visualizationActive}>
            <MainView />
          </SectionStage>
          {peekReady && (
            <Suspense fallback={null}>
              <NodePeekHost />
            </Suspense>
          )}
        </div>
      </main>

      <ToastLayer>
        {idleReady && (
          <Suspense fallback={null}>
            <PluginReconnectHost />
          </Suspense>
        )}
      </ToastLayer>
      <HtmlOpenDialog />
      <DevinGateHost />
      <AppshotEditorHost />
      <LinkOpenDialogHost />
      {editMenuReady && (
        <Suspense fallback={null}>
          <EditContextMenu />
        </Suspense>
      )}
      {dockReady && (
        <Suspense fallback={null}>
          <DodaiosDock />
        </Suspense>
      )}
      {cliConnectCoach !== null && (
        <Suspense fallback={null}>
          <CliConnectPoller />
        </Suspense>
      )}
      <Suspense fallback={null}>
        <OnboardingGate activeSection={activeSection} />
      </Suspense>
      {switcherOpen && (
        <Suspense fallback={null}>
          <QuickSwitcher
            open
            onOpenChange={(next) => (next ? useQuickSwitcher.getState().show() : useQuickSwitcher.getState().hide())}
            initialQuery={useQuickSwitcher.getState().initialQuery}
          />
        </Suspense>
      )}
      {createAgentOpen && (
        <Suspense fallback={null}>
          <CreateAgentDialog />
        </Suspense>
      )}
      {idleReady && (
        <Suspense fallback={null}>
          <ZoomIndicator />
        </Suspense>
      )}
      {shortcutsOpen && (
        <Suspense fallback={null}>
          <ShortcutOverlay open onOpenChange={setShortcutsOpen} />
        </Suspense>
      )}
      <CommandPaletteHost />
    </div>
  );
}
