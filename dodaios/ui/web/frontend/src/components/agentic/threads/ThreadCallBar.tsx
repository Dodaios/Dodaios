import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowUp, Mic, MicOff, Square, SquareTerminal } from "lucide-react";
import { fill, useT } from "@/i18n";
import { runningTurn } from "@/components/agentchat/reduce";
import { endThreadVoice, pressThreadVoice, sayInThreadVoice, startThreadVoice, type VoiceCall } from "@/lib/cliVoiceApi";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import { PetMark } from "@/components/pets/PetMark";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useWorkspacePanes, useWorkspacePanesStore } from "@/store/workspacePanes";
import { CallBars, CallLight } from "./call/CallIndicators";
import { SwapLabel } from "./call/CallWork";
import { SpokenCaption } from "./call/SpokenCaption";
import { useSpoken } from "./call/useSpoken";
import { useTravel } from "./call/useTravel";
import { threadDrafts } from "./threadDraftText";
import { useThreadChat } from "./threadModel";

const DIALING: VoiceCall = { phase: "starting", heard: "", level: 0, can_mute: false, can_send: false };

export interface ThreadCall {
  call: VoiceCall;
  /** The agent's name. */
  agent: string;
  /** The terminal the call runs in; absent for the moment it takes to open. */
  pane?: WorkspacePaneRow;
}

/** The open thread's voice call; null without one. `dialing`: the agent just called from this thread. */
export function useThreadCall(sessionId: string | null, dialing: string | null = null): ThreadCall | null {
  const chat = useThreadChat();
  const told = chat((state) => (state.activeSessionId === sessionId ? state.timeline.voiceCall : undefined));
  const pane = useWorkspacePanes(Boolean(sessionId)).find((row) => row.thread_id && row.thread_id === sessionId);
  // The socket is ahead of the pane list: `null` there means the call is over.
  const call = told === undefined ? pane?.voice_call : told;
  if (pane && call) return { call, pane, agent: pane.display_name };
  return dialing ? { call: DIALING, agent: dialing } : null;
}

const BUTTON = "flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const QUIET = "text-muted-foreground hover:bg-secondary hover:text-foreground";
const SIGNAL = "bg-accent text-accent-foreground";

function Round({ label, testId, tone, waits = false, onClick, children }: {
  label: string; testId: string; tone: string; waits?: boolean; onClick: () => void; children: ReactNode;
}) {
  // Not `disabled` while it waits: the button would lose the focus, and the space bar with it.
  return <button type="button" aria-label={label} title={label} data-testid={testId} aria-disabled={waits}
    onClick={() => { if (!waits) onClick(); }} className={cn(BUTTON, tone, waits && "cursor-default opacity-40")}>
    {children}
  </button>;
}

/** The person's words as the agent takes them down: one line that always shows its end. */
function LiveWords({ text, waiting, className }: { text: string; waiting: string; className: string }) {
  const line = useRef<HTMLParagraphElement | null>(null);
  useLayoutEffect(() => { if (line.current) line.current.scrollLeft = line.current.scrollWidth; }, [text]);
  return <p ref={line} title={text || undefined} data-testid="thread-call-heard"
    className={cn("m-0 overflow-hidden whitespace-pre", text ? "italic text-muted-foreground" : "text-faint-foreground", className)}>{text || waiting}</p>;
}

/** The box is ready to type in, but never takes the focus from the talk button: the space bar goes on talking. */
const takeFreeFocus = (box: HTMLTextAreaElement | null) => { if (box && document.activeElement === document.body) box.focus(); };

/** Words that were just sent stay in the box until they stand in the chat, so they are never gone. */
function useSentWords(threadId: string, call: VoiceCall): string {
  const chat = useThreadChat();
  const inChat = chat((state) => (state.activeSessionId === threadId ? state.timeline.items.filter((item) => item.type === "user").length : 0));
  const [sent, setSent] = useState({ words: "", inChat: -1 });
  useEffect(() => { if (call.heard) setSent({ words: call.heard, inChat }); }, [call.heard, inChat]);
  return call.phase === "working" && sent.inChat === inChat ? sent.words : "";
}

