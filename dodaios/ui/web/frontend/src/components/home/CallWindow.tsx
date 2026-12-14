import { Suspense, lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Loader2,
  Mic,
  MicOff,
  Phone,
  Search,
  Settings2,
  SlidersHorizontal,
  Terminal,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";

import { useVoiceCall } from "@/components/agentic/useVoiceCall";
import { CallActivityPanel } from "@/components/home/CallActivityPanel";
import { useSpokenCursor } from "@/components/home/useSpokenCursor";
import { ScrollArea } from "@/components/ui/scroll-area";
import { scrollViewportOf, useStickToBottom } from "@/hooks/useStickToBottom";
import { fill, useT } from "@/i18n";
import { resolveAgentChatApproval } from "@/lib/agentChatApi";
import { requestApiKeysTab } from "@/lib/apiKeysTab";
import type { TranscriptLine } from "@/lib/homeTranscript";
import { cn } from "@/lib/utils";
import {
  deriveVoiceCallActivity,
  type VoiceActivityPhase,
} from "@/lib/voiceCallActivity";
import { useEventStore, type VoiceState } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { useCallMute } from "./useCallMute";
import { useCallSpeaker } from "./useCallSpeaker";
import "./callWindow.css";

const PHASE_LABEL_KEY: Record<VoiceActivityPhase, string> = {
  connecting: "home.call.activity.phase_connecting",
  listening: "home.call.activity.phase_listening",
  thinking: "home.call.activity.phase_thinking",
  searching: "home.call.activity.phase_searching",
  running_command: "home.call.activity.phase_running_command",
  working: "home.call.activity.phase_working",
  speaking: "home.call.activity.phase_speaking",
  paused: "home.call.activity.phase_paused",
  muted: "home.call.activity.phase_muted",
  error: "home.call.activity.phase_error",
  ended: "home.call.activity.phase_ended",
};

function statusBadgeTone(phase: VoiceActivityPhase): string {
  switch (phase) {
    case "running_command":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-300";
    case "searching":
    case "thinking":
    case "working":
      return "bg-accent/15 text-accent";
    case "speaking":
      return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400";
    case "listening":
      return "bg-secondary/80 text-foreground-secondary";
    case "muted":
    case "error":
      return "bg-destructive/15 text-destructive";
    case "connecting":
    case "paused":
    case "ended":
      return "bg-secondary/70 text-muted-foreground";
  }
}

function PhaseBadgeMark({ phase }: { phase: VoiceActivityPhase }) {
  switch (phase) {
    case "running_command":
      return <Terminal className="h-3 w-3 shrink-0" aria-hidden />;
    case "searching":
      return <Search className="h-3 w-3 shrink-0" aria-hidden />;
    case "working":
      return <Loader2 className="h-3 w-3 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />;
    case "thinking":
    case "connecting":
      return <span className="call-status-dot call-status-dot-pulse" aria-hidden />;
    case "listening":
    case "speaking":
      return <span className="call-status-dot" aria-hidden />;
    case "muted":
      return <MicOff className="h-3 w-3 shrink-0" aria-hidden />;
    case "error":
      return <AlertCircle className="h-3 w-3 shrink-0" aria-hidden />;
    default:
      return null;
  }
}

const WINDOW =
  "call-window pointer-events-auto mb-2.5 flex flex-col overflow-hidden rounded-[16px] bg-card";

const PILL_ICON_BUTTON =
  "inline-flex h-6 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-surface-raised/90 hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** How long the window stays after a call ends, for a reason that arrives a moment later. */
const END_LINGER_MS = 900;
/** How long a failed call's note stays when nobody closes it. */
const PROBLEM_TTL_MS = 2 * 60_000;
/** How long an urgent ring waits for an answer before the card goes by itself. */
const RING_TTL_MS = 5 * 60_000;

// The voice list behind the settings button: not needed for first paint.
const CallVoicePicker = lazy(() => import("@/components/home/CallVoicePicker"));

/** Format elapsed seconds as compact `M:SS` (e.g. `0:35`, `12:04`). */
export function formatCallElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(total / 60);
  const secs = String(total % 60).padStart(2, "0");
  return `${mins}:${secs}`;
}

export interface FocusedTurnItem {
  estimatedSpokenChars?: number;
  id: string;
  text: string;
  live: boolean;
  playbackEligible: boolean;
}

export interface FocusedTurn {
  speaker: "user" | "assistant";
  items: FocusedTurnItem[];
}

