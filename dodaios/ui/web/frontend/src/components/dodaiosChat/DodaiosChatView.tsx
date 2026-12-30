import { ImageEditContext } from "@/components/agentchat/MediaPreview";
import { visibleChatItems } from "@/store/chatHistory";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useAgentChat, useAgentChatApi } from "@/components/agentchat/AgentChatStoreContext";
import { PictureLayoutContext } from "@/components/agentchat/MediaPreview";
import { PairConversationBoundary } from "@/components/agentchat/PairConversation";
import { withoutAnsweredResults } from "@/components/agentchat/agentResults";
import { withoutBackgroundNotices } from "@/components/agentchat/backgroundNotices";
import { chronological, typingRow, type ChatRow } from "@/components/agentchat/chronology";
import { withOutbox } from "@/components/agentchat/outbox";
import {
  runningTurn,
  sideThreadOf,
  waitsInBackground,
  type TurnBlock,
  type TurnItem,
  type WaitingAgent,
} from "@/components/agentchat/reduce";
import { useSideThreadsLive } from "@/components/agentchat/useSideThreadsLive";
import { failedAnswer } from "@/components/home/conversationHistory";
import { Greeting } from "@/components/home/Greeting";
import { VoiceThreadStage } from "@/components/home/VoiceThreadStage";
import { useTranscriptView } from "@/components/society/chat/useTranscriptView";
import { ScrollArea } from "@/components/ui/scroll-area";
import { ScrollToEndButton } from "@/components/ui/scroll-to-end-button";
import { useChatScrollFollow } from "@/hooks/useChatScrollFollow";
import { useHistoryRows } from "@/hooks/useHistoryRows";
import { useHistoryPolling } from "@/hooks/useHistoryPolling";
import { revealChatMessage } from "@/lib/revealChatMessage";
import type { ApprovalDecision, ApprovalRuleChoice, PlanReviewPayload } from "@/lib/agentChatApi";
import { readLeadSessionId } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

import "./DodaiosChat.css";
import { ConnectAiNotice, useFirstSeat } from "./ConnectAiNotice";
import { DodaiosComposer } from "./DodaiosComposer";
import { FirstTaskCard } from "./FirstTaskCard";
import {
  DodaiosMessageActionsProvider,
  loadStoredReactions,
  saveStoredReactions,
  type ReactionMap,
  type ReplyReference,
} from "./DodaiosMessageActions";
import { withoutSuppressedDodaiosNotices } from "./dodaiosNotices";
import {
  DodaiosMessageRow,
  DodaiosSideAnswerRow,
  DodaiosSideMessageRow,
  DodaiosTurnPartRow,
  hasOpenInteractiveTool,
} from "./DodaiosMessageRow";
import { DodaiosWorkingStatus } from "./DodaiosWorkingStatus";

const CallWindow = lazy(() =>
  import("@/components/home/CallWindow").then((module) => ({ default: module.CallWindow })),
);

function CallSlot() {
  const callLive = useEventStore(
    (s) => Boolean(s.voiceState) && s.voiceState !== "idle" && s.voiceState !== "error",
  );
  const waiting = useHomeStore((s) => s.callPending || s.callProblem !== null || s.ringing !== null);
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => void import("@/components/home/CallWindow"), 1500);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (callLive || waiting) setShown(true);
  }, [callLive, waiting]);

  return shown || callLive || waiting ? (
    <Suspense fallback={null}>
      <CallWindow />
    </Suspense>
  ) : null;
}

interface BottomWorkingStatus {
  blocks?: readonly TurnBlock[];
  waitingAgents?: readonly WaitingAgent[];
  turn?: TurnItem;
  testId: string;
}

