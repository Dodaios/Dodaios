import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { ArrowUpRight, ChevronDown, Loader2 } from "lucide-react";

import { AssistantChat } from "@/components/home/AssistantChat";
import { EditContextMenu } from "@/components/EditContextMenu";
import { NodePeekHost } from "@/components/nodes/peek/NodePeekHost";
import { ToastLayer } from "@/components/ToastLayer";
import { useAssistantNameSeed } from "@/hooks/useAssistantNameSeed";
import { useFileDropGuard } from "@/hooks/useFileDropGuard";
import { useVoiceStatus } from "@/hooks/useVoiceStatus";
import { useWebSocket } from "@/hooks/useWebSocket";
import { hydrateReplyLanguage, hydrateUiLanguage, useT } from "@/i18n";
import { installDictationFocusTracker } from "@/lib/dictationTarget";
import { focusChatComposer } from "@/lib/newChat";
import { getElectronDesktopBridge } from "@/lib/electronBrowser";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { showMainWindow, type MainWindowOptions } from "@/lib/quickChat";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore, type SectionId } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import "./quickChat.css";

// Start fetching the chat view chunk in parallel with QuickChatWindow mount so
// the overlay skips the sequential lazy-chunk waterfall without bloating index.js.
void import("@/components/dodaiosChat/DodaiosChatView");

/** The native bar owns the collapsed state. Hide this window through its
 * shell, without a network round trip. Other desktop hosts use the API. */
async function hideChatWindow(): Promise<void> {
  const desktop = getElectronDesktopBridge();
  if (desktop?.windowCommand) {
    try {
      const result = await desktop.windowCommand("minimize", "quick-chat");
      if ((result as { ok?: boolean } | null)?.ok) return;
    } catch (error) {
      console.warn("Native chat collapse failed, trying the desktop API", error);
    }
  }
  const response = await fetch("/api/window/command", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "minimize", view: "quick-chat" }),
    signal: AbortSignal.timeout(8000),
  });
  if (!response.ok || !(await response.json()).ok) throw new Error("Cannot collapse chat");
}

/** A second view of the lead session. AssistantChat owns its usual socket,
 * transcript and composer. The main window remains the sole call broker. */
