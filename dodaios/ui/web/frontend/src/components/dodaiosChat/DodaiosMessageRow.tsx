import { seniorNotices } from "@/components/agentchat/chatNotice";
import { DelegationNotice } from "@/components/agentchat/DelegationNotice";
import { NetworkResumeLine } from "@/components/agentchat/NetworkResumeLine";
import { memo, useMemo, useState } from "react";
import { FileText, ImageIcon, Reply } from "lucide-react";

import { AgentChatStoreProvider } from "@/components/agentchat/AgentChatStoreContext";
import { AgentResultLine } from "@/components/agentchat/AgentResultLine";
import { AGENT_RESULT_KIND } from "@/components/agentchat/agentResults";
import { AnswerCodingAgents } from "@/components/agentchat/AnswerCodingAgents";
import { ChatMarkdown, MediaPreview, mediaKind } from "@/components/agentchat/ChatMarkdown";
import { PictureDisplayContext, PictureLayoutContext, type GalleryImage } from "@/components/agentchat/MediaPreview";
import { sentPreviewFor } from "@/components/agentchat/sentPreviews";
import { ApprovalRequestCard } from "@/components/agentchat/ApprovalRequestCard";
import { CallRecap } from "@/components/agentchat/CallRecap";
import { CredentialCard } from "@/components/agentchat/CredentialCard";
import { PAGE_NOTICE_KIND, PageCard, pageModesForTurn } from "@/components/agentchat/PageCard";
import { QuestionCard } from "@/components/agentchat/QuestionCard";
import { isRoutineResult } from "@/components/agentchat/routineResult";
import { sideThreadCards, sideThreadMessages } from "@/components/agentchat/SideThread";
import { MessageWithChips } from "@/components/agentchat/ToolChoiceChips";
import type { ToolChoice } from "@/components/agentchat/toolChoices";
import { turnErrorView } from "@/components/agentchat/turnError";
import { TurnFailure } from "@/components/agentchat/TurnFailure";
import type { SidePart, TurnPart } from "@/components/agentchat/chronology";
import {
  ASIDE_ASKED,
  SIDE_THREAD_STARTED,
  STEER_PREFIX,
  parseReplyTo,
  type ErrorItem,
  type NoticeItem,
  type ReplyToMeta,
  type TextBlock,
  type TimelineItem,
  type ToolBlock,
  type TurnBlock,
  type TurnItem,
  type UserAttachment,
  type UserItem,
} from "@/components/agentchat/reduce";
import { useT } from "@/i18n";
import type { ApprovalDecision, ApprovalRuleChoice, PlanReviewPayload } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import type { AgentChatStoreHook } from "@/store/agentChat";
import {
  MessageHoverActions,
  MessageReactionChips,
  useDodaiosMessageActions,
} from "./DodaiosMessageActions";
import { formatCompactNoticeText, isSuppressedDodaiosNotice } from "./dodaiosNotices";
import { DodaiosWorkingStatus } from "./DodaiosWorkingStatus";

export type DodaiosDecide = (
  approvalId: string,
  decision: ApprovalDecision,
  rule?: ApprovalRuleChoice,
  feedback?: string,
  edits?: Record<string, string>,
  review?: PlanReviewPayload,
) => Promise<void>;

/** Heuristic for whether a user message exceeds ~5 lines and should collapse. */
export function isLongUserMessage(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  const lines = trimmed.split(/\r?\n/);
  if (lines.length > 5) return true;
  // Approximate wrapped line count at ~64 chars per line inside max-w-[74%] bubble.
  let estimatedLines = 0;
  for (const line of lines) {
    estimatedLines += Math.max(1, Math.ceil(line.length / 64));
    if (estimatedLines > 5) return true;
  }
  return false;
}

const CHAT_SCREENSHOT_THUMB_CLASS =
  "h-24 w-36 rounded-xl border-border/50 bg-muted/20 transition-opacity hover:opacity-95";

