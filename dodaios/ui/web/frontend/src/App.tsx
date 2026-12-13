import { Suspense, lazy, useCallback, useEffect, useState } from "react";

import { useEventStore } from "@/store/events";
import { listenForQuickChat } from "@/lib/quickChat";
import { useWebSocket } from "@/hooks/useWebSocket";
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
import { NodePeekHost } from "@/components/nodes/peek/NodePeekHost";
import { useResizablePane } from "@/hooks/useResizablePane";
import { TopBar } from "@/components/layout/TopBar";
import { InputIsolationBanner } from "@/components/layout/InputIsolationBanner";
import { VoiceWarmingBanner } from "@/components/layout/VoiceWarmingBanner";
import { MainView } from "@/components/layout/MainView";
import { ViewErrorBoundary } from "@/components/ViewErrorBoundary";
import { ToastLayer } from "@/components/ToastLayer";
import { PluginReconnectHost } from "@/components/PluginReconnectHost";
import { AppshotEditorHost } from "@/components/appshot/AppshotEditorHost";
import { EditContextMenu } from "@/components/EditContextMenu";
import { useMacWindowCloseFallback } from "@/lib/macWindowClose";
import { hydrateReplyLanguage, hydrateUiLanguage, useT } from "@/i18n";
/*
  Lazy on purpose. The overlay pulls in the dialog primitives, the keyboard
  layout table and the keybind hook — none of which anything needs before
  someone presses `?`. Imported statically it put the startup chunk over the
  bundle budget, and every byte there is parsed before the UI paints. Only the
  key guard below stays eager, and it is a pure function over the event.
*/
const ShortcutOverlay = lazy(() =>
  import("@/components/ShortcutOverlay").then((m) => ({ default: m.ShortcutOverlay })),
);
import { shouldOpenShortcutOverlay } from "@/lib/shortcutOverlayTrigger";
import { appChord } from "@/store/appChordSettings";
/*
  Lazy for the same reason: the switcher carries every locale for its
  cross-language search, and nobody needs it before the first Ctrl+Space.
*/
const CreateAgentDialog = lazy(() =>
  import("@/components/society/create/CreateAgentDialog").then((m) => ({ default: m.CreateAgentDialogHost })),
);
const QuickSwitcher = lazy(() =>
  import("@/components/QuickSwitcher").then((m) => ({ default: m.QuickSwitcher })),
);
import { eventMatchesChord } from "@/lib/quickSwitchChord";
import { useQuickSwitchSettings } from "@/store/quickSwitchSettings";
import { useAppZoom } from "@/hooks/useAppZoom";
import { ZoomIndicator } from "@/components/ZoomIndicator";
import { useQuickSwitcher } from "@/store/quickSwitcher";
import { useCreateAgentDialog } from "@/components/society/create/createAgentStore";
import { DodaiosDock } from "@/components/DodaiosDock";
import { CliConnectPoller } from "@/components/CliConnectPoller";
import { OnboardingGate } from "@/components/onboarding/OnboardingGate";
import { installDictationFocusTracker } from "@/lib/dictationTarget";
import { SubscriptionRealtimeTransportBroker } from "@/components/voice/SubscriptionRealtimeTransportBroker";
import { BrowserRealtimeControl } from "@/components/voice/BrowserRealtimeControl";
import { cn } from "@/lib/utils";
import { useSectionFullscreen } from "@/lib/fullscreenSections";
import { useNavSidebarStore } from "@/store/navSidebar";

