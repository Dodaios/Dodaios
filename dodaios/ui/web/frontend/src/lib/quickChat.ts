import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";

import { resolveSectionId, useEventStore, type SectionId } from "@/store/events";

const CHANNEL = "dodaios.quick-chat";

/** The main window alone owns navigation. Other tool windows stay put. */
export function listenForQuickChat() {
  if (typeof BroadcastChannel === "undefined") return;
  const channel = new BroadcastChannel(CHANNEL);
  channel.onmessage = async ({ data }) => {
    const section = resolveSectionId(data?.section);
    if (!section || !hasEmbeddedDesktopBridge()) return;
    if (section === "chats") {
      const { openAssistantConversation } = await import("@/components/layout/AssistantRow");
      openAssistantConversation();
    } else {
      useEventStore.getState().setActiveSection(section);
    }
    channel.postMessage("opened");
  };
  return () => channel.close();
}

/** The desktop may be recreating a closed main window. Wait for its UI to
 * acknowledge the switch before minimizing the always-on-top chat. */
export async function showMainWindow(section: SectionId): Promise<boolean> {
  const response = await fetch("/api/window/focus", { method: "POST", signal: AbortSignal.timeout(8000) });
  if (!response.ok || !(await response.json()).ok) return false;
  const channel = new BroadcastChannel(CHANNEL);
  return new Promise((resolve) => {
    const send = () => channel.postMessage({ section });
    const retry = window.setInterval(send, 350);
    const timeout = window.setTimeout(() => finish(false), 8000);
    function finish(ok: boolean) {
      window.clearInterval(retry);
      window.clearTimeout(timeout);
      channel.close();
      resolve(ok);
    }
    channel.onmessage = ({ data }) => {
      if (data === "opened") finish(true);
    };
    send();
  });
}