function AttachmentList({ attachments }: { attachments: readonly UserAttachment[] }) {
  if (!attachments.length) return null;
  const images: { att: UserAttachment; src: string; label: string; key: string }[] = [];
  const others: { att: UserAttachment; kind: ReturnType<typeof mediaKind>; key: string }[] = [];
  attachments.forEach((att, idx) => {
    const kind = att.url ? mediaKind(att.url) : null;
    if (att.url && (att.kind === "image" || kind === "image")) {
      const displaySrc = sentPreviewFor(att.url) ?? att.url;
      images.push({ att, src: displaySrc, label: att.name || "image", key: `${att.name}-${idx}` });
    } else {
      others.push({ att, kind, key: `${att.name}-${idx}` });
    }
  });
  const gallery: GalleryImage[] | undefined =
    images.length > 1 ? images.map((img) => ({ src: img.src, label: img.label })) : undefined;

  return (
    <>
      {images.length > 0 && (
        <PictureDisplayContext.Provider value="shown">
          <div
            data-testid="dodaios-user-screenshots"
            className="mb-1.5 flex max-w-[min(68%,540px)] flex-wrap justify-end gap-1.5"
          >
            {images.map((img) => (
              <span
                key={img.key}
                data-testid="dodaios-user-screenshot"
                className="min-w-0 max-w-full shrink-0"
              >
                <MediaPreview
                  src={img.src}
                  label={img.label}
                  kind="image"
                  bare
                  thumb
                  eager={img.src.startsWith("blob:") || img.src !== img.att.url}
                  gallery={gallery}
                  thumbClassName={CHAT_SCREENSHOT_THUMB_CLASS}
                />
              </span>
            ))}
          </div>
        </PictureDisplayContext.Provider>
      )}
      {others.length > 0 && (
        <div className="mb-1.5 flex max-w-[min(68%,540px)] flex-wrap justify-end gap-1.5">
          {others.map(({ att, kind, key }) => (
            <div
              key={key}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border/60 bg-card/70 px-2.5 py-1 text-xs text-muted-foreground"
            >
              {kind === "image" ? (
                <ImageIcon className="h-3.5 w-3.5 shrink-0" aria-hidden />
              ) : (
                <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden />
              )}
              <span className="max-w-[200px] truncate">{att.name || "Attachment"}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

function ReplyQuoteChip({ replyTo }: { replyTo: ReplyToMeta }) {
  const { onJumpToMessage } = useDodaiosMessageActions();
  const label = replyTo.author === "user" ? "You" : "Dodaios";
  const clickable = Boolean(replyTo.messageId);

  const inner = (
    <>
      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
        <Reply className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden />
        <span>{label}</span>
      </span>
      <span className="line-clamp-2 text-xs text-muted-foreground/90">{replyTo.excerpt}</span>
    </>
  );

  if (clickable) {
    return (
      <button
        type="button"
        onClick={() => onJumpToMessage(replyTo.messageId)}
        data-testid="dodaios-reply-quote"
        data-reply-target={replyTo.messageId}
        title="Jump to quoted message"
        className="dodaios-reply-quote mb-1 flex flex-col items-start gap-0.5 text-left"
      >
        {inner}
      </button>
    );
  }

  return (
    <div
      data-testid="dodaios-reply-quote"
      className="dodaios-reply-quote mb-1 flex flex-col items-start gap-0.5 text-left"
    >
      {inner}
    </div>
  );
}

/** Right-aligned muted chat bubble with automatic Show more / Show less. */
const UserBubble = memo(function UserBubble({
  messageId,
  text,
  attachments,
  toolChoices = [],
  replyTo,
}: {
  messageId: string;
  text: string;
  attachments?: readonly UserAttachment[];
  toolChoices?: ToolChoice[];
  replyTo?: ReplyToMeta;
}) {
  const collapsible = useMemo(() => isLongUserMessage(text), [text]);
  const [expanded, setExpanded] = useState(false);
  const trimmed = text.trim();
  const fallbackAttachmentLabel =
    !trimmed && attachments && attachments.length > 0
      ? attachments.map((a) => a.name || "Attachment").join(", ")
      : "";
  const actionText = trimmed || fallbackAttachmentLabel;

  return (
    <div
      className="flex w-full flex-col items-end"
      data-testid="dodaios-user-message"
      data-message-id={messageId}
    >
      {replyTo && <ReplyQuoteChip replyTo={replyTo} />}
      {trimmed.length > 0 && attachments && attachments.length > 0 && (
        <AttachmentList attachments={attachments} />
      )}
      {trimmed.length === 0 && attachments && attachments.length > 0 && (
        <div className="dodaios-msg-line flex w-full items-center justify-end gap-1.5">
          <MessageHoverActions messageId={messageId} author="user" text={actionText} side="left" />
          <AttachmentList attachments={attachments} />
        </div>
      )}
      {trimmed.length > 0 && (
        <div className="dodaios-msg-line flex w-full items-center justify-end gap-1.5">
          <MessageHoverActions messageId={messageId} author="user" text={actionText} side="left" />
          <div className="dodaios-user-bubble">
            <div
              className={cn(
                "whitespace-pre-wrap",
                collapsible && !expanded && "dodaios-user-bubble-clamped",
              )}
              data-testid="dodaios-user-text"
            >
              <MessageWithChips text={text} choices={toolChoices} />
            </div>
            {collapsible && (
              <button
                type="button"
                onClick={() => setExpanded((prev) => !prev)}
                data-testid="dodaios-user-expand"
                className="mt-2 inline-block text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
              >
                {expanded ? "Show less" : "Show more"}
              </button>
            )}
          </div>
        </div>
      )}
      <MessageReactionChips messageId={messageId} align="right" />
    </div>
  );
});

type ChatSegment =
  | { kind: "text"; key: string; block: TextBlock }
  | { kind: "steer"; key: string; block: TextBlock };

/**
 * Extract only conversational messages from a turn.
 * Reasoning and tool blocks are intentionally omitted from the chat transcript
 * so each interim update or reply appears as its own clean chat bubble.
 */
function extractChatSegments(blocks: readonly TurnBlock[]): ChatSegment[] {
  const segments: ChatSegment[] = [];
  for (let i = 0; i < blocks.length; i += 1) {
    const block = blocks[i];
    if (block.kind !== "text") continue;
    if (block.id.startsWith(STEER_PREFIX)) {
      segments.push({ kind: "steer", key: `s-${block.id}-${i}`, block });
    } else if (block.text.trim()) {
      segments.push({ kind: "text", key: `x-${block.id}-${i}`, block });
    }
  }
  return segments;
}

function InlineApprovalCard({
  tool,
  onDecide,
}: {
  tool: ToolBlock;
  onDecide: DodaiosDecide;
}) {
  const [busy, setBusy] = useState(false);
  const approval = tool.approval;
  if (!approval || approval.decision !== null) return null;

  const act = async (decision: ApprovalDecision) => {
    if (busy) return;
    setBusy(true);
    try {
      await onDecide(approval.approvalId, decision);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="my-1.5 max-w-[82%] rounded-2xl border border-border/75 bg-card/85 px-4 py-3 text-sm"
      data-testid={`dodaios-approval-${approval.approvalId}`}
    >
      <div className="font-medium text-foreground">{approval.summary || tool.name}</div>
      <div className="mt-2.5 flex items-center gap-2">
        <button
          type="button"
          disabled={busy || approval.answering}
          onClick={() => void act("allow")}
          className="rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          Allow
        </button>
        <button
          type="button"
          disabled={busy || approval.answering}
          onClick={() => void act("deny")}
          className="rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
        >
          Deny
        </button>
      </div>
    </div>
  );
}

const AssistantBubbles = memo(function AssistantBubbles({
  messages,
}: {
  messages: readonly { key: string; messageId?: string; text: string }[];
}) {
  if (messages.length === 0) return null;
  return (
    <div className="flex w-full flex-col gap-1.5">
      {messages.map((msg, idx) => {
        const prev = idx > 0;
        const next = idx < messages.length - 1;
        const groupPos = prev && next ? "middle" : prev ? "last" : next ? "first" : "single";
        const messageId = msg.messageId ?? msg.key;
        return (
          <div
            key={msg.key}
            className="flex w-full flex-col items-start"
            data-testid="dodaios-assistant-message"
            data-message-id={messageId}
          >
            <div className="dodaios-msg-line flex w-full items-center justify-start gap-1.5">
              <div
                className="dodaios-assistant-bubble dodaios-prose"
                data-group-pos={groupPos}
                data-testid="dodaios-assistant-prose"
              >
                <PictureLayoutContext.Provider value="compact">
                  <ChatMarkdown text={msg.text} />
                </PictureLayoutContext.Provider>
              </div>
              <MessageHoverActions
                messageId={messageId}
                author="assistant"
                text={msg.text}
                side="right"
              />
            </div>
            <MessageReactionChips messageId={messageId} align="left" />
          </div>
        );
      })}
    </div>
  );
});

/** True when any tool block in the turn currently shows an open interactive card. */
export function hasOpenInteractiveTool(blocks: readonly TurnBlock[]): boolean {
  return blocks.some(
    (b): b is ToolBlock =>
      b.kind === "tool" &&
      Boolean(
        (b.question && !b.question.closed) ||
          (b.credential && b.credential.status === null) ||
          (b.approval && b.approval.decision === null),
      ),
  );
}

const TurnView = memo(function TurnView({
  turn,
  onDecide,
  showTyping = true,
  onRetry,
}: {
  turn: TurnItem;
  onDecide: DodaiosDecide;
  showTyping?: boolean;
  onRetry?: () => void;
}) {
  const t = useT();
  const segments = useMemo(() => extractChatSegments(turn.blocks), [turn.blocks]);
  const live = turn.status === "running";

  const interactiveTools = useMemo(
    () =>
      turn.blocks.filter(
        (b): b is ToolBlock =>
          b.kind === "tool" &&
          Boolean(
            (b.question && !b.question.closed) ||
              (b.credential && b.credential.status === null) ||
              (b.approval && b.approval.decision === null),
          ),
      ),
    [turn.blocks],
  );

  const showWorkingStatus = showTyping && live && interactiveTools.length === 0;
  // The agents' chat draws the same line (MessengerTurn): a turn that goes on,
  // or that answered, has not failed.
  const failed = turn.error != null && (turn.status === "error" || (turn.status === "done" && segments.length === 0));

  if (!showWorkingStatus && segments.length === 0 && interactiveTools.length === 0 && !failed) {
    return null;
  }

  return (
    <div className="flex w-full flex-col gap-1.5" data-testid="dodaios-turn" data-status={turn.status}>
      {segments.map((seg, idx) => {
        if (seg.kind === "steer") {
          return (
            <div key={seg.key} className="my-2.5">
              <UserBubble
                messageId={`${turn.id}-${seg.block.id}`}
                text={seg.block.text}
                attachments={seg.block.attachments}
                replyTo={seg.block.replyTo}
              />
            </div>
          );
        }
        const prevIsText = idx > 0 && segments[idx - 1].kind === "text";
        const nextIsText = idx < segments.length - 1 && segments[idx + 1].kind === "text";
        const groupPos =
          prevIsText && nextIsText
            ? "middle"
            : prevIsText
              ? "last"
              : nextIsText
                ? "first"
                : "single";
        const messageId = `${turn.id}-${seg.block.id}`;
        return (
          <div
            key={seg.key}
            className="flex w-full flex-col items-start"
            data-testid="dodaios-assistant-message"
            data-message-id={messageId}
          >
            <div className="dodaios-msg-line flex w-full items-center justify-start gap-1.5">
              <div
                className="dodaios-assistant-bubble dodaios-prose"
                data-group-pos={groupPos}
                data-testid="dodaios-assistant-prose"
              >
                <PictureLayoutContext.Provider value="compact">
                  <ChatMarkdown text={seg.block.text} />
                </PictureLayoutContext.Provider>
              </div>
              <MessageHoverActions
                messageId={messageId}
                author="assistant"
                text={seg.block.text}
                side="right"
              />
            </div>
            <MessageReactionChips messageId={messageId} align="left" />
          </div>
        );
      })}

      {interactiveTools.map((tool) => (
        <div key={`card-${tool.callId}`}>
          {tool.question && !tool.question.closed && <QuestionCard question={tool.question} />}
          {tool.credential && tool.credential.status === null && (
            <CredentialCard credential={tool.credential} />
          )}
          {tool.approval && tool.approval.decision === null && (
            <InlineApprovalCard tool={tool} onDecide={onDecide} />
          )}
        </div>
      ))}

      {showWorkingStatus && (
        <DodaiosWorkingStatus blocks={turn.blocks} turn={turn} testId="dodaios-turn-thinking" />
      )}

      {failed && (
        <TurnFailure view={turnErrorView(turn.error, turn.errorDetails, t)} onRetry={onRetry} />
      )}
    </div>
  );
});

function SideEndedNote({ item }: { item: NoticeItem }) {
  if (item.resolved === "failed") {
    const detail = typeof item.data.error === "string" && item.data.error.trim()
      ? item.data.error.trim()
      : "Could not finish answering this message.";
    return (
      <div
        role="alert"
        className="max-w-[82%] rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
        data-testid="dodaios-side-error"
      >
        {detail}
      </div>
    );
  }
  if (item.resolved === "stopped" || item.resolved === "interrupted") {
    return (
      <div className="py-0.5 text-xs text-muted-foreground" data-testid="dodaios-side-state">
        {item.resolved === "stopped" ? "Stopped" : "Interrupted"}
      </div>
    );
  }
  return null;
}

/** Earlier text bubbles of a main turn, placed above a message sent meanwhile. */
export const DodaiosTurnPartRow = memo(function DodaiosTurnPartRow({ part }: { part: TurnPart }) {
  const messages = useMemo(
    () =>
      part.blocks
        .filter((b) => b.text.trim().length > 0)
        .map((b, idx) => ({
          key: `${part.id}-${b.id}-${idx}`,
          messageId: `${part.turn.id}-${b.id}`,
          text: b.text,
        })),
    [part.blocks, part.id, part.turn.id],
  );
  return <AssistantBubbles messages={messages} />;
});

/** A message sent while Dodaios was working — drawn like any other user bubble. */
export const DodaiosSideMessageRow = memo(function DodaiosSideMessageRow({ item }: { item: NoticeItem }) {
  return (
    <UserBubble
      messageId={item.id}
      text={item.text}
      replyTo={parseReplyTo(item.data.reply_to)}
    />
  );
});

/** What answered a mid-turn message: live while it runs, static bubbles once finished. */
export const DodaiosSideAnswerRow = memo(function DodaiosSideAnswerRow({
  item,
  part,
  store,
  showTyping = true,
}: {
  item: NoticeItem;
  part: SidePart;
  store?: AgentChatStoreHook;
  showTyping?: boolean;
}) {
  const running = item.resolved === "";

  if ("live" in part && part.closing && store) {
    const decide: DodaiosDecide = (approvalId, decision, rule, feedback, edits, review) =>
      store.getState().decide(approvalId, decision, rule, feedback, edits, review);
    const hasRunningTurn = part.live.some((entry) => entry.type === "turn" && entry.status === "running");
    const lastRunningIdx = (() => {
      for (let i = part.live.length - 1; i >= 0; i -= 1) {
        const entry = part.live[i];
        if (entry.type === "turn" && entry.status === "running") return i;
      }
      return -1;
    })();

    return (
      <AgentChatStoreProvider store={store}>
        <div
          className="flex w-full flex-col gap-1.5 empty:hidden"
          data-testid="dodaios-side-answer"
          data-status={running ? "running" : item.resolved}
        >
          {part.live.map((entry, idx) => (
            <DodaiosMessageRow
              key={entry.id}
              item={entry}
              onDecide={decide}
              showTyping={showTyping && idx === lastRunningIdx}
            />
          ))}
          {running && showTyping && !hasRunningTurn && (
            <DodaiosWorkingStatus testId="dodaios-side-thinking" />
          )}
          <SideEndedNote item={item} />
        </div>
      </AgentChatStoreProvider>
    );
  }

  const rawMessages = "live" in part ? part.texts.map((b) => b.text) : part.messages;
  const messages = rawMessages
    .filter((text) => text.trim().length > 0)
    .map((text, idx) => ({ key: `${item.id}-m-${idx}`, text }));

  const cards = useMemo(
    () => (part.closing && !("live" in part) ? sideThreadCards(item) : { pages: [], threads: [] }),
    [item, part],
  );
  const pageModes = useMemo(() => pageModesForTurn(cards.pages), [cards.pages]);
  const hasCards = cards.pages.length > 0 || cards.threads.length > 0;
  const allSaid = useMemo(() => sideThreadMessages(item.data), [item.data]);

  const showPending = part.closing && running && showTyping && messages.length === 0;
  const showEnded = part.closing && !running;

  if (messages.length === 0 && !hasCards && !showPending && !showEnded) {
    return null;
  }

  return (
    <div
      className="flex w-full flex-col gap-1.5 empty:hidden"
      data-testid="dodaios-side-answer"
      data-status={running ? "running" : item.resolved}
    >
      <AssistantBubbles messages={messages} />
      {cards.pages.length > 0 && (
        <div className="my-1 flex min-w-0 flex-col gap-2" data-testid="dodaios-side-pages">
          {cards.pages.map((page) => (
            <PageCard key={page.id} item={page} mode={pageModes.get(page.id)} />
          ))}
        </div>
      )}
      {cards.threads.length > 0 && <AnswerCodingAgents threads={cards.threads} texts={allSaid} />}
      {showPending && <DodaiosWorkingStatus testId="dodaios-side-thinking" />}
      {showEnded && <SideEndedNote item={item} />}
    </div>
  );
});

function NoticeRow({ item, showTyping = true }: { item: NoticeItem; showTyping?: boolean }) {
  if (item.kind === "network_waiting" || item.kind === "network_resumed") {
    return <NetworkResumeLine item={item} />;
  }
  if (item.kind === "approval_request") {
    return <ApprovalRequestCard item={item} />;
  }
  if (item.kind === "call_recap") {
    return <CallRecap item={item} />;
  }
  if (seniorNotices.has(item.kind)) return <DelegationNotice item={item} />;
  if (item.kind === PAGE_NOTICE_KIND) {
    return <PageCard item={item} />;
  }
  if (item.kind === AGENT_RESULT_KIND) {
    return <AgentResultLine item={item} />;
  }
  if (item.kind === SIDE_THREAD_STARTED) {
    const running = item.resolved === "";
    const messages = sideThreadMessages(item.data).map((text, idx) => ({
      key: `${item.id}-m-${idx}`,
      text,
    }));
    return (
      <div className="flex w-full flex-col gap-3" data-testid="dodaios-side-thread">
        <UserBubble
          messageId={item.id}
          text={item.text}
          replyTo={parseReplyTo(item.data.reply_to)}
        />
        {messages.length > 0 && <AssistantBubbles messages={messages} />}
        {running && showTyping && messages.length === 0 && (
          <DodaiosWorkingStatus testId="dodaios-side-thinking" />
        )}
        {!running && <SideEndedNote item={item} />}
      </div>
    );
  }
  if (item.kind === ASIDE_ASKED) {
    const running = item.resolved === "";
    const answer = typeof item.data.answer === "string" ? item.data.answer.trim() : "";
    const error = typeof item.data.error === "string" ? item.data.error.trim() : "";
    return (
      <div className="flex w-full flex-col gap-3" data-testid="dodaios-aside">
        <UserBubble messageId={item.id} text={item.text} />
        {answer && <AssistantBubbles messages={[{ key: `${item.id}-a`, text: answer }]} />}
        {running && showTyping && !answer && (
          <DodaiosWorkingStatus testId="dodaios-side-thinking" />
        )}
        {item.resolved === "failed" && (
          <div
            role="alert"
            className="max-w-[82%] rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
            data-testid="dodaios-side-error"
          >
            {error || "Could not finish answering this message."}
          </div>
        )}
      </div>
    );
  }
  if (item.kind === "message_queued") {
    return (
      <div className="flex w-full flex-col items-end gap-1" data-testid="dodaios-queued-message">
        <UserBubble
          messageId={item.id}
          text={item.text}
          replyTo={parseReplyTo(item.data.reply_to)}
        />
        <span className="px-1 text-[11px] text-muted-foreground">Queued</span>
      </div>
    );
  }
  if (item.kind === "message_dequeued") {
    return (
      <div className="flex w-full flex-col items-end gap-1" data-testid="dodaios-dequeued-message">
        <UserBubble
          messageId={item.id}
          text={item.text}
          replyTo={parseReplyTo(item.data.reply_to)}
        />
        <span role="alert" className="px-1 text-[11px] text-destructive">
          Not sent
        </span>
      </div>
    );
  }
  if (item.kind === "context_reset") {
    return (
      <div
        className="flex items-center gap-3 py-2 text-xs text-muted-foreground"
        data-testid="dodaios-context-reset"
      >
        <span className="h-px flex-1 bg-border" aria-hidden />
        <span>{item.text || "Fresh start"}</span>
        <span className="h-px flex-1 bg-border" aria-hidden />
      </div>
    );
  }
  if (item.kind === "background_result_lost") {
    return (
      <div
        role="alert"
        className="max-w-[82%] rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
        data-testid="dodaios-background-lost"
      >
        {item.text}
      </div>
    );
  }
  if (isRoutineResult(item) || item.kind === "call_message" || item.kind === "reminder_due") {
    const body =
      typeof item.data.voice === "string" && item.data.voice.trim()
        ? item.data.voice.trim()
        : item.text.trim();
    if (!body) return null;
    return <AssistantBubbles messages={[{ key: `${item.id}-notice`, text: body }]} />;
  }
  if (isSuppressedDodaiosNotice(item)) {
    return null;
  }
  const compact = formatCompactNoticeText(item);
  if (!compact) return null;
  return (
    <div
      className="inline-flex max-w-full items-center self-start rounded-lg border border-border/50 bg-muted/35 px-3 py-1 text-xs text-muted-foreground"
      data-testid="dodaios-notice"
      data-notice-kind={item.kind || undefined}
      title={compact}
    >
      <span className="min-w-0 truncate">{compact}</span>
    </div>
  );
}

function ErrorRow({ item }: { item: ErrorItem }) {
  return (
    <div
      role="alert"
      className="max-w-[82%] rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
      data-testid="dodaios-error-item"
    >
      {item.text}
    </div>
  );
}

export interface DodaiosMessageRowProps {
  item: TimelineItem;
  onDecide: DodaiosDecide;
  showTyping?: boolean;
  /** Sends the message a failed turn did not answer again. */
  onRetry?: () => void;
}

export const DodaiosMessageRow = memo(function DodaiosMessageRow({
  item,
  onDecide,
  showTyping = true,
  onRetry,
}: DodaiosMessageRowProps) {
  if (item.type === "user") {
    const userItem: UserItem = item;
    if (userItem.origin === "control" || userItem.origin === "background") return null;
    return (
      <UserBubble
        messageId={userItem.id}
        text={userItem.text}
        attachments={userItem.attachments}
        toolChoices={userItem.toolChoices}
        replyTo={userItem.replyTo}
      />
    );
  }
  if (item.type === "turn") {
    return <TurnView turn={item} onDecide={onDecide} showTyping={showTyping} onRetry={onRetry} />;
  }
  if (item.type === "error") {
    return <ErrorRow item={item} />;
  }
  if (item.type === "notice") {
    return <NoticeRow item={item} showTyping={showTyping} />;
  }
  return null;
});
