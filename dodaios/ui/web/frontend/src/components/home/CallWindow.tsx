import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Mic, MicOff, Phone, Settings2, SlidersHorizontal, Volume2, VolumeX, X } from "lucide-react";

import { useVoiceCall } from "@/components/agentic/useVoiceCall";
import { fill, useT } from "@/i18n";
import { resolveAgentChatApproval } from "@/lib/agentChatApi";
import { requestApiKeysTab } from "@/lib/apiKeysTab";
import type { TranscriptLine } from "@/lib/homeTranscript";
import { cn } from "@/lib/utils";
import { useCallView } from "@/store/callView";
import { useEventStore, type VoiceState } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { CallConversation } from "./CallConversation.tsx";
import { CallOrbStage } from "./CallOrbStage";
import { CallRim, callRimMode } from "./CallRim";
import { selectCallConversation } from "./callConversationItems";
import { useCallMute } from "./useCallMute";
import { useCallSpeaker } from "./useCallSpeaker";
import "./callWindow.css";

const STATUS_KEY: Record<VoiceState, string> = {
  idle: "agentic_grid.voice_bubble.ready",
  connecting: "voice_state.connecting",
  listening: "agentic_grid.voice_bubble.listening",
  thinking: "agentic_grid.voice_bubble.thinking",
  speaking: "agentic_grid.voice_bubble.speaking",
  paused: "agentic_grid.voice_bubble.paused",
  error: "agentic_grid.voice_bubble.error",
};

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

const NO_LINES: readonly TranscriptLine[] = [];

// The voice list behind the settings button: not needed for first paint.
const CallVoicePicker = lazy(() => import("@/components/home/CallVoicePicker"));

/** Format elapsed seconds as compact `M:SS` (e.g. `0:35`, `12:04`). */
export function formatCallElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(total / 60);
  const secs = String(total % 60).padStart(2, "0");
  return `${mins}:${secs}`;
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
 * and End). The body is the conversation of the call (`CallConversation`):
 * what was said by whom, and between the sentences what the assistant did,
 * thinking and tool calls included, with word-by-word karaoke highlighting on
 * the answer being read. The card keeps its size; older lines leave through
 * the top edge and scrolling brings them back. The rim says what the call is
 * doing (`CallRim`): a meter of the person's voice while it listens, a light
 * running round the card while the assistant works, a breath while it
 * answers, a red line while the microphone is off. After hang-up, the
 * conversation receives the post-call summary recap card (`CallRecap`) with
 * full transcript access.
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
  const setCallProblem = useHomeStore((s) => s.setCallProblem);
  const ringing = useHomeStore((s) => s.ringing);
  const setRinging = useHomeStore((s) => s.setRinging);
  const { active, busy, connecting, toggleCall } = useVoiceCall();
  const orbOnly = useCallView((s) => s.orbOnly);
  const [voicePanel, setVoicePanel] = useState(false);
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
  }, [live]);

  // Everything of THIS call: the words, and the steps of each turn between
  // them. The transcript also holds what was said and typed before the call
  // (a call continues the chat on screen and starts with its lines), and the
  // chat above already shows that. Before the call has connected nothing was
  // said in it; a call whose start this window missed shows what it has.
  const lines = useMemo(() => {
    if (callStartedMs === null) return active ? transcript : NO_LINES;
    return transcript.filter((line) => line.ts >= callStartedMs);
  }, [transcript, callStartedMs, active]);
  const liveLine = transcription && !transcriptionFinal ? transcription : "";
  let lastSaid: (typeof lines)[number] | undefined;
  for (let i = lines.length - 1; i >= 0 && !lastSaid; i--) {
    if (lines[i].who !== "steps" && lines[i].text.trim()) lastSaid = lines[i];
  }
  const liveAnswer =
    liveReply && !(lastSaid?.who === "assistant" && lastSaid.text.startsWith(liveReply)) ? liveReply : "";
  const thinking = live && voiceState === "thinking";

  const items = useMemo(
    () =>
      selectCallConversation({
        lines,
        liveLine,
        liveAnswer,
        liveAnswerSpokenChars: liveReplySpokenChars,
        liveAnswerLineId: liveReplyLineId,
        active,
        thinking,
      }),
    [lines, liveLine, liveAnswer, liveReplySpokenChars, liveReplyLineId, active, thinking],
  );
  const hasWords = items.length > 0;
  // Who spoke last: the newest line of the conversation.
  let lastSpeaker: "user" | "assistant" = "assistant";
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i];
    if (item.kind === "text") {
      lastSpeaker = item.speaker;
      break;
    }
  }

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
  const status = ended
    ? t("home.call.ended")
    : muted && live
      ? t("home.call.muted")
      : t(STATUS_KEY[shown] ?? STATUS_KEY.idle);
  if (orbOnly && (live || pending)) {
    return (
      <CallOrbStage
        state={shown}
        status={status}
        label={label}
        active={active}
        busy={busy}
        muted={muted}
        live={live}
        onHangUp={() => void toggleCall()}
        onToggleMute={toggleMute}
      />
    );
  }
  const elapsedSeconds = effectiveStart ? (now - effectiveStart) / 1000 : 0;
  const headerSpeaker = shown === "thinking" || shown === "speaking" ? "assistant" : lastSpeaker;
  const showTimer = active && !ended;
  const barsActive = !ended && (shown === "speaking" || shown === "thinking" || shown === "connecting");
  const showStatusBadge = ended || (muted && live);
  const speakerMuteTitle = (
    speakerMuted ? t("agentic_grid.voice_bubble.unmute") : t("agentic_grid.voice_bubble.mute")
  ).replace("{0}", name);

  return (
    <section
      data-testid="call-window"
      data-state={ended ? "ended" : shown}
      data-speaker={headerSpeaker}
      role="region"
      aria-label={label}
      className={WINDOW}
    >
      <CallRim mode={ended ? "off" : callRimMode(shown, muted)} />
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
            aria-live="polite"
            className={cn(
              showStatusBadge
                ? cn(
                    "truncate rounded-full px-2 py-0.5 text-[11px] font-medium",
                    muted && live
                      ? "bg-destructive/15 text-destructive"
                      : "bg-secondary/70 text-muted-foreground",
                  )
                : "sr-only",
            )}
          >
            {status}
          </span>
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
            disabled={busy || !live}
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

      {voicePanel ? (
        <Suspense fallback={<div className="relative min-h-0 flex-1" />}>
          <CallVoicePicker onClose={() => setVoicePanel(false)} />
        </Suspense>
      ) : hasWords ? (
        <CallConversation items={items} you={t("home.transcript_you")} name={name} />
      ) : (
        <div className="relative flex min-h-0 flex-1 items-start px-5 pb-4 pt-2.5" data-testid="call-waiting">
          <p className="m-0 text-[15px] leading-[1.65] text-muted-foreground">{status}</p>
        </div>
      )}
    </section>
  );
}
