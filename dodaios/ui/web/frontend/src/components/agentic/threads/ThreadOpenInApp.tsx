import { AppWindow } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { openThreadInApp } from "@/lib/cliVoiceApi";
import { useEventStore } from "@/store/events";
import { ThreadMenuItem } from "./ThreadPopover";
import { useThreadChatStore } from "./threadModel";

/**
 * "Open in the Claude app": for an agent whose desktop app lists only its
 * own chats and whose CLI can hand one over. Other agents show no row here:
 * their app lists the thread by itself, or there is no supported way.
 */
export function ThreadOpenInApp({ session, disabled, onDone }: { session: AgentChatSession; disabled: boolean; onDone: () => void }) {
  const t = useT();
  const provider = useThreadChatStore((state) => state.catalog?.providers.find((row) => row.id === session.provider));
  if (!provider?.opens_in_app || session.computer_id) return null;
  const open = () => {
    onDone();
    const { pushToast } = useEventStore.getState();
    openThreadInApp(session.session_id)
      .then(() => pushToast("success", t("ide_threads.open_in_app.opened")))
      .catch((error: unknown) => pushToast("error", error instanceof Error ? error.message : String(error)));
  };
  return <ThreadMenuItem icon={<AppWindow className="h-3.5 w-3.5" />} label={fill(t("ide_threads.open_in_app.action"), { app: provider.opens_in_app })}
    disabled={disabled || !session.message_count} onSelect={open} />;
}