export default function QuickChatWindow() {
  const t = useT();
  const [phase, setPhase] = useState<"opening" | "open" | "closing" | "closed">("opening");
  const connected = useEventStore((s) => s.connected);
  const sessionId = useAgentChatStore((s) => s.activeSessionId);
  const opening = useAgentChatStore((s) => s.opening === true);
  const hasVisibleHistory = useAgentChatStore(
    (s) => (s.recent !== undefined && s.recent.length > 0) || s.timeline.items.length > 0,
  );
  const [readySent, setReadySent] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  useWebSocket();
  useAssistantNameSeed();
  useVoiceStatus();
  useFileDropGuard();
  useEffect(() => {
    void hydrateUiLanguage();
    void hydrateReplyLanguage();
    return installDictationFocusTracker();
  }, []);
  useEffect(() => {
    if (connected) focusChatComposer();
  }, [connected, sessionId]);

  // Keep the conversation mounted through a collapse, including its draft.
  const reveal = useCallback(() => setPhase("opening"), []);
  // The host can request a reveal between frames. Focus only after React
  // has made the mounted textarea visible again.
  useLayoutEffect(() => {
    if (phase === "opening") focusChatComposer();
  }, [phase]);
  useEffect(() => {
    if (phase !== "opening") return;
    // A paused or cancelled CSS animation never fires animationend. Always
    // release its initial transparent frame after the 320 ms transition.
    const timer = window.setTimeout(() => {
      setPhase((value) => value === "opening" ? "open" : value);
    }, 360);
    return () => window.clearTimeout(timer);
  }, [phase]);
  const collapse = useCallback(() => setPhase("closing"), []);
  useLayoutEffect(() => {
    const restore = (event: Event) => {
      // A focused native window must never remain transparent if its explicit
      // expand message was delivered while the renderer was suspended.
      if (document.visibilityState === "visible" && hasEmbeddedDesktopBridge() &&
          (!getElectronDesktopBridge() || (event.type === "focus" && document.hasFocus()))) {
        setPhase((value) => value === "closed" ? "opening" : value);
      }
    };
    document.addEventListener("visibilitychange", restore);
    window.addEventListener("focus", restore);
    window.addEventListener("dodaios:bar-expand", reveal);
    return () => {
      document.removeEventListener("visibilitychange", restore);
      window.removeEventListener("focus", restore);
      window.removeEventListener("dodaios:bar-expand", reveal);
    };
  }, [reveal]);

  // Signal native readiness only after the initial lead transcript is painted
  // (or after a short ceiling when offline / genuinely empty), so the overlay
  // never flashes an unhydrated frame.
  const chatHydrated = hasVisibleHistory || !opening;
  useLayoutEffect(() => {
    if (readySent || !chatHydrated) return;
    setReadySent(true);
    window.dispatchEvent(new Event("dodaios:bar-ready"));
  }, [chatHydrated, readySent]);
  useEffect(() => {
    if (readySent) return;
    const ceiling = window.setTimeout(() => {
      setReadySent(true);
      window.dispatchEvent(new Event("dodaios:bar-ready"));
    }, 1200);
    return () => window.clearTimeout(ceiling);
  }, [readySent]);
  useEffect(() => {
    if (phase !== "closing") return;
    const finish = async () => {
      if (!hasEmbeddedDesktopBridge()) {
        setPhase("closed");
        return;
      }
      try {
        await hideChatWindow();
        setPhase((value) => value === "closing" ? "closed" : value);
      } catch (error) {
        console.warn("Could not return to the bar", error);
        setPhase("open");
      }
    };
    const delay = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 210;
    const timer = window.setTimeout(() => void finish(), delay);
    return () => window.clearTimeout(timer);
  }, [phase]);
  useEffect(() => {
    if (phase === "closed" || phase === "closing") return;
    // The message menu can disappear in its document listener before
    // Escape reaches window. Remember who owned the key before it bubbled.
    let menuEscape: KeyboardEvent | undefined;
    const capture = (event: KeyboardEvent) => {
      if (event.key === "Escape" && document.querySelector('[role="dialog"], [role="menu"], [role="listbox"]')) {
        menuEscape = event;
      }
    };
    const keydown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && event !== menuEscape && !event.defaultPrevented &&
          !event.isComposing && !event.repeat) collapse();
    };
    window.addEventListener("keydown", capture, true);
    window.addEventListener("keydown", keydown);
    return () => {
      window.removeEventListener("keydown", capture, true);
      window.removeEventListener("keydown", keydown);
    };
  }, [phase, collapse]);

  const expand = useCallback(async (section: SectionId, options?: MainWindowOptions) => {
    if (!hasEmbeddedDesktopBridge()) {
      window.location.assign("/?view=" + encodeURIComponent(section));
      return;
    }
    setPending(true);
    setFailed(false);
    try {
      if (await showMainWindow(section, options)) collapse();
      else setFailed(true);
    } catch (error) {
      console.warn("Could not open the main conversation", error);
      setFailed(true);
    } finally {
      setPending(false);
    }
  }, [collapse]);

  // The shared composer's links (e.g. provider settings) and inline coding-agent
  // chips need the full app. Forward the selected coding thread so the main
  // window opens that exact agent instead of whatever thread it last showed.
  const destination = useEventStore((s) => s.activeSection);
  useEffect(() => {
    if (destination === "chats") return;
    const codingThreadId = destination === "agentic-ide"
      ? useIdeThreadsStore.getState().selection.sessionId ?? undefined
      : undefined;
    useEventStore.getState().setActiveSection("chats");
    void expand(destination, codingThreadId ? { codingThreadId } : undefined);
  }, [destination, expand]);

  return (
    <main
      className="quick-chat"
      data-testid="quick-chat"
      data-browser={!hasEmbeddedDesktopBridge() ? "" : undefined}
      data-native-frame={getElectronDesktopBridge() && /Windows NT/i.test(navigator.userAgent) ? "" : undefined}
      data-phase={phase}
      onAnimationEnd={(event) => {
        if (event.target === event.currentTarget && phase === "opening") setPhase("open");
      }}
    >
      <div className="quick-chat-panel">
        <header className="quick-chat-caption">
          <div className="pywebview-drag-region quick-chat-brand">
            <img alt="" draggable={false} src="/dodaios-gigi-256.png" />
            <span>Dodaios</span>
          </div>
          <button type="button" onClick={() => void expand("chats")} disabled={pending}
            className="quick-chat-main" title={t("topbar.main_chat_open")}>
            {t("topbar.main_chat")}
            {pending ? <Loader2 className="animate-spin" aria-hidden /> : <ArrowUpRight aria-hidden />}
          </button>
          <button type="button" aria-label={t("topbar.collapse_chat")} title={t("topbar.collapse_chat")}
            data-testid="collapse-chat" onClick={collapse}>
            <ChevronDown aria-hidden />
          </button>
        </header>
        {failed && <p role="alert" className="px-3 py-2 text-sm text-destructive">{t("topbar.main_chat_failed")}</p>}
        <AssistantChat compact />
        <NodePeekHost />
        <ToastLayer />
        <EditContextMenu />
      </div>
      {phase === "closed" && !hasEmbeddedDesktopBridge() && (
        <button type="button" className="quick-chat-reopen" aria-label={t("nav.chat_workspace")}
          title={t("nav.chat_workspace")} onClick={reveal} />
      )}
    </main>
  );
}