/**
 * Derive the currently focused speaker and their active turn's paragraphs.
 * Consecutive paragraphs from the same speaker stay visible together while
 * they talk; switching speakers cleanly replaces the body with the new speaker.
 */
export function selectFocusedTurn({
  lines,
  liveLine,
  liveAnswer,
  liveAnswerSpokenChars,
  liveAnswerLineId,
  active,
}: {
  lines: readonly TranscriptLine[];
  liveLine: string;
  liveAnswer: string;
  liveAnswerSpokenChars?: number | null;
  liveAnswerLineId?: string;
  active: boolean;
}): FocusedTurn {
  const trailing = (who: "user" | "assistant"): TranscriptLine[] => {
    const out: TranscriptLine[] = [];
    for (let i = lines.length - 1; i >= 0; i--) {
      if (lines[i].who !== who) break;
      out.push(lines[i]);
    }
    return out.reverse();
  };

  if (liveLine) {
    const prior = trailing("user").map((entry) => ({
      id: entry.id,
      text: entry.text,
      live: false,
      playbackEligible: false,
    }));
    return {
      speaker: "user",
      items: [...prior, { id: "__live-user__", text: liveLine, live: true, playbackEligible: false }],
    };
  }

  if (liveAnswer) {
    const prior = trailing("assistant").map((entry) => ({
      id: entry.id,
      text: entry.text,
      live: false,
      playbackEligible: false,
    }));
    return {
      speaker: "assistant",
      items: [
        ...prior,
        {
          id: liveAnswerLineId || "__live-assistant__",
          text: liveAnswer,
          live: true,
          ...(typeof liveAnswerSpokenChars === "number" ? { estimatedSpokenChars: liveAnswerSpokenChars } : {}),
          playbackEligible: active,
        },
      ],
    };
  }

  const last = lines[lines.length - 1];
  if (last) {
    const speaker = last.who === "user" ? "user" : "assistant";
    const group = trailing(speaker);
    return {
      speaker,
      items: group.map((entry, idx) => ({
        id: entry.id,
        text: entry.text,
        live: false,
        ...(entry.who === "assistant" && entry.estimatedSpokenChars !== undefined
          ? { estimatedSpokenChars: entry.estimatedSpokenChars } : {}),
        playbackEligible: active && speaker === "assistant" && idx === group.length - 1,
      })),
    };
  }

  return { speaker: "assistant", items: [] };
}

/**
 * One paragraph inside the docked call card's live transcript.
 * Assistant turns highlight word-by-word via `useSpokenCursor` when the player
 * reports word boundaries: already-spoken words shine in crisp foreground ink
 * while upcoming words stay gently dimmed.
 */
function FocusedTranscriptLine({
  who,
  speaker,
  item,
}: {
  who: string;
  speaker: "user" | "assistant";
  item: FocusedTurnItem;
}) {
  const isUser = speaker === "user";
  const spoken = useSpokenCursor(item.text, !isUser && item.playbackEligible, item.id) ?? item.estimatedSpokenChars ?? null;
  const reading = !isUser && spoken !== null;

  return (
    <p
      data-testid={item.live ? (isUser ? "transcript-live" : "transcript-live-answer") : "transcript-line"}
      data-who={speaker}
      className={cn(
        "m-0 whitespace-pre-wrap text-[15px] leading-[1.65] [overflow-wrap:anywhere]",
        reading ? "text-foreground" : item.live ? "text-foreground/85" : "text-foreground",
      )}
    >
      <span className="mr-2 font-medium text-muted-foreground">{who}:</span>
      {reading ? (
        <>
          <span className="text-foreground" data-testid="spoken-part">
            {item.text.slice(0, spoken)}
          </span>
          {spoken < item.text.length && (
            <span data-spoken-caret="true" className="inline-block h-[1em] w-0 align-baseline" aria-hidden />
          )}
          <span className="text-muted-foreground/55 transition-colors duration-150" data-testid="unspoken-part">
            {item.text.slice(spoken)}
          </span>
        </>
      ) : (
        item.text
      )}
      {item.live && !reading && (
        <span
          className="call-accent-ink ml-1 inline-block h-[0.95em] w-0.5 translate-y-0.5 animate-pulse bg-current motion-reduce:animate-none"
          aria-hidden
        />
      )}
    </p>
  );
}