/**
 * The surface the active section is drawn on.
 *
 * Two grounds, because the app has two kinds of screen. Everything the app
 * writes itself sits on the section stage (`.jarvis-section-stage`). The
 * Visualization section shows pictures somebody ELSE produced — a rendered
 * chart, a diagram, a framed page — so it gets one quiet opaque ground with no
 * inherited text shadow, and a transparent PNG is judged against one flat
 * colour (`.jarvis-visualization-stage` in index.css).
 *
 * The choice belongs to the shell rather than to the view. The stage is the
 * surface a section is laid out ON, and it has to hold in BOTH shapes this
 * component renders: the full window with nav and top bar, and the chrome-less
 * detached window where the section is the whole screen.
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
  /*
    `?` opens the shortcut overlay. Registered here rather than per view so it
    works everywhere, and guarded by shouldOpenShortcutOverlay so it never eats
    a question mark typed into a message, a search box or a terminal pane.
    Escape and focus restoration are the dialog's own.
  */
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  useEffect(() => {
    void hydrateUiLanguage();
    void hydrateReplyLanguage();
  }, []);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!shouldOpenShortcutOverlay(event, appChord("shortcut_overlay"))) return;
      event.preventDefault();
      setShortcutsOpen(true);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  /*
    The quick switcher's chord (Ctrl+Space; ⌥+Space on a Mac — both can be
    changed or switched off under Settings → Keyboard shortcuts) opens the
    "type a section, press Enter" launcher. Listened for in the
    CAPTURE phase so it also works while a terminal pane has focus: xterm
    handles keys on its own textarea and would otherwise send the chord to the
    agent. Pressing it again closes the switcher, the way Spotlight's own
    chord toggles. While the Settings recorder is capturing, the chord must
    reach the recorder instead, so a recording session is skipped.
  */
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
      // Inside the code editor Ctrl+Space asks for suggestions, as in every
      // code editor; any other switcher chord still works there.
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
  useEffect(() => {
    if (!useEventStore.getState().solo) return listenForQuickChat();
  }, []);
  useBrainStatus();
  useVoiceStatus();
  useVoiceStateResync();
  useAssistantNameSeed();
  useCodingMode();
  useFileDropGuard();
  /*
   * Ctrl + `+` / `-` / `0` zoom the whole window, like a browser — real engine
   * zoom through the desktop shell. Chords and on/off live under Settings →
   * Keyboard shortcuts. See hooks/useAppZoom.
   */
  useAppZoom();
  /*
   * A reload puts the user back on the section they were on.
   *
   * The window reloads itself these days — a rebuilt frontend is picked up by
   * lib/bundleWatch instead of by restarting the application — and every one of
   * those reloads used to land on the default section, because the active one
   * lived only in the store. It is written into the address instead, which the
   * reload carries over. See hooks/useSectionUrlMemory.
   */
  useSectionUrlMemory();
  // The grid's own section id (an older link, a reload on the grid) shows the grid.
  useGridSectionLayout();
  // The Agents section opens with its roster and teams already loaded.
  useSocietyWarmup();

  /*
   * Remember which field the user is typing in, app-wide.
   *
   * A dictation into Jarvis's own window is delivered inside the page rather
   * than by synthetic keystrokes, and the target is decided when the transcript
   * arrives — by which time a dictation started from a button has already moved
   * focus onto that button. Tracking focus here is what lets the text still
   * land where the caret was. Mounted at the shell so it spans every section,
   * including the terminals of the Agentic IDE.
   */
  useEffect(() => installDictationFocusTracker(), []);

  /*
   * The sidebar's list is draggable, on every page.
   *
   * It matters most over a coding thread — every pixel taken from the list is a
   * pixel of agent output — but the seam belongs to the shell rather than to
   * one view: the sidebar is the same on every page, so its width is too.
   *
   * The lower bound is no list at all, not the narrowest width labels survive
   * at. Stopping at 200 px meant a workspace of a dozen terminals still gave a
   * fifth of the window to a list nobody was reading; dragged past
   * `SIDEBAR_RAIL_AT_WIDTH` the list folds away and the rail of icons stands
   * alone, and a double-click on the seam brings the designed width back
   * (`SIDEBAR_DEFAULT_WIDTH`).
   */
  const sidebar = useResizablePane({
    storageKey: SIDEBAR_WIDTH_STORAGE_KEY,
    defaultSize: SIDEBAR_DEFAULT_WIDTH,
    min: SIDEBAR_RAIL_WIDTH,
    max: 520,
  });

  /*
   * The sidebar starts EXPANDED: the assistant, the projects and the chats
   * are its list, and a rail alone would hide all of them. A list folded away
   * on purpose (a thread's maximize button) stays so until the seam is
   * dragged or the button is pressed again.
   *
   * Persisted separately from the drag width on purpose: expanding restores the
   * column the user sized, not the designed default. A storage read that throws
   * (private-mode WebView, storage disabled) degrades to the expanded default
   * rather than taking the shell down with it.
   */
  const navCollapsed = useNavSidebarStore((state) => state.collapsed);
  // The caption's sidebar button reads whether the list was dragged shut, and asks for its width back.
  const sidebarNarrow = sidebar.size < SIDEBAR_RAIL_AT_WIDTH;
  const widenNonce = useNavSidebarStore((state) => state.widenNonce);
  const resetSidebar = sidebar.reset;
  useEffect(() => useNavSidebarStore.setState({ narrow: sidebarNarrow }), [sidebarNarrow]);
  useEffect(() => {
    if (widenNonce > 0) resetSidebar();
  }, [widenNonce, resetSidebar]);
  // Dragging the seam is itself an "I want the sidebar" gesture: a drag that
  // left the rail state behind would snap straight back to icons and read as a
  // broken handle.
  const startSidebarResize = useCallback(
    (event: React.PointerEvent) => {
      if (navCollapsed) useNavSidebarStore.getState().setCollapsed(false);
      sidebar.startResize(event);
    },
    [navCollapsed, sidebar],
  );

  const activeSection = useEventStore((s) => s.activeSection);
  // Agents, Docs and the Wiki fill the window; the caption's home and back buttons leave them.
  const sectionFullscreen = useSectionFullscreen();
  const solo = useEventStore((s) => s.solo);

  /*
   * The realtime broker must exist exactly ONCE across all windows: it
   * registers WebRTC offers for the native voice session, and two live brokers
   * publish competing offers. The main window owns it; the editor tool windows
   * (`solo`) never mount one.
   */
  const brokerMounted = !solo;

  // Which ground the section is drawn on — see `SectionStage`. Read here rather
  // than inside it so both window shapes below get the same answer from one
  // place.
  const visualizationActive = activeSection === "visualization";

  /*
   * A detached solo window is one section in its own desktop window: the
   * section IS the window, so the app chrome around it — nav, onboarding,
   * dock — has no job here and is omitted rather than hidden. The caption
   * strip stays: it is the title bar of that window.
   * What stays is what any surface needs to function: toasts (many components
   * report through them) and the right-click edit menu (the desktop WebView
   * has no native context menu, so this is the only mouse-driven paste).
   */
  if (solo) {
    return (
      <div className="jarvis-nav-surface relative isolate flex h-screen w-screen overflow-hidden text-foreground">
        {brokerMounted && <SubscriptionRealtimeTransportBroker />}
        <BrowserRealtimeControl controlOnly />
        {/* The caption paints nothing: the window's ground shows through. */}
        <TopBar />
        {/* No z-index on the stage column — see the shell below. */}
        <main className="relative flex min-w-0 flex-1 flex-col">
          <div className="h-8 shrink-0" />
          <div className="jarvis-sheet relative flex min-h-0 min-w-0 flex-1 flex-col">
          <SectionStage visualization={visualizationActive}>
            <MainView />
          </SectionStage>
          {/* A page card in a detached chat docks its node beside it. */}
          <NodePeekHost />
          </div>
        </main>
        <ToastLayer />
        {/* Only this window's own "Edit" opens it here; the card's request
            goes to the main window (handleAppshotEditRequest). */}
        <AppshotEditorHost />
        <EditContextMenu />
        <ZoomIndicator />
        {shortcutsOpen && (
          <ViewErrorBoundary resetKey="shortcuts-solo" viewName="Shortcuts" onRecover={() => setShortcutsOpen(false)}>
            <Suspense fallback={null}>
              <ShortcutOverlay open onOpenChange={setShortcutsOpen} />
            </Suspense>
          </ViewErrorBoundary>
        )}
      </div>
    );
  }

  return (
    // The frame: the caption and the sidebar's rail share one ground, the
    // darkest, and the list and the main area stand in it. A section that
    // fills the window draws its own columns on the sidebar's ground.
    <div className={cn("relative isolate flex h-screen w-screen overflow-hidden text-foreground", sectionFullscreen ? "jarvis-nav-surface" : "bg-background")}>
      {brokerMounted && <SubscriptionRealtimeTransportBroker />}
      <BrowserRealtimeControl controlOnly />

      {!sectionFullscreen && (
        <>
          <Sidebar
            width={sidebar.size}
            collapsed={navCollapsed}
          />

          {/* The seam between the sidebar's list and the main area, on every page. It lies over
              the edge and takes no width, so the line under the caption runs through. */}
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
        </>
      )}

      {/*
        The stage column carries NO z-index, and must not get one back.

        A positive z-index here makes <main> its own stacking context, and
        then every full-screen overlay a section renders inside it — an image
        preview, the view dialogs, their scrims — is trapped at THAT level
        however high its own z-index climbs. The nav column beside it (z-20)
        then paints over the overlay: the sidebar logo, the assistant name and
        the voice state landed on top of a full-screen preview's own header,
        one line of text over the other.

        `relative` alone is all the column needs, and the overlays inside
        reach the app's real dialog levels. Guarded by
        components/layout/overlay-stacking.test.ts.
      */}
      <main className="relative flex min-w-0 flex-1 flex-col">
        {/* Room for the caption. The Agents page draws its own columns up to
            the window's top edge, so it has none. */}
        {!(sectionFullscreen && activeSection === "agents") && <div className="h-8 shrink-0" data-testid="caption-rule" />}
        <div className={sectionFullscreen ? "relative flex min-h-0 min-w-0 flex-1 flex-col" : "jarvis-sheet relative flex min-h-0 min-w-0 flex-1 flex-col"}>
        {/* Outside input software (dictation, text expanders, auto-type) cannot
            reach an elevated window: an OS-level gate the user must be told
            about, since nothing else reports it. */}
        <InputIsolationBanner />
        <TopBar />
        {!(["agentic-ide", "chat-workspace", "agentic-ide-classic"].includes(activeSection)) && <VoiceWarmingBanner />}
        <SectionStage visualization={visualizationActive}>
          <MainView />
        </SectionStage>
        {/* A node opened from a conversation: docked split-panel beside the chat (components/nodes/peek). */}
        <NodePeekHost />
        </div>
      </main>

      <ToastLayer>
        <PluginReconnectHost />
      </ToastLayer>
      {/* The appshot editor, over whatever is open (a click on the appshot
          card in the screen corner opens it). */}
      <AppshotEditorHost />
      {/* Right-click Cut/Copy/Paste. The desktop WebView ships with its own
          context menu disabled, so without this there is no mouse-driven paste
          anywhere in the app — including the IDE terminals. */}
      <EditContextMenu />
      {/* Always-present "Jarvis presence" drop dock — drag a mission/output
          card here to pull it into the live conversation context. */}
      <DodaiosDock />
      {/* Background polling for CLI OAuth logins — polls /check every 3s
          as long as a cliConnectCoach is set in the store. */}
      <CliConnectPoller />
      {/* Blocking onboarding gate — overlays everything until first-run setup is complete. */}
      <OnboardingGate activeSection={activeSection} />
      {/* The switcher chord anywhere; the chunk loads on first use. Main window only:
          a detached solo window IS one section, there is nowhere to switch. */}
      {switcherOpen && (
        <ViewErrorBoundary resetKey="quick-switcher" viewName="QuickSwitcher" onRecover={() => useQuickSwitcher.getState().hide()}>
          <Suspense fallback={null}>
            <QuickSwitcher
              open
              onOpenChange={(next) => (next ? useQuickSwitcher.getState().show() : useQuickSwitcher.getState().hide())}
              initialQuery={useQuickSwitcher.getState().initialQuery}
            />
          </Suspense>
        </ViewErrorBoundary>
      )}
      {/* Every plus in the agent society opens this; the chunk loads on first use. */}
      {createAgentOpen && (
        <ViewErrorBoundary resetKey="create-agent" viewName="CreateAgentDialog" onRecover={() => useCreateAgentDialog.getState().cancel()}>
          <Suspense fallback={null}>
            <CreateAgentDialog />
          </Suspense>
        </ViewErrorBoundary>
      )}
      {/* Names the level after Ctrl + Plus / Minus, like Chrome's zoom bubble. */}
      <ZoomIndicator />
      {/* `?` anywhere in the app opens this; the chunk loads on first use. */}
      {shortcutsOpen && (
        <ViewErrorBoundary resetKey="shortcuts" viewName="Shortcuts" onRecover={() => setShortcutsOpen(false)}>
          <Suspense fallback={null}>
            <ShortcutOverlay open onOpenChange={setShortcutsOpen} />
          </Suspense>
        </ViewErrorBoundary>
      )}
    </div>
  );
}
