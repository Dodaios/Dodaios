import { useState, type ReactNode } from "react";
import { ArrowUp, AudioLines, Mic, MicOff, SquareTerminal } from "lucide-react";
import { fill, useT } from "@/i18n";
import { endThreadVoice, pressThreadVoice, startThreadVoice, type VoiceCall } from "@/lib/cliVoiceApi";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";
import { useEventStore, type VoiceState } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useWorkspacePanes, useWorkspacePanesStore } from "@/store/workspacePanes";
import { AgentMark } from "../AgentMark";
import { VoiceOrb } from "../VoiceOrb";
import { useThreadChat } from "./threadModel";

const ORB: Record<VoiceCall["phase"], VoiceState> = {
  starting: "connecting", listening: "listening", speaking: "speaking", working: "thinking",
  muted: "paused", asking: "paused", off: "idle",
};

/** The open thread's voice call and the terminal it runs in; null without one. */
export function useThreadCall(sessionId: string | null): { call: VoiceCall; pane: WorkspacePaneRow } | null {
  const chat = useThreadChat();
  const told = chat((state) => (state.activeSessionId === sessionId ? state.timeline.voiceCall : undefined));
  const pane = useWorkspacePanes(Boolean(sessionId)).find((row) => row.thread_id && row.thread_id === sessionId);
  // The socket is ahead of the pane list: `null` there means the call is over.
  const call = told === undefined ? pane?.voice_call : told;
  return pane && call ? { call, pane } : null;
}

function Round({ label, testId, tone, waits = false, onClick, children }: {
  label: string; testId: string; tone: string; waits?: boolean; onClick: () => void; children: ReactNode;
}) {
  // Not `disabled` while it waits: the button would lose the focus, and the space bar with it.
  return <button type="button" aria-label={label} title={label} data-testid={testId} aria-disabled={waits}
    onClick={() => { if (!waits) onClick(); }}
    className={cn("flex h-8 w-8 items-center justify-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      tone, waits && "cursor-default opacity-40")}>
    {children}
  </button>;
}

/**
 * The message box during a voice call with the coding agent.
 *
 * The call runs in the agent's own terminal; the person stays in the thread.
 * What both say arrives above as messages, and here stands what the terminal
 * shows right now: who speaks, and the words being taken down. Approvals are
 * answered in the terminal, one click away.
 */
export function ThreadCallBar({ call, pane, strip }: { call: VoiceCall; pane: WorkspacePaneRow; strip?: ReactNode }) {
  const t = useT();
  const [ending, setEnding] = useState(false);
  const threadId = pane.thread_id ?? "";
  const agent = pane.display_name;
  const act = (work: Promise<unknown>) => void work.catch((error: unknown) =>
    useEventStore.getState().pushToast("error", error instanceof Error ? error.message : String(error)));
  const end = () => {
    setEnding(true);
    act(endThreadVoice(threadId).then(() => useWorkspacePanesStore.getState().load()).finally(() => setEnding(false)));
  };
  const dictates = call.can_send || (!call.can_mute && (call.phase === "off" || call.phase === "working"));

  return <div className="selection-text-only mx-auto w-full max-w-[760px]" data-testid="thread-call" data-phase={call.phase}>
    <div className="flex justify-center pb-3" aria-hidden><VoiceOrb state={ORB[call.phase]} size={72} /></div>
    <div className="relative z-10 overflow-hidden rounded-[20px] border border-border-strong/75 bg-card shadow-[0_12px_32px_-12px_rgb(var(--scrim-rgb)/0.55)]">
      <p role="status" className={cn("max-h-[30vh] min-h-[56px] overflow-y-auto px-5 pb-2 pt-4 text-[15px] leading-6",
        call.heard ? "italic text-foreground" : "text-muted-foreground")}>
        {call.heard || fill(t(`ide_threads.voice.call.${call.phase}`), { agent })}
      </p>
      <div className="flex items-center justify-between gap-2 px-4 pb-3.5 pt-1">
        <div className="flex min-w-0 items-center gap-2 text-sm text-muted-foreground">
          <AgentMark agent={pane.agent} label={agent} variant="plain" size="sm" />
          <button type="button" data-testid="thread-call-terminal"
            onClick={() => useIdeThreadsStore.getState().openPane({ workspaceId: pane.workspace_id, name: pane.name, historyId: pane.history_id })}
            className={cn("inline-flex h-8 min-w-0 items-center gap-1.5 rounded-full px-2.5 transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              call.phase === "asking" && "bg-accent text-accent-foreground hover:bg-accent hover:text-accent-foreground")}>
            <SquareTerminal className="h-4 w-4 shrink-0" aria-hidden />
            <span className="truncate">{t("ide_threads.voice.call.terminal")}</span>
          </button>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {call.can_mute && <Round testId="thread-call-mute" label={t(call.phase === "muted" ? "ide_threads.voice.call.unmute" : "ide_threads.voice.call.mute")}
            tone={call.phase === "muted" ? "bg-destructive/15 text-destructive" : "text-muted-foreground hover:bg-secondary hover:text-foreground"}
            onClick={() => act(pressThreadVoice(threadId, "mute"))}>
            {call.phase === "muted" ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          </Round>}
          {dictates && <Round testId="thread-call-talk" label={t(call.can_send ? "ide_threads.voice.call.send" : "ide_threads.voice.call.talk")}
            tone="bg-accent text-accent-foreground" waits={call.phase === "working"}
            onClick={() => act(call.can_send ? pressThreadVoice(threadId, "send") : startThreadVoice(threadId))}>
            {call.can_send ? <ArrowUp className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          </Round>}
          <button type="button" data-testid="thread-call-end" disabled={ending} onClick={end}
            className="inline-flex h-8 items-center gap-1.5 rounded-full bg-secondary px-3 text-sm font-medium text-foreground transition-colors hover:bg-destructive hover:text-destructive-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40">
            <AudioLines className="h-4 w-4" aria-hidden />{t("ide_threads.voice.call.end")}
          </button>
        </div>
      </div>
    </div>
    {strip}
  </div>;
}
