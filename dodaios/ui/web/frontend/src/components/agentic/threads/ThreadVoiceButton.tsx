import { useMemo, useState } from "react";
import { AudioLines, Loader2 } from "lucide-react";
import { fill, useT } from "@/i18n";
import { AgentChatApiError, createAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { startThreadVoice } from "@/lib/cliVoiceApi";
import { cn } from "@/lib/utils";
import { runningTurn, waitsInBackground } from "@/components/agentchat/reduce";
import { joinProviderOptions } from "@/store/agentChat";
import { draftSessionInput } from "@/store/agentChatDraft";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useWorkspacePanes, useWorkspacePanesStore } from "@/store/workspacePanes";
import { agentName } from "./ThreadPickers";
import { threadAgents, useThreadChat } from "./threadModel";

/** Refusals the person can act on, each with its own sentence. */
const REASONS = new Set(["busy", "remote", "signed_out", "no_conversation", "not_found"]);

/**
 * Starts the picked coding agent's OWN voice mode on this thread.
 *
 * No agent offers it to the headless runs a thread is made of, so the thread's
 * conversation opens in the agent's terminal, over the thread, with voice on.
 * Closing that terminal brings the thread back with what was said in it. An
 * agent without a voice mode shows no button; dictation next to it is ours and
 * works with every agent.
 */
export function ThreadVoiceButton({ prepareDraft, onSessionCreated }: {
  prepareDraft: () => Promise<string | null>;
  onSessionCreated?: (session: AgentChatSession) => void;
}) {
  const t = useT();
  const chat = useThreadChat();
  const provider = chat((state) => state.draft.provider);
  const computerId = chat((state) => state.draft.computerId);
  const sessionId = chat((state) => state.activeSessionId);
  const timeline = chat((state) => state.timeline);
  const catalog = chat((state) => state.catalog);
  const connections = chat((state) => state.connections);
  const [starting, setStarting] = useState(false);
  const agent = useMemo(
    () => threadAgents(catalog ? joinProviderOptions(catalog.providers, connections) : []).find((row) => row.id === provider),
    [catalog, connections, provider],
  );
  const offered = Boolean(agent?.cli_voice && agent.connected && !computerId);
  const pane = useWorkspacePanes(offered && Boolean(sessionId)).find((row) => row.thread_id && row.thread_id === sessionId);
  if (!offered || !agent?.cli_voice) return null;

  const live = runningTurn(timeline);
  const on = pane?.status === "live";
  const busy = !on && live !== null && !waitsInBackground(live);
  const label = fill(t(on ? "ide_threads.voice.show" : `ide_threads.voice.start_${agent.cli_voice.mode}`), { agent: agentName(agent) });

  const start = async () => {
    setStarting(true);
    try {
      let id = chat.getState().activeSessionId;
      if (!id) {
        const cwd = await prepareDraft();
        if (cwd === null || chat.getState().activeSessionId) return;
        const session = await createAgentChatSession(draftSessionInput({ ...chat.getState().draft, cwd }, "agent"));
        onSessionCreated?.(session);
        id = session.session_id;
        chat.getState().openSession(id);
      }
      const opened = await startThreadVoice(id);
      await useWorkspacePanesStore.getState().load();
      if (chat.getState().activeSessionId === id) useIdeThreadsStore.getState().openPane(opened);
    } catch (error) {
      const code = error instanceof AgentChatApiError ? error.code : "";
      const reason = REASONS.has(code) ? t(`ide_threads.voice.${code}`) : error instanceof Error ? error.message : String(error);
      useEventStore.getState().pushToast("error", reason);
    } finally {
      setStarting(false);
    }
  };

  return <button type="button" aria-label={label} title={label} aria-pressed={on} data-testid="thread-cli-voice"
    disabled={starting || busy} onClick={() => void start()}
    className={cn("inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent",
      on && "bg-secondary text-foreground")}>
    {starting ? <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden /> : <AudioLines className="h-4 w-4" aria-hidden />}
  </button>;
}