/**
 * The message box during a voice call with the coding agent.
 *
 * The call runs in the agent's own terminal; the person stays in the thread.
 * What both say arrives above as messages. Around the box stands what happens
 * right now: the light of whoever speaks, a line with the agent's words or its
 * current step, and in the box the person's own words as they are taken down.
 * Typing goes on beside talking. Approvals are answered in the terminal, one
 * click away.
 *
 * `opening`: on the start page, where the box keeps the size it had before.
 */
export function ThreadCallBar({ call, agent, pane, threadId, title = "", draftKey, strip, opening = false }: ThreadCall & {
  threadId: string; title?: string; draftKey: string; strip?: ReactNode; opening?: boolean;
}) {
  const t = useT();
  const chat = useThreadChat();
  const turn = chat((state) => (state.activeSessionId === threadId ? runningTurn(state.timeline) : null));
  const [ending, setEnding] = useState(false);
  const [text, setText] = useState(() => threadDrafts.get(draftKey) ?? "");
  const box = useRef<HTMLDivElement | null>(null);
  const bars = useRef<HTMLSpanElement>(null);
  useTravel(box, threadId);
  const { phase } = call;
  const speaking = phase === "speaking";
  const spoken = useSpoken(threadId, speaking);
  const working = phase === "working" || turn !== null;
  // Its words come first; then what waits for the person, then what it works on.
  const above = spoken ? "caption" : phase === "asking" ? "approval" : working && phase !== "starting" ? "topic" : "nothing";
  // Dictation: the agent takes the words down until they are sent, and answers in writing.
  const recording = call.can_send;
  const sent = useSentWords(threadId, call);
  const dictates = recording || (!call.can_mute && (phase === "off" || phase === "working"));

  const write = (next: string) => { threadDrafts.set(draftKey, next); setText(next); };
  const act = (work: Promise<unknown>) => void work.catch((error: unknown) =>
    useEventStore.getState().pushToast("error", error instanceof Error ? error.message : String(error)));
  const end = () => {
    setEnding(true);
    act(endThreadVoice(threadId).then(() => useWorkspacePanesStore.getState().load()).finally(() => setEnding(false)));
  };
  const send = () => {
    if (recording) return act(pressThreadVoice(threadId, "send"));
    const message = text.trim();
    if (!message) return;
    write("");
    act(sayInThreadVoice(threadId, message).catch((error: unknown) => { write(message); throw error; }));
  };
  const openTerminal = () => {
    if (pane) useIdeThreadsStore.getState().openPane({ workspaceId: pane.workspace_id, name: pane.name, historyId: pane.history_id });
  };
  const says = fill(t(`ide_threads.voice.call.${phase}`), { agent });
  const words = cn("block w-full min-w-0 bg-transparent text-[15px] leading-6", opening ? "min-h-[104px] px-5 pb-2.5 pt-4" : "px-1 py-1");
  const ends = t(phase === "starting" ? "ide_threads.voice.call.cancel" : "ide_threads.voice.call.end");
  const canSend = recording || text.trim() !== "";

  const field = recording || sent
    ? <LiveWords text={call.heard || sent} waiting={says} className={words} />
    : <textarea value={text} rows={1} ref={takeFreeFocus} placeholder={phase === "asking" ? "" : says} aria-label={t("ide_threads.message_agent")} data-testid="thread-call-input"
      onChange={(event) => write(event.target.value)}
      onKeyDown={(event) => {
        if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
        event.preventDefault();
        send();
      }}
      className={cn(words, "[field-sizing:content] max-h-[min(42vh,160px)] resize-none text-foreground outline-none placeholder:truncate placeholder:text-faint-foreground")} />;
  const terminal = <Round testId="thread-call-terminal" label={t("ide_threads.voice.call.terminal")} tone={QUIET} waits={!pane} onClick={openTerminal}>
    <SquareTerminal className="h-4 w-4" aria-hidden />
  </Round>;
  const controls = <div className="flex shrink-0 items-center gap-1.5">
    {call.can_mute && <span className="call-pop"><Round testId="thread-call-mute" label={t(phase === "muted" ? "ide_threads.voice.call.unmute" : "ide_threads.voice.call.mute")}
      tone={phase === "muted" ? "bg-destructive/15 text-destructive" : QUIET} onClick={() => act(pressThreadVoice(threadId, "mute"))}>
      {phase === "muted" ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
    </Round></span>}
    {dictates && <span className="call-pop"><Round testId="thread-call-talk" label={t(recording ? "ide_threads.voice.call.send" : "ide_threads.voice.call.talk")}
      tone={phase === "off" ? SIGNAL : recording ? "bg-accent/15 text-accent" : QUIET} waits={phase === "working"}
      onClick={() => act(recording ? pressThreadVoice(threadId, "send") : startThreadVoice(threadId))}>
      <Mic className="h-4 w-4" />
    </Round></span>}
    <button type="button" data-testid="thread-call-end" aria-label={ends} title={ends} aria-disabled={ending || !pane} onClick={() => { if (pane && !ending) end(); }}
      className="inline-flex h-8 shrink-0 items-center gap-2 rounded-full bg-secondary px-3 text-sm font-medium text-foreground transition-colors hover:bg-surface-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <CallBars bars={bars} connecting={phase === "starting"} />
      <span className="hidden [@container_(min-width:420px)]:inline">{ends}</span>
    </button>
    {working && !canSend
      ? <Round testId="thread-call-stop" label={t("ide_threads.stop_agent")} tone="bg-foreground text-background" onClick={() => act(pressThreadVoice(threadId, "stop"))}>
        <Square className="h-3 w-3 fill-current" />
      </Round>
      : <Round testId="thread-call-send" label={t(recording ? "ide_threads.voice.call.send" : "ide_threads.send_message")}
        tone={canSend ? SIGNAL : "bg-secondary text-muted-foreground"} waits={!canSend} onClick={send}>
        <ArrowUp className="h-4 w-4" />
      </Round>}
  </div>;

  return <div className="selection-text-only relative mx-auto w-full max-w-[760px]" data-testid="thread-call" data-phase={phase}>
    <p role="status" className="sr-only">{says}</p>
    <div ref={box}>
      {/* Tucked behind the box like the strip below it, and out of sight while there is nothing to say. */}
      <div className={cn("call-tab", opening && "-mt-9")} data-open={above !== "nothing" || undefined}>
        <div className={cn("w-full", (above === "approval" || above === "topic") && "invisible")}><SpokenCaption text={spoken} speaking={speaking} /></div>
        {above === "approval" ? <button type="button" onClick={openTerminal} data-testid="thread-call-approve"
          className="call-status inline-flex h-6 max-w-full items-center gap-1.5 rounded-full bg-accent px-3 text-sm font-medium text-accent-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <SquareTerminal aria-hidden className="h-4 w-4 shrink-0" /><span className="truncate">{says}</span>
        </button>
          : above === "topic" && <CallTopic label={title || t("thread_turn.thinking")} hint={call.can_mute ? t("ide_threads.voice.call.more") : ""} />}
      </div>
      <div className="relative">
        <div className="relative z-10 overflow-hidden rounded-[20px] [container-type:inline-size] border border-border-strong/75 bg-card shadow-[0_12px_32px_-12px_rgb(var(--scrim-rgb)/0.55)] transition-[border-color] focus-within:border-border-strong">
          {opening ? <>{field}<div className="flex items-center justify-between gap-2 px-4 pb-3.5 pt-1">{terminal}{controls}</div></>
            : <div className="flex items-end gap-1.5 p-2">{terminal}<div className="min-w-0 flex-1">{field}</div>{controls}</div>}
        </div>
        <CallLight call={call} bars={bars} />
      </div>
      {strip}
    </div>
  </div>;
}

/** What the agent works on while the call goes on, above the box where its words stand when it speaks. */
function CallTopic({ label, hint }: { label: string; hint: string }) {
  return <div className="call-status flex max-w-full items-center gap-2 text-sm text-muted-foreground" data-testid="thread-call-topic">
    <PetMark size={20} state="working" />
    <SwapLabel text={label} live />
    {hint && <span className="shrink-0">{hint}</span>}
  </div>;
}
