import type { ReactElement, ReactNode } from "react";
import { ArrowLeftRight, MoveRight, RotateCcw } from "lucide-react";
import { contextHandoverText, isContextHandover } from "@/components/agentchat/contextHandover";
import { isModelFallback, MODEL_FALLBACK_EXHAUSTED_KIND, modelFallbackText } from "@/components/agentchat/modelFallback";
import { RUNNER_SWITCHED, type NoticeItem, type TimelineItem } from "@/components/agentchat/reduce";
import { useRunLocale } from "@/components/runs/format";
import { fill, useT } from "@/i18n";
import { nameFiles } from "@/lib/checkpointApi";
import { NetworkResumeLine } from "@/components/agentchat/NetworkResumeLine";
import { cn } from "@/lib/utils";

/** The thread moved to another model at a limit, or every model is limited: one quiet line. */
export function ModelFallbackLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const locale = useRunLocale();
  const stopped = item.kind === MODEL_FALLBACK_EXHAUSTED_KIND;
  return (
    <p
      data-testid="model-fallback-notice"
      role={stopped ? "alert" : "note"}
      className={cn("text-center text-xs", stopped ? "text-destructive" : "text-muted-foreground")}
    >
      {modelFallbackText(item, t, locale)}
    </p>
  );
}

/** Where the thread handed its conversation context over to another agent/model or fresh session. */
export function ContextHandoverLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const locale = useRunLocale();
  return (
    <div data-testid="context-handover-notice" role="note" className="flex items-center gap-3 py-1 text-xs text-muted-foreground">
      <span aria-hidden className="h-px flex-1 bg-border/80" />
      <span className="inline-flex max-w-[85%] items-center gap-1.5 rounded-full border border-border bg-secondary/40 px-3 py-1 text-center text-xs text-muted-foreground">
        <ArrowLeftRight aria-hidden className="h-3 w-3 shrink-0 text-accent" />
        <span className="truncate">{contextHandoverText(item, t, locale)}</span>
      </span>
      <span aria-hidden className="h-px flex-1 bg-border/80" />
    </div>
  );
}

/** Where `/clear` started the conversation over: the agent knows nothing from before this line. */
export function ClearedLine() {
  const t = useT();
  return <p role="note" data-testid="thread-cleared" className="text-center text-xs text-muted-foreground">{t("thread_turn.cleared")}</p>;
}

/** Where the thread went on by itself after a usage limit reset (`limit_resume.py`): nobody typed that message. */
export function ContinuedLine() {
  const t = useT();
  return <p role="note" data-testid="thread-continued" className="text-center text-xs text-muted-foreground">{t("thread_turn.limit_resume.continued")}</p>;
}

/** The new agent has no access mode like the picked one and gives more (`service.access_raised`). */
export function AccessRaisedLine() {
  const t = useT();
  return <p role="alert" data-testid="thread-access-raised" className="text-center text-xs text-destructive">{t("ide_threads.access_raised")}</p>;
}

/** The CLI does not start in the mode the person set as its default, so the thread runs in a lower one (`service.access_lowered`). */
export function AccessLoweredLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const words = { refused: String(item.data.refused ?? ""), mode: String(item.data.mode ?? "") };
  return <p role="note" data-testid="thread-access-lowered" className="text-center text-xs text-muted-foreground">{fill(t("ide_threads.access_lowered"), words)}</p>;
}

/** The `notice.kind` a move of the thread to another machine leaves (`thread_moves.py`). */
export const THREAD_MOVED_KIND = "thread_moved";

export const CHECKPOINT_REVERTED_KIND = "checkpoint_reverted";

/** Thread notices emitted while waiting for internet connectivity and upon auto-resume (`network_resume.py`). */
export const NETWORK_WAITING_KIND = "network_waiting";
export const NETWORK_RESUMED_KIND = "network_resumed";

/** The agent's own voice mode could not be started for the thread (`thread_voice.py`). */
export const VOICE_FAILED_KIND = "voice_failed";

/**
 * Drop notices that belong outside the thread transcript.
 * Queued follow-ups live exclusively in the composer's QueuedMessages tray.
 */
export function filterThreadTimelineItems(items: TimelineItem[]): TimelineItem[] {
  return items.filter((item) => !(item.type === "notice" && item.kind === "message_queued"));
}

/** The one-line rendering of a notice about the thread itself (model, context, machine, checkpoint), or null. */
export function quietNoticeLine(item: NoticeItem): ReactElement | null {
  if (isModelFallback(item)) return <ModelFallbackLine item={item} />;
  if (isContextHandover(item)) return <ContextHandoverLine item={item} />;
  if (item.kind === RUNNER_SWITCHED) return <RunnerSwitchedLine item={item} />;
  if (item.kind === "access_raised") return <AccessRaisedLine />;
  if (item.kind === "access_lowered") return <AccessLoweredLine item={item} />;
  if (item.kind === THREAD_MOVED_KIND) return <ThreadMovedLine item={item} />;
  if (item.kind === CHECKPOINT_REVERTED_KIND) return <CheckpointRevertedLine item={item} />;
  if (item.kind === NETWORK_WAITING_KIND || item.kind === NETWORK_RESUMED_KIND) {
    return <NetworkResumeLine item={item} />;
  }
  if (item.kind === VOICE_FAILED_KIND) return <VoiceFailedLine item={item} />;
  return null;
}

function VoiceFailedLine({ item }: { item: NoticeItem }) {
  const t = useT();
  return <p data-testid="thread-voice-failed" role="note" className="py-1 text-center text-xs text-muted-foreground">
    {fill(t("ide_threads.voice.failed"), { reason: item.text })}
  </p>;
}