/**
 * The docked voice call card, sitting cleanly in-flow above the composer.
 *
 * It never overlaps the conversation scroll area above it: the chat timeline
 * shrinks to make room while the call runs, and the card docks cleanly right
 * above the composer without any background glow.
 *
 * The header tracks the active speaker (`You` or the assistant) alongside the
 * elapsed timer and compact controls (mic mute, speaker mute, voice picker,
 * and End). The body focuses cleanly on the current speaker's live turn with
 * word-by-word karaoke highlighting. After hang-up, the conversation receives
 * the post-call summary recap card (`CallRecap`) with full transcript access.
 */
export function CallWindow() {
  const t = useT();
  const assistantName = useEventStore((s) => s.assistantName);
  const voiceState = (useEventStore((s) => s.voiceState) ?? "idle") as VoiceState;
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const pushToast = useEventStore((s) => s.pushToast);
  const transcription = useEventStore((s) => s.transcription);
  const transcriptionFinal = useEventStore((s) => s.transcriptionFinal);
  const transcript = useHomeStore((s) => s.transcript);
  const liveReply = useHomeStore((s) => s.liveReply);
  const liveReplySpokenChars = useHomeStore((s) => s.liveReplySpokenChars);
  const liveReplyLineId = useHomeStore((s) => s.liveReplyLineId);
  const callStartedMs = useHomeStore((s) => s.callStartedMs);
  const pending = useHomeStore((s) => s.callPending);
  const problem = useHomeStore((s) => s.callProblem);
  const notice = useHomeStore((s) => s.callNotice);
  const callActivity = useHomeStore((s) => s.callActivity);
  const setCallProblem = useHomeStore((s) => s.setCallProblem);
  const ringing = useHomeStore((s) => s.ringing);
  const setRinging = useHomeStore((s) => s.setRinging);
  const { active, busy, connecting, toggleCall } = useVoiceCall();
  const [voicePanel, setVoicePanel] = useState(false);
  const [activityExpanded, setActivityExpanded] = useState(false);
  const live = active || connecting;
  const { muted, toggleMute } = useCallMute(live);
  const { muted: speakerMuted, toggleSpeaker } = useCallSpeaker(live);

  // Elapsed timer anchored to the backend's call start once connected, with a
  // local fallback so isolated renders still tick cleanly. Hidden while connecting.
  const fallbackStartRef = useRef<number | null>(null);
  if (active && fallbackStartRef.current === null) {
    fallbackStartRef.current = Date.now();
  } else if (!active) {
    fallbackStartRef.current = null;
  }
  const effectiveStart = active ? (callStartedMs ?? fallbackStartRef.current) : null;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, effectiveStart]);

  // Keep the card mounted briefly after hang-up so a late failure reason lands
  // in the same card instead of flashing a second one.
  const wasLive = useRef(false);
  const endedAt = useRef(0);
  if (wasLive.current && !live) endedAt.current = Date.now();
  wasLive.current = live;
  const ending = !live && endedAt.current > 0 && Date.now() - endedAt.current < END_LINGER_MS;
  const [, redraw] = useState(0);
  useEffect(() => {
    if (live || !endedAt.current) return;
    const timer = window.setTimeout(() => redraw((n) => n + 1), END_LINGER_MS + 30);
    return () => window.clearTimeout(timer);
  }, [live]);

  // A failure note nobody closed dismisses itself.
  const problemAt = problem?.at ?? 0;
  useEffect(() => {
    if (!problemAt || live) return;
    const timer = window.setTimeout(
      () => setCallProblem(null),
      Math.max(0, problemAt + PROBLEM_TTL_MS - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [live, problemAt, setCallProblem]);

  // An urgent ring nobody answered dismisses itself.
  useEffect(() => {
    if (!ringing) return;
    const timer = window.setTimeout(() => setRinging(null), RING_TTL_MS);
    return () => window.clearTimeout(timer);
  }, [ringing, setRinging]);

  useEffect(() => {
    if (live) setVoicePanel(false);
    if (!live && !pending) setActivityExpanded(false);
  }, [live, pending]);

  // Spoken words only; tool steps remain in the main conversation timeline.
  const lines = useMemo(
    () => transcript.filter((line) => line.who !== "steps" && line.text.trim()),
    [transcript],
  );
  const liveLine = transcription && !transcriptionFinal ? transcription : "";
  const lastLine = lines[lines.length - 1];
  const liveAnswer =
    liveReply && !(lastLine?.who === "assistant" && lastLine.text.startsWith(liveReply)) ? liveReply : "";

  const focused = useMemo(
    () =>
      selectFocusedTurn({
        lines,
        liveLine,
        liveAnswer,
        liveAnswerSpokenChars: liveReplySpokenChars,
        liveAnswerLineId: liveReplyLineId,
        active,
      }),
    [lines, liveLine, liveAnswer, liveReplySpokenChars, liveReplyLineId, active],
  );
  const hasWords = focused.items.length > 0;

  const { rootRef, contentRef, follow } = useStickToBottom();
  const scrollRootRef = useRef<HTMLElement | null>(null);
  const readingManualScrollRef = useRef(false);
  const attachScrollRoot = useCallback(
    (node: HTMLElement | null) => {
      scrollRootRef.current = node;
      rootRef(node);
    },
    [rootRef],
  );
  const activeTurnKey = `${focused.speaker}:${focused.items[focused.items.length - 1]?.id ?? ""}`;
  useEffect(() => {
    readingManualScrollRef.current = false;
  }, [activeTurnKey]);
  useLayoutEffect(() => {
    const root = scrollRootRef.current;
    const caret = root?.querySelector("[data-spoken-caret='true']") as HTMLElement | null;
    if (caret && root) {
      if (readingManualScrollRef.current) return;
      const viewport = scrollViewportOf(root);
      if (viewport && viewport.scrollHeight > viewport.clientHeight + 2) {
        const vpRect = viewport.getBoundingClientRect();
        const caretRect = caret.getBoundingClientRect();
        const relTop = caretRect.top - vpRect.top;
        const relBottom = caretRect.bottom - vpRect.top;
        const topMargin = 24;
        const bottomMargin = Math.min(48, viewport.clientHeight * 0.35);
        if (relTop < topMargin || relBottom > viewport.clientHeight - bottomMargin) {
          const targetTop = viewport.scrollTop + relTop - viewport.clientHeight * 0.38;
          viewport.scrollTop = Math.max(0, Math.min(viewport.scrollHeight - viewport.clientHeight, targetTop));
        }
        return;
      }
    }
    follow();
  }, [follow, focused]);

  const name = assistantName || t("agentic_grid.voice_bubble.assistant_fallback");
  const label = fill(t("home.call.label"), { name });
  const openSettings = () => {
    requestApiKeysTab("voice");
    setActiveSection("apikeys");
  };

  if (ringing && !live && !pending) {
    const answer = (decision: "allow" | "deny") => {
      setRinging(null);
      void resolveAgentChatApproval(ringing.sessionId, ringing.refId, decision).catch(
        () => pushToast("error", t("notify.save_failed")),
      );
    };
    return (
      <section
        data-testid="call-window"
        data-state="ringing"
        role="alertdialog"
        aria-label={t("notify.urgent_ring_title")}
        className={WINDOW}
      >
        <div className="relative flex min-h-0 flex-1 flex-col items-center justify-center gap-2.5 px-6 py-5 text-center">
          <Phone className="call-accent-ink h-6 w-6 animate-pulse" aria-hidden />
          <p className="text-sm font-semibold text-foreground-strong">
            {ringing.agent ? `${ringing.agent}: ` : ""}
            {t("notify.urgent_ring_title")}
          </p>
          <p className="max-w-[28rem] text-sm text-foreground-secondary [overflow-wrap:anywhere]" data-testid="call-ring-summary">
            {ringing.summary}
          </p>
        </div>
        <footer className="relative flex items-center justify-center gap-2.5 pb-4 pt-1">
          {ringing.kind === "approval" && (
            <>
              <button
                type="button"
                onClick={() => answer("allow")}
                data-testid="call-ring-allow"
                className="inline-flex h-8 items-center rounded-full bg-foreground px-3.5 text-xs font-medium text-background transition-colors hover:bg-foreground/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {t("notify.urgent_ring_allow")}
              </button>
              <button
                type="button"
                onClick={() => answer("deny")}
                data-testid="call-ring-deny"
                className="inline-flex h-8 items-center rounded-full bg-secondary px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {t("notify.urgent_ring_deny")}
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => {
              setRinging(null);
              setActiveSection("chats");
            }}
            data-testid="call-ring-open"
            className="inline-flex h-8 items-center rounded-full bg-secondary px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("notify.urgent_ring_open")}
          </button>
          <button
            type="button"
            onClick={() => setRinging(null)}
            data-testid="call-ring-later"
            className="inline-flex h-8 items-center rounded-full px-3.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("notify.urgent_ring_later")}
          </button>
        </footer>
      </section>
    );
  }

  if (!live && !pending && !problem && !ending) return null;
  if (!live && !pending && problem) {
    endedAt.current = 0;
    return (
      <section data-testid="call-window" data-state="failed" role="region" aria-label={label} className={WINDOW}>
        <div className="relative flex min-h-0 flex-1 flex-col items-center justify-center gap-2.5 px-6 py-5 text-center" role="alert">
          <span className="flex h-9 w-9 items-center justify-center rounded-full bg-destructive/15 text-destructive">
            <AlertCircle className="h-4.5 w-4.5" aria-hidden />
          </span>
          <p className="text-sm font-semibold text-foreground-strong">{t("home.call.failed")}</p>
          <p className="max-w-[28rem] text-sm text-foreground-secondary [overflow-wrap:anywhere]" data-testid="call-problem">
            {problem.message || t("home.call.failed_unknown")}
          </p>
        </div>
        <footer className="relative flex items-center justify-center gap-2.5 pb-4 pt-1">
          <button
            type="button"
            onClick={openSettings}
            data-testid="call-settings"
            className="inline-flex h-8 items-center gap-1.5 rounded-full bg-foreground px-3.5 text-xs font-medium text-background transition-colors hover:bg-foreground/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Settings2 className="h-3.5 w-3.5" aria-hidden />
            {t("home.call.settings")}
          </button>
          <button
            type="button"
            onClick={() => setCallProblem(null)}
            data-testid="call-close"
            className="inline-flex h-8 items-center rounded-full bg-secondary px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("common.close")}
          </button>
        </footer>
      </section>
    );
  }

  const shown: VoiceState = live ? voiceState : pending ? "connecting" : "idle";
  const ended = !live && !pending;
  const derived = deriveVoiceCallActivity({
    voiceState: shown,
    activity: callActivity,
    live,
    pending,
    ended,
    muted,
  });
  const status = t(PHASE_LABEL_KEY[derived.phase]);
  const elapsedSeconds = effectiveStart ? (now - effectiveStart) / 1000 : 0;
  const assistantWorkingPhase =
    derived.phase === "thinking" ||
    derived.phase === "searching" ||
    derived.phase === "running_command" ||
    derived.phase === "working" ||
    derived.phase === "speaking" ||
    derived.phase === "connecting";
  const headerSpeaker = assistantWorkingPhase ? "assistant" : focused.speaker;
  const showTimer = active && !ended;
  const speakerLabel = focused.speaker === "user" ? t("home.transcript_you") : name;
  const barsActive = !ended && assistantWorkingPhase;
  const showMutedBesidePhase = muted && live && derived.phase !== "muted";
  const speakerMuteTitle = (
    speakerMuted ? t("agentic_grid.voice_bubble.unmute") : t("agentic_grid.voice_bubble.mute")
  ).replace("{0}", name);

  return (
    <section
      data-testid="call-window"
      data-state={ended ? "ended" : shown}
      data-activity-phase={derived.phase}
      data-activity-expanded={activityExpanded && !voicePanel ? "true" : undefined}
      data-speaker={headerSpeaker}
      role="region"
      aria-label={label}
      className={WINDOW}
    >
      <header className="relative flex items-center justify-between gap-3 px-4 pb-1.5 pt-3">
        <div className="flex min-w-0 items-center gap-2">
          {headerSpeaker === "user" ? (
            <Mic
              className={cn(
                "h-3.5 w-3.5 shrink-0",
                !ended && !muted ? "call-accent-ink" : "text-muted-foreground",
              )}
              aria-hidden
            />
          ) : (
            <span className="call-speaker-bars shrink-0" data-active={barsActive ? "true" : "false"} aria-hidden>
              <span />
              <span />
              <span />
            </span>
          )}
          <span className="truncate text-[13px] font-semibold tracking-[-0.01em] text-foreground-strong" data-testid="call-speaker-name">
            {headerSpeaker === "user" ? t("home.transcript_you") : name}
          </span>
          {showTimer && (
            <span className="shrink-0 text-[11px] font-medium tabular-nums text-muted-foreground/80" data-testid="call-timer">
              {formatCallElapsed(elapsedSeconds)}
            </span>
          )}
          <span
            data-testid="call-status"
            data-phase={derived.phase}
            aria-live="polite"
            className={cn(
              "inline-flex max-w-[14rem] shrink-0 items-center gap-1.5 truncate rounded-full px-2 py-0.5 text-[11px] font-medium",
              statusBadgeTone(derived.phase),
            )}
          >
            <PhaseBadgeMark phase={derived.phase} />
            <span className="truncate">{status}</span>
          </span>
          {showMutedBesidePhase && (
            <span
              data-testid="call-muted-pill"
              className="inline-flex shrink-0 items-center gap-1 rounded-full bg-destructive/15 px-2 py-0.5 text-[11px] font-medium text-destructive"
            >
              <MicOff className="h-3 w-3 shrink-0" aria-hidden />
              <span>{t("home.call.muted")}</span>
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <div className="inline-flex h-7 items-center gap-0.5 rounded-full border border-border/70 bg-secondary/50 p-0.5">
            <button
              type="button"
              onClick={toggleMute}
              disabled={!live}
              aria-pressed={muted}
              data-testid="call-mute"
              aria-label={muted ? t("home.call.unmute") : t("home.call.mute")}
              title={muted ? t("home.call.unmute") : t("home.call.mute")}
              className={cn(
                PILL_ICON_BUTTON,
                muted && "bg-destructive/15 text-destructive hover:bg-destructive/25 hover:text-destructive",
              )}
            >
              {muted ? <MicOff className="h-3.5 w-3.5" aria-hidden /> : <Mic className="h-3.5 w-3.5" aria-hidden />}
            </button>

            <button
              type="button"
              onClick={toggleSpeaker}
              disabled={!live}
              aria-pressed={speakerMuted}
              data-testid="call-speaker"
              aria-label={speakerMuteTitle}
              title={speakerMuteTitle}
              className={cn(
                PILL_ICON_BUTTON,
                speakerMuted && "bg-destructive/15 text-destructive hover:bg-destructive/25 hover:text-destructive",
              )}
            >
              {speakerMuted ? <VolumeX className="h-3.5 w-3.5" aria-hidden /> : <Volume2 className="h-3.5 w-3.5" aria-hidden />}
            </button>

            <button
              type="button"
              onClick={() => setVoicePanel((open) => !open)}
              data-testid="call-settings"
              aria-label={t("voice_call.voice_title")}
              title={t("voice_call.voice_title")}
              aria-pressed={voicePanel}
              className={cn(
                PILL_ICON_BUTTON,
                voicePanel && "bg-surface-raised text-foreground",
              )}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden />
            </button>
          </div>

          <button
            type="button"
            onClick={() => void toggleCall()}
            disabled={busy || !active}
            data-testid="call-hang-up"
            aria-label={t("agentic_grid.voice_bubble.hang_up_title")}
            title={t("agentic_grid.voice_bubble.hang_up_title")}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-full bg-destructive/15 px-3 text-xs font-medium text-destructive transition-colors hover:bg-destructive/25 disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="h-3.5 w-3.5" aria-hidden />
            <span>{t("home.bar_end")}</span>
          </button>
        </div>
      </header>

      {notice?.message && (
        <div
          className="relative px-5 py-1 text-xs text-foreground-secondary [overflow-wrap:anywhere]"
          data-testid="call-notice"
          role="status"
        >
          {notice.message}
        </div>
      )}

      {!voicePanel && (
        <CallActivityPanel
          activity={callActivity}
          derived={derived}
          expanded={activityExpanded}
          onExpandedChange={setActivityExpanded}
        />
      )}

      {voicePanel ? (
        <Suspense fallback={<div className="relative min-h-0 flex-1" />}>
          <CallVoicePicker onClose={() => setVoicePanel(false)} />
        </Suspense>
      ) : hasWords ? (
        <ScrollArea
          ref={attachScrollRoot}
          onWheel={() => {
            readingManualScrollRef.current = true;
          }}
          onPointerDown={() => {
            readingManualScrollRef.current = true;
          }}
          className="call-transcript-scroll relative min-h-0 flex-1"
          data-testid="call-transcript"
        >
          <div ref={contentRef} className="flex flex-col gap-3 px-5 pb-4 pt-2.5" aria-live="polite">
            {focused.items.map((item) => (
              <FocusedTranscriptLine
                key={item.id}
                who={speakerLabel}
                speaker={focused.speaker}
                item={item}
              />
            ))}
          </div>
        </ScrollArea>
      ) : (
        <div className="relative flex min-h-0 flex-1 items-start px-5 pb-4 pt-2.5" data-testid="call-waiting">
          <p className="m-0 text-[15px] leading-[1.65] text-muted-foreground">{status}</p>
        </div>
      )}
    </section>
  );
}