function pushTurnWaitingAgents(turn: TurnItem, seen: Map<string, WaitingAgent>): void {
  // Finished turns only contribute when backed by structured `backgroundAgents`
  // (reconciled against live `session.parked_waiting` or live seat-yields).
  // Legacy `turn.background` string lists from historical turns are ignored
  // so already-finished delegations from past sessions can never leak back in.
  const source: readonly WaitingAgent[] =
    turn.status === "running"
      ? turn.waitingAgents !== undefined
        ? turn.waitingAgents
        : (turn.waitingOn ?? []).map((name) => ({ id: `name:${name}`, name }))
      : (turn.backgroundAgents ?? []);

  for (const agent of source) {
    const id = agent.id.trim();
    const name = agent.name.trim();
    if (!id && !name) continue;
    const key = id || `name:${name}`;
    if (!seen.has(key)) {
      seen.set(key, { id: key, name: name || key });
    }
  }
}

/**
 * Collect all delegated agents currently being waited on across the entire
 * chat — including running main turns, parked background waits, and running
 * parallel side threads — deduplicated by job/agent ID.
 */
export function collectWaitingAgents(ordered: readonly ChatRow[]): WaitingAgent[] {
  const seen = new Map<string, WaitingAgent>();
  for (const row of ordered) {
    if (row.kind === "item" && row.item.type === "turn") {
      pushTurnWaitingAgents(row.item, seen);
      continue;
    }
    if (
      row.kind === "side_answer" &&
      row.part.closing &&
      row.item.resolved === "" &&
      "live" in row.part
    ) {
      for (const entry of row.part.live) {
        if (entry.type === "turn") {
          pushTurnWaitingAgents(entry, seen);
        }
      }
    }
  }
  return Array.from(seen.values());
}

// Chronology pins every unfinished turn to the bottom, even an old turn whose
// terminal event was lost. Only the current turn in the unsorted session can
// drive live activity. Side threads have their own independent lifetimes.
export function liveWorkingStatus(
  ordered: readonly ChatRow[],
  liveTurnId: string | null,
  awaitingTurn: boolean,
): BottomWorkingStatus | null {
  const live = ordered.filter((row) => {
    if (row.kind === "item" && row.item.type === "turn") {
      return row.item.status !== "running" || row.item.id === liveTurnId;
    }
    if (row.kind === "side_answer" && "live" in row.part && !row.item.resolved) {
      const entries = row.part.live;
      for (let i = entries.length - 1; i >= 0; i--) {
        const entry = entries[i];
        if (entry.type === "turn") return entry.status === "running";
      }
    }
    return true;
  });
  return resolveBottomWorkingStatus(live, typingRow(live), awaitingTurn);
}

/**
 * Resolve the single live working indicator that always renders at the very
 * bottom of the chat column — strictly below every message, side thread, and
 * notice — so the Dodaios status indicator can never appear above a message.
 */
export function resolveBottomWorkingStatus(
  ordered: readonly ChatRow[],
  typingId: string | null,
  awaitingTurn: boolean,
): BottomWorkingStatus | null {
  if (typingId !== null) {
    const activeIdx = ordered.findIndex((row) => row.id === typingId);
    const active = activeIdx >= 0 ? ordered[activeIdx] : undefined;
    if (active?.kind === "item" && active.item.type === "turn" && active.item.status === "running") {
      if (hasOpenInteractiveTool(active.item.blocks)) return null;
      if (!waitsInBackground(active.item)) {
        return {
          blocks: active.item.blocks,
          turn: active.item,
          testId: "dodaios-turn-thinking",
        };
      }
    } else if (active?.kind === "side_answer" && active.part.closing && active.item.resolved === "") {
      if ("live" in active.part) {
        let runningTurn: TurnItem | null = null;
        for (let i = active.part.live.length - 1; i >= 0; i -= 1) {
          const entry = active.part.live[i];
          if (entry.type === "turn" && entry.status === "running") {
            runningTurn = entry;
            break;
          }
        }
        if (runningTurn) {
          if (hasOpenInteractiveTool(runningTurn.blocks)) return null;
          if (!waitsInBackground(runningTurn)) {
            return {
              blocks: runningTurn.blocks,
              turn: runningTurn,
              testId: "dodaios-side-thinking",
            };
          }
        } else {
          return {
            testId: "dodaios-side-thinking",
          };
        }
      } else {
        return {
          testId: "dodaios-side-thinking",
        };
      }
    }
  }
  if (awaitingTurn) {
    return { testId: "dodaios-awaiting-turn" };
  }
  const waitingAgents = collectWaitingAgents(ordered);
  if (waitingAgents.length > 0) {
    return { waitingAgents, testId: "dodaios-waiting-agents" };
  }
  return null;
}