/** Quiet divider line showing that the conversation (and optionally files) reverted to a checkpoint. */
export function CheckpointRevertedLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const restoreCode = Boolean(item.data?.restore_code);
  const count = typeof item.data?.restored_count === "number" ? item.data.restored_count : 0;
  const left = Array.isArray(item.data?.not_restored) ? item.data.not_restored.map(String) : [];
  const label = restoreCode
    ? count > 0
      ? fill(t("thread_turn.reverted_with_files"), { count: String(count) })
      : t("thread_turn.reverted_code_unchanged")
    : t("thread_turn.reverted_chat_only");
  return (
    <div data-testid="checkpoint-reverted-notice" role="note" className="flex items-center gap-3 py-1 text-xs text-muted-foreground">
      <span aria-hidden className="h-px flex-1 bg-border/80" />
      <span className="inline-flex max-w-[85%] items-center gap-1.5 rounded-full border border-border bg-secondary/40 px-3 py-1 text-center text-xs text-muted-foreground">
        <RotateCcw aria-hidden className="h-3 w-3 shrink-0 text-accent" />
        <span className={left.length ? "break-words" : "truncate"}>{label}{left.length > 0 && `. ${fill(t("ide_threads.not_restored"), { files: nameFiles(left) })}`}</span>
      </span>
      <span aria-hidden className="h-px flex-1 bg-border/80" />
    </div>
  );
}

function switchSeatLabel(runner: string, model: string): string {
  if (runner && model) return `${runner} · ${model}`;
  return model || runner;
}

/** Inline divider pill when a thread switched runner/model in place (`mid_thread_switch.py`). */
export function RunnerSwitchedLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const data = item.data ?? {};
  const fromRunner = word(data.from_runner);
  const toRunner = word(data.to_runner);
  const fromModel = word(data.from_model);
  const toModel = word(data.to_model);
  const sameRunner = Boolean(fromRunner && fromRunner === toRunner);
  const fromLabel = sameRunner && (fromModel || toModel)
    ? (fromModel || fromRunner)
    : switchSeatLabel(fromRunner, fromModel);
  const toLabel = sameRunner && (fromModel || toModel)
    ? (toModel || toRunner)
    : switchSeatLabel(toRunner, toModel);
  const label = fromLabel && toLabel
    ? fill(t("thread_turn.runner_switched"), { from: fromLabel, to: toLabel })
    : item.text;
  return (
    <div data-testid="thread-runner-switched" role="note" className="flex items-center gap-3 py-1 text-xs text-muted-foreground">
      <span aria-hidden className="h-px flex-1 bg-border/80" />
      <span className="inline-flex max-w-[85%] items-center gap-1.5 rounded-full border border-border bg-secondary/40 px-3 py-1 text-center text-xs text-muted-foreground">
        <ArrowLeftRight aria-hidden className="h-3 w-3 shrink-0 text-accent" />
        <span className="truncate">{label}</span>
      </span>
      <span aria-hidden className="h-px flex-1 bg-border/80" />
    </div>
  );
}

const word = (value: unknown): string => (typeof value === "string" ? value : "");

/** The words for a `thread_moved` notice; the backend's English `text` only when the data is unknown. */
export function threadMovedText(item: NoticeItem, t: (key: string) => string): string {
  const base = "thread_turn.thread_moved";
  const data = item.data ?? {};
  const phase = word(data.phase);
  const place = (kind: string, name: string): string => {
    if (name) return name;
    if (kind === "here") return t(`${base}.here`);
    if (kind === "cloud") return t(`${base}.cloud`);
    return t(`${base}.computer`);
  };
  if (phase === "dropped") return t(`${base}.dropped`);
  if (phase === "carry_failed") {
    return fill(t(`${base}.carry_failed`), { where: place(word(data.from_kind), word(data.from_name)) });
  }
  const conversation = word(data.conversation);
  if (phase !== "moved" || !["kept", "fresh", "teleport"].includes(conversation)) return item.text;
  if (conversation === "teleport") return t(`${base}.teleport`);
  return fill(t(`${base}.${conversation}`), { where: place(word(data.to_kind), word(data.to_name)) });
}

/** Where the thread moved to another machine, and what became of its agent's conversation. */
export function ThreadMovedLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const failed = word(item.data?.phase) === "carry_failed" || word(item.data?.phase) === "dropped";
  return (
    <div data-testid="thread-moved-notice" role="note" className="flex items-center gap-3 py-1 text-xs text-muted-foreground">
      <span aria-hidden className="h-px flex-1 bg-border/80" />
      {/* Wraps instead of truncating: the second sentence says what became of the conversation. */}
      <span className="min-w-0 max-w-[85%] text-balance rounded-2xl border border-border bg-secondary/40 px-3 py-1 text-center text-xs text-muted-foreground">
        <MoveRight aria-hidden className={cn("me-1.5 inline h-3 w-3 align-[-2px]", failed ? "text-warning" : "text-accent")} />
        {threadMovedText(item, t)}
      </span>
      <span aria-hidden className="h-px flex-1 bg-border/80" />
    </div>
  );
}

/** The wait a running turn is in now (it stands where the working line does), and its outages once the turn is over. */
export function networkWorkLog(running: boolean, network: NoticeItem[] = [], extras: { key: string; node: ReactNode }[] = []) {
  const last = network.at(-1);
  return {
    offline: running && last?.kind === NETWORK_WAITING_KIND ? last : null,
    extraRows: running ? extras : [...extras, ...network.map((notice) => ({
      key: notice.id, node: <NetworkResumeLine item={notice} />,
    }))],
  };
}
