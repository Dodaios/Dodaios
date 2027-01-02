import { NetworkResumeLine } from "@/components/agentchat/NetworkResumeLine";
import { Fragment, memo, startTransition, useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { ChatMarkdown, MediaPreview, mediaKind } from "@/components/agentchat/ChatMarkdown";
import { PictureDisplayContext, type PictureDisplay } from "@/components/agentchat/MediaPreview";
import { sentPreviewFor } from "@/components/agentchat/sentPreviews";
import { FileText, ImageIcon } from "lucide-react";
import { InternalMessageRun, groupInternalRuns, type InternalRunItem, type RunFace } from "./InternalMessageRun";
import { BackgroundRun } from "./BackgroundRun";
import { groupBackgroundRuns, type BackgroundRunItem } from "./backgroundLine";
import { RoutineResultMessage } from "./RoutineResultMessage";
import { PROACTIVE_KINDS, ProactiveMessage } from "./ProactiveMessage";
import { PROACTIVE_INSIGHT_KIND, ProactiveInsightCard } from "./ProactiveInsightCard";
import { isRoutineResult, withoutReportedRoutineStarts } from "./routineResult";
import { CodingThreadActivity } from "@/components/agentic/threads/CodingThreadLink";
import { codingThreadOf, foldRepeatedThreadStatus } from "@/components/agentic/threads/openCodingThread";
import { MessageWithChips } from "./ToolChoiceChips";
import { SideThread, SideThreadAnswer, SideThreadMessage, type RenderSideTimeline } from "./SideThread";
import { chronological, typingRow, type ChatRow, type TurnPart } from "./chronology";
import { useSideThreadsLive } from "./useSideThreadsLive";
import { ChainResultCard } from "./ChainResultCard";
import { PAGE_NOTICE_KIND, PageCard, pageNoticeModes } from "./PageCard";
import { AgentResultLine } from "./AgentResultLine";
import { AGENT_RESULT_KIND } from "./agentResults";
import { ActionBlockedCard, ApprovalRequestCard } from "./ApprovalRequestCard";
import { BrowserTakeoverNotice } from "./BrowserTakeoverNotice";
import { SeatTroubleNotice } from "./SeatTroubleNotice";
import { StandingPausedNotice, StandingProposalCard } from "./StandingProposalCard";
import { TasksCapturedCard } from "./reminders/TasksCapturedCard";
import { foldReminderNotices, REMINDER_DUE_KIND, ReminderDueMessage } from "./reminders/ReminderDueMessage";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { effortLabel } from "./AgentComposer";
import { liveRow, TurnTrace, type Decide, type TraceLook } from "./WorkTrace";
import { ActionLinkCards } from "./ActionLinkCards";
import { ChatPullRequestContext, extractTurnPullRequests } from "./prInlineLinks";
import { LeadReply, OWN_BUBBLE, REPLY_PROSE } from "./LeadReply";
import { AnswerCodingAgents } from "./AnswerCodingAgents";
import { TypingBubble } from "./TypingBubble";
import { PetMark } from "@/components/pets/PetMark";
import { PetStageContext } from "@/components/pets/petStage";
import { useTurnOutcome } from "@/components/presence/useTurnOutcome";
import type { PetState } from "@/lib/petStates";
import { usePresenceShown } from "@/store/presence";
import { CallRecap } from "./CallRecap";
import { SIDE_THREAD_STARTED, waitsInBackground, type TimelineItem, type TurnItem, type TextBlock, type UserAttachment, type UserItem } from "./reduce";
import { TraceMessageLine } from "./TraceTimeline";
import { attachTurnMessages, type TraceMessage } from "./turnMessages";
import { MessageReceipt, messageReceipts, stampLabel as receiptStamp, type Receipt } from "./messageReceipt";
import { MemoriesUsed } from "./memoriesUsed";
import { stampLabel } from "./activity/transcriptTime";
import { localeForUiLanguage } from "@/components/runs/format";
import { useT } from "@/i18n";
import { societyResultHeadline, societyResultText } from "@/lib/skipReasons";
import { cn } from "@/lib/utils";

/** Long chats mount the newest rows first and expand earlier history progressively. */
const TIMELINE_WINDOW_THRESHOLD = 80;
const TIMELINE_INITIAL_WINDOW = 60;
const TIMELINE_WINDOW_STEP = 40;
/** Keep the newest rows eager so streaming and auto-scroll stay synchronous. */
const EAGER_TAIL_ROWS = 6;
const DEFERRED_ROW_CLASS = "[content-visibility:auto] [contain-intrinsic-size:auto_120px]";

/** Shared transcript shell; the work trace owns all execution presentation. */
export const AgentTimeline = memo(function AgentTimeline({
  items,
  assistantName,
  providerLabel,
  modelLabel,
  onDecide,
  recipientName,
  agentsById,
  bubbles = false,
  traceLook = "rail",
  traceCompanion = false,
  traceFace,
  awaiting = false,
  nested = false,
  quietTyping = false,
  pictures = "shown",
  renderTurnFooter,
  onTurnContextMenu,
}: {
  items: TimelineItem[];
  assistantName: string;
  providerLabel: (providerId: string) => string;
  /** The model's readable name; the raw id when absent. */
  modelLabel?: (providerId: string, modelId: string) => string;
  onDecide: Decide;
  /** Who an internal agent message was sent to — the chat owner (defaults to the assistant). */
  recipientName?: string;
  /** Sender faces by agent id, where the caller has a roster. */
  agentsById?: Record<string, RunFace>;
  /**
   * The front page's conversation look: two people writing to each other,
   * the way a messenger shows it. Your words in a bubble of the signal hue
   * on the right; the assistant's answer as its own grey messages on the
   * left, one per paragraph, with its pet standing at the foot of the newest
   * one; three dots in a bubble while it works on the next one; a quiet
   * centred time stamp wherever the conversation paused; under each of your
   * messages, when it was sent and then when it was read. The work behind an
   * answer folds into one line above it. The Agentic IDE keeps the labelled
   * document look (the default).
   */
  bubbles?: boolean;
  /** How turns draw their work; the Agentic IDE keeps the classic rows. */
  traceLook?: TraceLook;
  /** Jarvis's own chat: live traces show the user's pet at work. */
  traceCompanion?: boolean;
  /** An agent's own chat: live traces show that agent's face (or the pet it wears) at work. */
  traceFace?: ReactNode;
  /**
   * The person's message is in and the answering turn has not started yet.
   * The conversation look shows the assistant typing from that moment on, so
   * the chat never sits silent after a send.
   */
  awaiting?: boolean;
  /** A side thread's answer inside the conversation: no time stamps of its own. */
  nested?: boolean;
  /** No turn here shows the three dots: another place in the conversation does. */
  quietTyping?: boolean;
  /** Whether pictures in the transcript are drawn, or listed as files (a name and a download link). */
  pictures?: PictureDisplay;
  /** Optional footer control rendered beneath each turn (e.g. topic reclassification). */
  renderTurnFooter?: (turn: TurnItem) => ReactNode;
  /** Optional right-click handler on a turn (e.g. topic reassignment context menu). */
  onTurnContextMenu?: (event: MouseEvent<HTMLDivElement>, turn: TurnItem) => void;
}) {
  const t = useT();
  const presence = usePresenceShown();
  // On the rail look an agent's answer to a working turn is a quiet line in
  // that turn's trace, so the reply stays the last thing in the chat.
  const { items: shown, messagesByTurn } = useMemo(() => {
    // A coding thread's unchanged status is one row, however often it arrived.
    // Reminders told one right after the other are one message. A routine
    // whose result is in the chat needs no "started" line above it.
    const folded = foldReminderNotices(foldRepeatedThreadStatus(withoutReportedRoutineStarts(items)));
    return traceLook === "rail" ? attachTurnMessages(folded) : { items: folded, messagesByTurn: NO_MESSAGES };
  }, [items, traceLook]);
  // The conversation look says under each of the person's messages when it was read.
  const receipts = useMemo(() => (bubbles ? messageReceipts(shown) : null), [bubbles, shown]);
  // The conversation look reads strictly top to bottom in time: a message
  // written after the person's next message stands below that message.
  const chat = bubbles && !nested;
  // A side thread's own conversation wears this timeline's look, without the
  // pet: the assistant's face stands beside the main thread only.
  const renderSide = useCallback<RenderSideTimeline>(
    (sideItems, decide, typing) => (
      <AgentTimeline
        items={sideItems}
        assistantName={assistantName}
        providerLabel={providerLabel}
        modelLabel={modelLabel}
        onDecide={decide}
        agentsById={agentsById}
        bubbles={bubbles}
        traceLook={traceLook}
        nested
        quietTyping={!typing}
        pictures={pictures}
      />
    ),
    [assistantName, providerLabel, modelLabel, agentsById, bubbles, traceLook, pictures],
  );
  // Side threads running here, read live: each message of their answers
  // stands where it was written, so every new message comes out at the bottom.
  const sideLive = useSideThreadsLive(shown, chat);
  const sideItems = useMemo(() => new Map([...sideLive].map(([id, live]) => [id, live.items])), [sideLive]);
  const ordered = useMemo<ChatRow[]>(
    () => chat ? chronological(shown, sideItems) : shown.map((item) => ({ kind: "item", id: item.id, time: itemTime(item), item })),
    [chat, shown, sideItems],
  );
  // The assistant shows as typing in ONE place: the lowest answer still
  // being written.
  const typingId = useMemo(() => chat ? typingRow(ordered) : null, [chat, ordered]);
  // "Today 12:10", "Yesterday 8:57": the day said in words, as in an agent's
  // own chat. The words are read once per language, so the stamps are only
  // worked out again when the rows or the language change.
  const locale = localeForUiLanguage(t("trace_report.locale"));
  const todayWord = t("run_view.time.today");
  const yesterdayWord = t("run_view.time.yesterday");
  const stamps = useMemo(() => {
    if (!chat) return null;
    const words = (key: string) => (key === "run_view.time.yesterday" ? yesterdayWord : todayWord);
    return stampsOf(ordered.map((row) => ({ id: row.id, ts: row.time })), (ms, now) => stampLabel(ms, now, locale, words));
  }, [chat, ordered, locale, todayWord, yesterdayWord]);
  // The assistant's pet stands beside its newest turn only.
  const latestTurnId = useMemo(() => {
    // While it types its next turn, it stands beside the dots instead.
    if (!bubbles || awaiting) return null;
    for (let i = shown.length - 1; i >= 0; i--) if (shown[i].type === "turn") return shown[i].id;
    return null;
  }, [bubbles, awaiting, shown]);
  // One page made in a turn shows as a preview card, several as links.
  const pageModes = useMemo(() => pageNoticeModes(shown), [shown]);
  // Back-to-back agent-to-agent messages read as one centred line each, and
  // so do back-to-back background notices (a routine started, a memory noted).
  const rows = useMemo(() => {
    const out: DrawnRow[] = [];
    let run: TimelineItem[] = [];
    const flush = () => {
      const grouped = groupBackgroundRuns(groupInternalRuns(run, (entry) => !codingThreadOf(entry.message.sender_id)));
      for (const item of grouped) out.push({ id: item.id, item });
      run = [];
    };
    for (const row of ordered) {
      if (row.kind === "item") { run.push(row.item); continue; }
      flush();
      out.push({ id: row.id, row });
    }
    flush();
    return out;
  }, [ordered]);
  // Progressive tail windowing for very long conversations: keep the newest
  // rows mounted and reveal older history on demand (or as the top sentinel
  // scrolls into view). Short conversations (<80 rows) render every row directly.
  const [windowLimit, setWindowLimit] = useState(TIMELINE_INITIAL_WINDOW);
  const firstRowId = rows[0]?.id ?? null;
  const prevFirstRowRef = useRef<string | null>(firstRowId);
  useEffect(() => {
    if (rows.length <= TIMELINE_WINDOW_THRESHOLD) {
      setWindowLimit(TIMELINE_INITIAL_WINDOW);
    } else if (prevFirstRowRef.current !== null && prevFirstRowRef.current !== firstRowId) {
      // Switched to a different long conversation; start from its newest window.
      setWindowLimit(TIMELINE_INITIAL_WINDOW);
    }
    prevFirstRowRef.current = firstRowId;
  }, [firstRowId, rows.length]);
  const hiddenCount =
    !nested && rows.length > TIMELINE_WINDOW_THRESHOLD && rows.length > windowLimit
      ? rows.length - windowLimit
      : 0;
  const visibleRows = useMemo(
    () => (hiddenCount > 0 ? rows.slice(hiddenCount) : rows),
    [rows, hiddenCount],
  );
  const loadEarlier = useCallback(() => {
    startTransition(() => {
      setWindowLimit((current) => current + TIMELINE_WINDOW_STEP);
    });
  }, []);
  const topSentinelRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const node = topSentinelRef.current;
    if (!node || hiddenCount <= 0 || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) loadEarlier();
      },
      { rootMargin: "240px 0px 0px 0px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [hiddenCount, loadEarlier]);
  const deferThreshold = visibleRows.length > 20 ? visibleRows.length - EAGER_TAIL_ROWS : 0;
  return (
    <PictureDisplayContext.Provider value={pictures}>
      {hiddenCount > 0 ? (
        <div ref={topSentinelRef} className="flex justify-center py-2">
          <button
            type="button"
            data-testid="agent-timeline-show-earlier"
            onClick={loadEarlier}
            className="rounded-full border border-border bg-secondary/60 px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("sidebar.show_more")} ({hiddenCount})
          </button>
        </div>
      ) : null}
      {visibleRows.map((drawn, index) => {
        const stamp = stamps?.get(drawn.id);
        const deferPaint = index < deferThreshold;
        const node = drawn.item ? renderItem(drawn.item, deferPaint) : renderRow(drawn.row);
        return stamp ? (
          <Fragment key={drawn.id}>
            <div className="flex justify-center pt-2" data-testid="agent-time-stamp" aria-hidden>
              <span className="text-xs font-medium text-muted-foreground">{stamp}</span>
            </div>
            {node}
          </Fragment>
        ) : node;
      })}
      {bubbles && awaiting ? (
        <div className="lead-turn" data-testid="agent-turn-awaiting" data-look="lead">
          <div className="lead-face-lane" aria-hidden>
            {traceFace || traceCompanion ? (
              // The send is in and the turn has not started: the face works
              // even while the presence store still reads rest.
              <span className="lead-face" data-testid="lead-face" data-pet={presence.state === "idle" ? "working" : presence.state}>
                {traceFace
                  ? <PetStageContext.Provider value={presence.state === "idle" ? "working" : presence.state}>{traceFace}</PetStageContext.Provider>
                  : <PetMark size={32} reactive />}
              </span>
            ) : null}
          </div>
          <div className="lead-turn-body">
            <TypingBubble />
            <span role="status" className="sr-only">{t("work_trace.working")}</span>
          </div>
        </div>
      ) : null}
    </PictureDisplayContext.Provider>
  );

  /** A row the conversation look placed by its time: a turn's earlier messages, a side thread's halves. */
  function renderRow(row: Exclude<ChatRow, { kind: "item" }>) {
    if (row.kind === "turn_part") return <TurnPartMessages key={row.id} part={row.part} author={assistantName} />;
    if (row.kind === "side_message") return <SideThreadMessage key={row.id} item={row.item} receipt />;
    return <SideThreadAnswer key={row.id} rowId={row.id} item={row.item} part={row.part}
      store={sideLive.get(String(row.item.data.side_id ?? ""))?.store} renderTimeline={renderSide}
      typing={!quietTyping && row.id === typingId} />;
  }

  function renderItem(item: TimelineItem | InternalRunItem | BackgroundRunItem, deferPaint: boolean) {
    if (item.type === "background_run") {
      return <BackgroundRun key={item.id} run={item} agentsById={agentsById} assistantName={assistantName} />;
    }
    if (item.type === "internal_run") {
      return (
        <InternalMessageRun
          key={item.id}
          run={item}
          agentsById={agentsById}
          recipientName={recipientName ?? assistantName}
        />
      );
    }
    if (item.type === "internal" && codingThreadOf(item.message.sender_id)) {
      return <CodingThreadActivity key={item.id} label={item.message.text}
        threadId={codingThreadOf(item.message.sender_id)} failed={item.message.status === "failed"} />;
    }
    if (item.type === "internal") {
      return <InternalMessageRun key={item.id} run={{ type: "internal_run", id: item.id, items: [item] }}
        agentsById={agentsById} recipientName={recipientName ?? assistantName} />;
    }
    if (item.type === "user") {
      return (
        <UserMessageRow
          key={item.id}
          item={item}
          bubbles={bubbles}
          receipt={receipts?.get(item.id)}
          deferPaint={deferPaint}
        />
      );
    }
    if (item.type === "error") {
      return (
        <div
          key={item.id}
          data-message-id={item.id}
          // A small fault mark on a normal surface, the sentence in the
          // page's own ink. A red panel, or a red sentence, makes the failure
          // the brightest object on the screen and buries what it says under
          // what it looks like.
          role="alert"
          className="trace-note mx-auto"
        >
          <span aria-hidden className="trace-flag" />
          <span className="min-w-0">{item.text}</span>
        </div>
      );
    }
    if (item.type === "notice") {
      if (item.kind === "network_waiting" || item.kind === "network_resumed") {
        return <NetworkResumeLine key={item.id} item={item} />;
      }
      if (item.kind === "call_recap") return <CallRecap key={item.id} item={item} />;
      if (item.kind === "native_goal_verdict") return <p key={item.id} className="text-xs text-muted-foreground">{t("slash.verifying")}</p>;
      if (item.kind === "message_queued") {
        // A message typed while a turn is still answering: it starts next.
        return (
          <p key={item.id} data-message-id={item.id} data-testid="message-queued"
            className="flex justify-end py-1 text-xs text-muted-foreground">
            {t("society.chat.message_waiting")} · {item.text}
          </p>
        );
      }
      if (item.kind === "message_dequeued") {
        return (
          <p key={item.id} data-message-id={item.id} role="alert"
            className="flex justify-end py-1 text-xs text-destructive">
            {t("society.chat.message_not_sent").replace("{0}", item.text)}
          </p>
        );
      }
      // Outside the conversation look a side thread is one block: its message, then its answer.
      if (item.kind === SIDE_THREAD_STARTED) {
        return <SideThread key={item.id} item={item} renderTimeline={renderSide} typing={!quietTyping} receipt={bubbles} />;
      }
      if (item.kind === "chain_result") return <ChainResultCard key={item.id} item={item} />;
      if (item.kind === PAGE_NOTICE_KIND) return <PageCard key={item.id} item={item} mode={pageModes.get(item.id)} />;
      if (item.kind === AGENT_RESULT_KIND) return <AgentResultLine key={item.id} item={item} />;
      if (item.kind === "seat_trouble") return <SeatTroubleNotice key={item.id} item={item} />;
      if (item.kind === "browser_takeover") return <BrowserTakeoverNotice key={item.id} item={item} />;
      if (item.kind === "approval_request") return <ApprovalRequestCard key={item.id} item={item} />;
      if (item.kind === "action_blocked") return <ActionBlockedCard key={item.id} item={item} />;
      // A reminder or appointment that came due: the assistant says it, with Done / Open right under it.
      if (item.kind === REMINDER_DUE_KIND) return <ReminderDueMessage key={item.id} item={item} />;
      if (PROACTIVE_KINDS.has(item.kind)) return <ProactiveMessage key={item.id} item={item} />;
      if (item.kind === PROACTIVE_INSIGHT_KIND) return <ProactiveInsightCard key={item.id} item={item} />;
      if (item.kind === "tasks_captured") return <TasksCapturedCard key={item.id} item={item} />;
      if (item.kind === "standing_proposal") return <StandingProposalCard key={item.id} item={item} />;
      if (item.kind === "standing_paused") return <StandingPausedNotice key={item.id} item={item} />;
      // A routine's result is the assistant answering: its message, not a notice.
      if (isRoutineResult(item)) return <RoutineResultMessage key={item.id} item={item} look={bubbles ? "lead" : "document"} />;
      if (item.kind === "context_reset") {
        return (
          <div key={item.id} data-message-id={item.id} data-testid="context-reset"
            className="flex items-center gap-3 py-2 text-xs text-muted-foreground">
            <span className="h-px flex-1 bg-border" aria-hidden />
            {t("society.chat.fresh_start_line")}
            <span className="h-px flex-1 bg-border" aria-hidden />
          </div>
        );
      }
      // A turn that carried on on the next subscription, or that left work
      // running in the background, gets no small-print line in the chat: the
      // answer speaks for itself (maintainer, 2026-11-13).
      if (item.kind === "seat_switched") return null;
      if (item.kind === "background_result_lost") {
        return (
          <p key={item.id} data-message-id={item.id} role="alert"
            className="mx-auto max-w-[85%] py-1 text-center text-xs text-destructive">
            {t("society.chat.background_result_lost").replace("{0}", item.text)}
          </p>
        );
      }
      // The society reporting back on a task Jarvis handed out: the
      // agent's name as the headline, its summary underneath. Muted and
      // centred like a stamp — it is not Jarvis speaking.
      const headline =
        item.kind === "society_result"
          ? societyResultHeadline(t, item)
          : item.agentName;
      return (
        <div
          key={item.id}
          data-message-id={item.id}
          className="mx-auto flex max-w-[85%] flex-col gap-0.5 rounded-lg bg-card px-4 py-3 text-body"
        >
          {headline ? <span className="font-medium text-foreground">{headline}</span> : null}
          {item.text ? <ChatMarkdown text={item.kind === "society_result" ? societyResultText(t, item) : item.text} className="text-muted-foreground" /> : null}
        </div>
      );
    }
    return (
      <Turn
        key={item.id}
        turn={item}
        assistantName={assistantName}
        providerLabel={providerLabel(item.provider)}
        modelName={item.model ? (modelLabel?.(item.provider, item.model) || item.model) : ""}
        onDecide={onDecide}
        bubbles={bubbles}
        traceLook={traceLook}
        traceCompanion={traceCompanion}
        traceFace={traceFace}
        latest={item.id === latestTurnId}
        quietTyping={quietTyping || (chat && item.id !== typingId)}
        messages={messagesByTurn.get(item.id)}
        footer={renderTurnFooter ? renderTurnFooter(item) : undefined}
        onContextMenu={onTurnContextMenu}
        deferPaint={deferPaint}
      />
    );
  }
});

/** A pause this long between two messages earns a new time stamp. */
const STAMP_GAP_MS = 20 * 60 * 1000;

function itemTime(item: TimelineItem): number {
  return item.type === "turn" ? item.startedMs : item.tsMs;
}

/**
 * Which items open with a time stamp: the first one, and every one after a
 * pause of {@link STAMP_GAP_MS}. This helper words them like a read receipt
 * (today the clock only, any other day the date first); the conversation look
 * itself says the day in words ("Today 12:10", `activity/transcriptTime`).
 */
export function timeStamps(items: TimelineItem[], now: Date = new Date()): Map<string, string> {
  return stampsOf(items.map((item) => ({ id: item.id, ts: itemTime(item) })), undefined, now);
}

/** {@link timeStamps} for rows that carry their own time (0 = none yet). */
function stampsOf(
  entries: { id: string; ts: number }[],
  label: (ms: number, nowMs: number) => string = (ms, nowMs) => receiptStamp(new Date(ms), new Date(nowMs)),
  now: Date = new Date(),
): Map<string, string> {
  const out = new Map<string, string>();
  let last = 0;
  for (const { id, ts } of entries) {
    if (!ts || !Number.isFinite(ts)) continue;
    if (!last || ts - last >= STAMP_GAP_MS) out.set(id, label(ts, now.getTime()));
    last = Math.max(last, ts);
  }
  return out;
}

/** A row as it is drawn: a timeline item (or a run of internal messages), or a placed row. */
type DrawnRow =
  | { id: string; item: TimelineItem | InternalRunItem | BackgroundRunItem; row?: undefined }
  | { id: string; row: Exclude<ChatRow, { kind: "item" }>; item?: undefined };

/** A turn's earlier messages, standing where they were written; the turn's closing part is further down. */
const TurnPartMessages = memo(function TurnPartMessages({ part, author }: { part: TurnPart; author?: string }) {
  return (
    <div className="lead-turn" data-testid="agent-turn-part" data-look="lead" data-message-id={part.id}>
      <div className="lead-face-lane" aria-hidden />
      <div className="lead-turn-body">
        {part.blocks.map((block) => (
          <div key={block.id} className="min-w-0" data-trace-reply>
            <LeadReply text={block.text} live={false} messageId={block.id} author={author} />
          </div>
        ))}
      </div>
    </div>
  );
});

const UserMessageRow = memo(function UserMessageRow({
  item,
  bubbles,
  receipt,
  deferPaint,
}: {
  item: UserItem;
  bubbles: boolean;
  receipt?: Receipt;
  deferPaint: boolean;
}) {
  const t = useT();
  if (item.origin === "control") {
    return (
      <div data-message-id={item.id} className="text-xs text-muted-foreground">
        {t("slash.control_turn")}
        {item.attachments.map((file) => <span key={file.name} className="ml-2">{file.name}</span>)}
      </div>
    );
  }
  // An earlier request continuing in a turn of its own: no line for it.
  // The answer below speaks for itself, and a small-print copy of the
  // request in the chat was noise (maintainer, 2026-11-13).
  if (item.origin === "background") return null;
  // The pictures the person sent stand ABOVE their words, drawn, not
  // listed: they want to see what they sent, on top of the message
  // (maintainer, 2026-11-13). This holds in the Dodaios chat too, which
  // lists only the pictures in answers as files.
  const pictures = item.attachments.filter(isDrawnPicture);
  const others = item.attachments.filter((file) => !isDrawnPicture(file));
  return (
    // The message's row, and under it the line that says when it was read.
    <div className={cn("flex min-w-0 flex-col gap-1", deferPaint && DEFERRED_ROW_CLASS)}>
      <div
        className="flex min-w-0 flex-col items-end gap-1.5"
        data-testid="agent-message-user"
        data-message-id={item.id}
      >
        {pictures.length > 0 && (
          <PictureDisplayContext.Provider value="shown">
            {/* One row of small tiles beside each other, right-aligned over
                the words; a row that runs out of room wraps. The tiles
                are all the same size, so the rows line up (maintainer,
                2026-11-16: the pictures stood huge and stacked). */}
            <div data-testid="agent-message-pictures" className="flex max-w-[85%] flex-wrap justify-end gap-1.5">
              {pictures.map((file, index) => (
                <span key={`${index}:${file.name}`} data-testid="agent-message-image" className="min-w-0 max-w-full shrink-0">
                  <MediaPreview src={sentPreviewFor(file.url!) ?? file.url!} label={file.name} kind="image" bare thumb eager={!deferPaint} />
                </span>
              ))}
            </div>
          </PictureDisplayContext.Provider>
        )}
        {(item.text || others.length > 0) && (
          <div
            className={cn(
              "text-[15px] leading-[23px]",
              bubbles
                ? OWN_BUBBLE
                : "jarvis-user-bubble max-w-[85%] rounded-lg px-4 py-3",
            )}
          >
            <MessageWithChips text={item.text} choices={item.toolChoices ?? []} />
            {others.length > 0 && (
              <div
                data-testid="agent-message-attachments"
                className={cn("flex flex-wrap gap-row", item.text && "mt-2.5")}
              >
                {others.map((file) =>
                  // Video and audio play in the turn. A file with no url — a
                  // document, or a drop that was read and not stored — keeps
                  // the chip.
                  file.url && (mediaKind(file.url) === "video" || mediaKind(file.url) === "audio") ? (
                    <MediaPreview key={file.name} src={file.url} label={file.name} kind={mediaKind(file.url)!} />
                  ) : (
                    <span
                      key={file.name}
                      // The receipt says whether the model could actually
                      // READ it. "sent" and "could not be read" are the two
                      // outcomes, and the second happens for real wherever no
                      // provider can see an image.
                      title={
                        file.describedBy === "none"
                          ? t("agent_chat.attach_not_described")
                          : file.name
                      }
                      // No box. The user bubble is the loudest surface the
                      // ladder has, so a chip inside it has nowhere to step
                      // up to; the icon and the mono name carry the chip's
                      // whole job on their own.
                      className="flex items-center gap-1.5 text-micro opacity-80"
                    >
                      {file.kind === "image" ? (
                        <ImageIcon className="h-3 w-3 shrink-0" aria-hidden />
                      ) : (
                        <FileText className="h-3 w-3 shrink-0" aria-hidden />
                      )}
                      <span className="max-w-[12rem] truncate font-mono">{file.name}</span>
                    </span>
                  ),
                )}
              </div>
            )}
          </div>
        )}
      </div>
      <MemoriesUsed lines={item.memories} />
      <MessageReceipt receipt={receipt} />
    </div>
  );
});

const NO_MESSAGES = new Map<string, TraceMessage[]>();

const renderProse = (text: string, id: string) => <Prose block={{ kind: "text", text, id }} />;

/** A picture the person sent that the turn draws: an image with a url to fetch it from. */
function isDrawnPicture(file: UserAttachment): boolean {
  if (!file.url) return false;
  const kind = mediaKind(file.url);
  return kind === "image" || (file.kind === "image" && kind !== "video" && kind !== "audio");
}

const Turn = memo(function Turn({ turn, assistantName, providerLabel, modelName, onDecide, bubbles = false, traceLook, traceCompanion = false, traceFace, latest = false, quietTyping = false, messages, footer, onContextMenu, deferPaint = false }: {
  turn: TurnItem; assistantName: string; providerLabel: string; modelName?: string; onDecide: Decide; bubbles?: boolean; traceLook: TraceLook; traceCompanion?: boolean; traceFace?: ReactNode;
  /** The newest turn of the conversation: the assistant's face stands beside it. */
  latest?: boolean;
  /** Another place in the conversation shows the assistant typing. */
  quietTyping?: boolean;
  /** Agent messages that arrived while this turn worked. */
  messages?: TraceMessage[];
  /** Optional footer control (e.g. topic reclassification). */
  footer?: ReactNode;
  /** Optional right-click handler on the turn container. */
  onContextMenu?: (event: MouseEvent<HTMLDivElement>, turn: TurnItem) => void;
  /** Skip off-screen layout/paint for historical rows in long timelines. */
  deferPaint?: boolean;
}) {
  const t = useT();
  // A turn the person watched end flashes its outcome on the face once (FR-10).
  const outcome = useTurnOutcome(turn.id, turn.status);
  const extras = useMemo(
    () => messages?.map((message) => ({ key: message.id, node: <TraceMessageLine message={message} /> })),
    [messages],
  );
  const texts = useMemo(() => turnTexts(turn), [turn]);
  const prContext = useMemo(() => {
    const knownPrs = extractTurnPullRequests(turn);
    const defaultRepo = knownPrs.size > 0 ? knownPrs.values().next().value ?? null : null;
    return { defaultRepo, knownPrs };
  }, [turn]);
  const renderLeadAnswer = useCallback(
    (text: string, id: string, live: boolean) => (
      <LeadReply text={text} live={live} messageId={id || turn.id} author={assistantName} />
    ),
    [assistantName, turn.id],
  );
  const skipOffscreen = deferPaint && !latest && turn.status !== "running";
  if (bubbles) {
    // The pet plays what the assistant is doing while the turn runs and
    // rests beside its last message afterwards. A turn that waits for the
    // person, or for an agent it sent out, is not working, so the pet waits too.
    const waiting = waitsInBackground(turn)
      || turn.blocks.some((block) => block.kind === "tool" && block.approval?.decision === null);
    const pet: PetState = outcome ?? (turn.status === "running" && !waiting ? liveRow(turn.blocks) : "idle");
    const face = traceFace
      ? <PetStageContext.Provider value={pet}>{traceFace}</PetStageContext.Provider>
      : traceCompanion ? <PetMark size={32} state={pet} /> : null;
    return <ChatPullRequestContext.Provider value={prContext}><div className={cn("lead-turn", skipOffscreen && DEFERRED_ROW_CLASS)} data-testid="agent-turn" data-look="lead" data-message-id={turn.id} data-status={turn.status} onContextMenu={onContextMenu ? (e) => onContextMenu(e, turn) : undefined}>
      <div className="lead-face-lane" aria-hidden>
        {latest && face ? <span className="lead-face" data-testid="lead-face" data-pet={pet}>{face}</span> : null}
      </div>
      <div className="lead-turn-body">
        <TurnTrace turn={turn} look={traceLook} messenger quietTyping={quietTyping} extras={extras} onDecide={onDecide}
          renderText={renderProse}
          renderAnswer={renderLeadAnswer} />
        {turn.status !== "running" && <ActionLinkCards turn={turn} className="mt-2" />}
        <AnswerCodingAgents threads={turn.codingThreads} texts={texts} />
        {footer}
      </div>
    </div></ChatPullRequestContext.Provider>;
  }
  return <ChatPullRequestContext.Provider value={prContext}><div className={cn("flex min-w-0 flex-col gap-3", skipOffscreen && DEFERRED_ROW_CLASS)} data-testid="agent-turn" data-message-id={turn.id} data-status={turn.status} onContextMenu={onContextMenu ? (e) => onContextMenu(e, turn) : undefined}>
    {!bubbles && (
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{assistantName}</span>
        <ProviderLogo providerId={turn.provider} label={providerLabel} size="sm" />
        <span>{providerLabel}{turn.model ? ` · ${modelName || turn.model}` : ""}</span>
        {turn.effort ? <span>{effortLabel(turn.effort, t)}</span> : null}
      </div>
    )}
    <TurnTrace turn={turn} look={traceLook} companion={traceCompanion} face={traceFace} extras={extras} onDecide={onDecide} renderText={renderProse} />
    {turn.status !== "running" && <ActionLinkCards turn={turn} />}
    <AnswerCodingAgents threads={turn.codingThreads} texts={texts} />
    {footer}
  </div></ChatPullRequestContext.Provider>;
});

/** What a turn wrote, for the links its words already carry. */
function turnTexts(turn: TurnItem): string[] {
  return turn.blocks.flatMap((block) => block.kind === "text" ? [block.text] : []);
}

function Prose({ block }: { block: TextBlock }) {
  if (!block.text.trim()) return null;
  return (
    <div
      data-testid="agent-text"
      className={REPLY_PROSE}
    >
      <ChatMarkdown text={block.text} />
    </div>
  );
}
