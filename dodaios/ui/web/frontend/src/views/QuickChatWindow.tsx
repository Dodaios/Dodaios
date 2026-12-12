import { useCallback, useEffect, useState } from "react";
import { ArrowUpRight, Loader2, X } from "lucide-react";

import { AssistantChat } from "@/components/home/AssistantChat";
import { EditContextMenu } from "@/components/EditContextMenu";
import { useDesktopChrome } from "@/components/layout/WindowControls";
import { NodePeekHost } from "@/components/nodes/peek/NodePeekHost";
import { ToastLayer } from "@/components/ToastLayer";
import { useAssistantNameSeed } from "@/hooks/useAssistantNameSeed";
import { useFileDropGuard } from "@/hooks/useFileDropGuard";
import { useVoiceStatus } from "@/hooks/useVoiceStatus";
import { useWebSocket } from "@/hooks/useWebSocket";
import { hydrateReplyLanguage, hydrateUiLanguage, useT } from "@/i18n";
import { installDictationFocusTracker } from "@/lib/dictationTarget";
import { focusChatComposer } from "@/lib/newChat";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { showMainWindow } from "@/lib/quickChat";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore, type SectionId } from "@/store/events";
import "./quickChat.css";

/** A second view of the lead session. AssistantChat owns its usual socket,
 * transcript and composer. The main window remains the sole call broker. */
export default function QuickChatWindow() {
  const t = useT();
  const { command } = useDesktopChrome();
  const connected = useEventStore((s) => s.connected);
  const sessionId = useAgentChatStore((s) => s.activeSessionId);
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

  const expand = useCallback(async (section: SectionId) => {
    if (!hasEmbeddedDesktopBridge()) {
      window.location.assign("/?view=" + encodeURIComponent(section));
      return;
    }
    setPending(true);
    setFailed(false);
    try {
      if (await showMainWindow(section)) command("minimize");
      else setFailed(true);
    } catch (error) {
      console.warn("Could not open the main conversation", error);
      setFailed(true);
    } finally {
      setPending(false);
    }
  }, [command]);

  // The shared composer's links (e.g. provider settings) need the full app.
  const destination = useEventStore((s) => s.activeSection);
  useEffect(() => {
    if (destination === "chats") return;
    useEventStore.getState().setActiveSection("chats");
    void expand(destination);
  }, [destination, expand]);

  return (
    <main className="quick-chat relative flex h-screen min-w-0 flex-col overflow-hidden bg-background text-foreground" data-testid="quick-chat">
      <header className="flex h-12 shrink-0 items-center gap-1 border-b border-border pl-3 pr-2">
        <div className="pywebview-drag-region flex h-full min-w-0 flex-1 select-none items-center gap-2">
          <img alt="" draggable={false} src="/dodaios-gigi-256.png" className="pointer-events-none size-7" />
          <span className="pointer-events-none truncate text-sm font-semibold">Dodaios</span>
        </div>
        <button type="button" onClick={() => void expand("chats")} disabled={pending} title={t("topbar.main_chat_open")}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          {t("topbar.main_chat")}
          {pending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ArrowUpRight className="size-4" aria-hidden />}
        </button>
        <button type="button" aria-label={t("topbar.close")} title={t("topbar.close")} onClick={() => hasEmbeddedDesktopBridge() ? command("close") : window.close()}
          className="inline-flex size-8 items-center justify-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          <X className="size-4" aria-hidden />
        </button>
      </header>
      {failed && <p role="alert" className="px-3 py-2 text-sm text-destructive">{t("topbar.main_chat_failed")}</p>}
      <AssistantChat />
      <NodePeekHost />
      <ToastLayer />
      <EditContextMenu />
    </main>
  );
}