/**
 * Brand-new single continuous Dodaios orchestrator chat view.
 *
 * Completely decoupled from `components/agentchat/` views while reading the
 * same real `useAgentChatStore` / `useEventStore` data flow (message sending,
 * streaming, live reasoning & tool steps, voice call overlay, history loading).
 */
export function DodaiosChatView({ compact = false }: { compact?: boolean } = {}) {
  const sessionId = useAgentChat((s) => s.activeSessionId);
  return (
    <PairConversationBoundary key={sessionId} recipient={{ id: "jarvis", name: "Dodaios" }}>
      <DodaiosChatContent compact={compact} />
    </PairConversationBoundary>
  );
}

function DodaiosChatContent({ compact = false }: { compact?: boolean }) {
  const surface = useAgentChat((s) => s.surface);
  const allItems = useAgentChat(visibleChatItems);
  const chatStore = useAgentChatApi();
  const activeSessionId = useAgentChat((s) => s.activeSessionId);
  const outbox = useAgentChat((s) => s.outbox);
  const catalog = useAgentChat((s) => s.catalog);
  const catalogStale = useAgentChat((s) => s.catalogStale);
  const sending = useAgentChat((s) => s.busy);
  const sessionRunning = useAgentChat((s) => s.activeSession?.running === true);
  const opening = useAgentChat((s) => s.opening === true);
  const decide = useAgentChat((s) => s.decide);
  const loadCatalog = useAgentChat((s) => s.loadCatalog);
  const loadSessions = useAgentChat((s) => s.loadSessions);
  const voiceThreadId = useEventStore((s) => (s.activeKind === "voice" ? s.activeThreadId : null));

  const unanswered = useMemo(() => withoutAnsweredResults(allItems), [allItems]);
  const view = useTranscriptView(surface === "jarvis" ? activeSessionId : null, unanswered);
  const recorded = useMemo(
    () => withoutSuppressedDodaiosNotices(withoutBackgroundNotices(view.items)),
    [view.items],
  );
  const items = useMemo(
    () => withOutbox(recorded, outbox, activeSessionId),
    [recorded, outbox, activeSessionId],
  );

  // Mid-turn messages are answered immediately in background side threads.
  // Watch running side threads live and interleave all messages strictly in
  // chronological order so every new message appears at the bottom.
  const sideLive = useSideThreadsLive(items, surface === "jarvis");
  const sideItems = useMemo(
    () =>
      new Map(
        [...sideLive].map(([id, live]) => [
          id,
          withoutSuppressedDodaiosNotices(withoutBackgroundNotices(live.items)),
        ]),
      ),
    [sideLive],
  );
  const ordered = useMemo(() => chronological(items, sideItems), [items, sideItems]);
  const liveTurnId = useAgentChat((s) =>
    s.activeSession?.running === false ? null : runningTurn(s.timeline)?.id ?? null,
  );

  useEffect(() => {
    if (!catalog || catalogStale) void loadCatalog();
  }, [catalog, catalogStale, loadCatalog]);
  useHistoryPolling(loadSessions, !compact);

  // A message with files is not offered: only its text can be sent again from here.
  const send = useAgentChat((s) => s.send);
  const failed = useMemo(() => failedAnswer(unanswered), [unanswered]);
  useFirstSeat(surface === "jarvis" && !opening && (unanswered.length === 0 || failed !== null));
  const retry = useMemo(() => {
    const message = failed?.message;
    if (!message?.text.trim() || message.attachments.length || sending) return undefined;
    return () => void send(message.text, [], message.toolChoices?.map((choice) => choice.id));
  }, [failed, send, sending]);

  const onDecide = useCallback(
    (
      approvalId: string,
      decision: ApprovalDecision,
      rule?: ApprovalRuleChoice,
      feedback?: string,
      edits?: Record<string, string>,
      review?: PlanReviewPayload,
    ) =>
      rule || feedback || edits || review
        ? decide(approvalId, decision, rule, feedback, edits, review)
        : decide(approvalId, decision),
    [decide],
  );

  const { setRoot, columnRef, atEnd, jumpToEnd } = useChatScrollFollow(items, activeSessionId);
  // Older rows are mounted when the reader scrolls up to them, in the main
  // window as in the bar: mounting a long conversation whole at every start
  // kept the main thread busy for seconds after the window was usable.
  const { shown, pending, showAll } = useHistoryRows(ordered, activeSessionId, opening, columnRef, atEnd, false);
  const [replyTo, setReplyTo] = useState<ReplyReference | null>(null);
  const [focusSignal, setFocusSignal] = useState(0);
  const [reactions, setReactions] = useState<ReactionMap>(() => loadStoredReactions(activeSessionId));

  useEffect(() => {
    setReplyTo(null);
    setReactions(loadStoredReactions(activeSessionId));
  }, [activeSessionId]);

  const handleReply = useCallback((ref: ReplyReference) => {
    setReplyTo(ref);
    setFocusSignal((n) => n + 1);
  }, []);

  const handleClearReply = useCallback(() => {
    setReplyTo(null);
  }, []);

  const handleRestoreReply = useCallback((ref: ReplyReference) => {
    setReplyTo(ref);
  }, []);

  const handleToggleReaction = useCallback(
    (messageId: string, emoji: string) => {
      setReactions((prev) => {
        const current = prev[messageId] ?? [];
        const nextList = current.includes(emoji)
          ? current.filter((item) => item !== emoji)
          : [...current, emoji];
        const next: ReactionMap = { ...prev };
        if (nextList.length === 0) {
          delete next[messageId];
        } else {
          next[messageId] = nextList;
        }
        saveStoredReactions(activeSessionId, next);
        return next;
      });
    },
    [activeSessionId],
  );

  const pendingJump = useRef<string | null>(null);
  const handleJumpToMessage = useCallback(
    (messageId: string) => {
      const container = columnRef.current;
      if (!container || !messageId) return;
      showAll();
      const nodes = container.querySelectorAll<HTMLElement>("[data-message-id]");
      let target: HTMLElement | null = null;
      for (const node of nodes) {
        if (node.dataset.messageId === messageId) {
          target = node;
          break;
        }
      }
      pendingJump.current = !target && opening ? messageId : null;
      if (!target) return;
      revealChatMessage(target);
      // Restart an existing highlight only on repeated navigation, without
      // forcing layout across the entire conversation on every jump.
      if (target.classList.contains("dodaios-reply-target-flash")) {
        target.getAnimations?.({ subtree: true }).forEach((animation) => {
          if ("animationName" in animation && animation.animationName === "dodaios-reply-flash") {
            animation.currentTime = 0;
          }
        });
      }
      target.classList.add("dodaios-reply-target-flash");
      window.setTimeout(() => target?.classList.remove("dodaios-reply-target-flash"), 1400);
    },
    [columnRef, opening, showAll],
  );

  useEffect(() => {
    const message = pendingJump.current;
    if (opening || !message) return;
    const frame = requestAnimationFrame(() => handleJumpToMessage(message));
    return () => cancelAnimationFrame(frame);
  }, [opening, handleJumpToMessage]);

  const actionsContext = useMemo(
    () => ({
      onReply: handleReply,
      reactions,
      onToggleReaction: handleToggleReaction,
      onJumpToMessage: handleJumpToMessage,
    }),
    [handleJumpToMessage, handleReply, handleToggleReaction, reactions],
  );

  const lastItem = items[items.length - 1];
  const hasContent = items.length > 0;

  const awaitingTurn =
    lastItem?.type === "user" &&
    lastItem.origin !== "control" &&
    lastItem.origin !== "background" &&
    (sending || sessionRunning);

  const bottomStatus = useMemo(
    () => liveWorkingStatus(ordered, liveTurnId, awaitingTurn),
    [ordered, liveTurnId, awaitingTurn],
  );

  if (voiceThreadId && !activeSessionId) {
    return (
      <div className="dodaios-chat-root relative flex min-h-0 flex-1 flex-col">
        <VoiceThreadStage />
        <div className="dodaios-chat-column px-6 pb-5">
          <CallSlot />
        </div>
      </div>
    );
  }

  const hydratingLead =
    surface === "jarvis" && (opening || (activeSessionId === null && Boolean(readLeadSessionId())));

  const empty = !hasContent && !hydratingLead;
  // Keep the same input mounted while the first history frame replaces the greeting.
  const composer = (
    <div key="composer" className={empty ? "dodaios-chat-column" : "dodaios-chat-column relative px-6 pb-5 pt-2"}>
      {!empty && !atEnd && <ScrollToEndButton onClick={jumpToEnd} testId="dodaios-scroll-end" />}
      <CallSlot />
      <DodaiosComposer
        autoFocus={empty}
        replyTo={replyTo}
        onClearReply={handleClearReply}
        onRestoreReply={handleRestoreReply}
        focusSignal={focusSignal}
      />
    </div>
  );
  if (empty) {
    return (
      <div
        className="dodaios-chat-root relative flex min-h-0 flex-1 flex-col items-center justify-center gap-7 overflow-x-clip px-6 pb-16"
        data-testid="dodaios-chat-view"
        data-empty="true"
        data-opening={opening ? "true" : undefined}
      >
        <div className="dodaios-chat-column flex flex-col items-center">
          <Greeting suggestions />
        </div>
        {surface === "jarvis" && <ConnectAiNotice />}
        {composer}
        {surface === "jarvis" && !compact && <FirstTaskCard />}
      </div>
    );
  }

  return (
    <div
      className="dodaios-chat-root flex min-h-0 flex-1 flex-col items-center overflow-x-clip"
      data-testid="dodaios-chat-view"
      data-empty="false"
      data-opening={opening || hydratingLead ? "true" : undefined}
    >
      <ScrollArea ref={setRoot} className="min-h-0 w-full flex-1">
        <ImageEditContext.Provider value={activeSessionId && !opening ? { store: chatStore, sessionId: activeSessionId } : null}>
        <PictureLayoutContext.Provider value="compact">
        <DodaiosMessageActionsProvider value={actionsContext}>
        <div
          ref={columnRef}
          data-select-all
          data-history-pending={pending || undefined}
          aria-busy={opening || undefined}
          className="dodaios-chat-column flex flex-col gap-4 px-6 pb-8 pt-8"
        >
          {shown.map((row) => {
            if (row.kind === "turn_part") {
              return <DodaiosTurnPartRow key={row.id} part={row.part} />;
            }
            if (row.kind === "side_message") {
              return <DodaiosSideMessageRow key={row.id} item={row.item} />;
            }
            if (row.kind === "side_answer") {
              const sideId = sideThreadOf(row.item)?.id ?? "";
              return (
                <DodaiosSideAnswerRow
                  key={row.id}
                  item={row.item}
                  part={row.part}
                  store={sideLive.get(sideId)?.store}
                  showTyping={false}
                />
              );
            }
            return (
              <DodaiosMessageRow
                key={row.id}
                item={row.item}
                onDecide={onDecide}
                showTyping={false}
                onRetry={failed?.turn.id === row.item.id ? retry : undefined}
              />
            );
          })}
          {bottomStatus && (
            <DodaiosWorkingStatus
              blocks={bottomStatus.blocks}
              waitingAgents={bottomStatus.waitingAgents}
              turn={bottomStatus.turn}
              testId={bottomStatus.testId}
            />
          )}
        </div>
        </DodaiosMessageActionsProvider>
        </PictureLayoutContext.Provider>
        </ImageEditContext.Provider>
      </ScrollArea>

      {composer}
    </div>
  );
}
