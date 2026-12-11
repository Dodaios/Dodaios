import { memo, useMemo, useState } from "react";
import { FileText, ImageIcon } from "lucide-react";

import { ChatMarkdown, MediaPreview, mediaKind } from "@/components/agentchat/ChatMarkdown";
import { sentPreviewFor } from "@/components/agentchat/sentPreviews";
import { ApprovalRequestCard } from "@/components/agentchat/ApprovalRequestCard";
import { CallRecap } from "@/components/agentchat/CallRecap";
import { CredentialCard } from "@/components/agentchat/CredentialCard";
import { QuestionCard } from "@/components/agentchat/QuestionCard";
import {
  STEER_PREFIX,
  type ErrorItem,
  type NoticeItem,
  type TextBlock,
  type TimelineItem,
  type ToolBlock,
  type TurnBlock,
  type TurnItem,
  type UserAttachment,
  type UserItem,
} from "@/components/agentchat/reduce";
import type { ApprovalDecision, ApprovalRuleChoice, PlanReviewPayload } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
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

function AttachmentList({ attachments }: { attachments: readonly UserAttachment[] }) {
  if (!attachments.length) return null;
  return (
    <div className="mb-2 flex flex-wrap justify-end gap-2">
      {attachments.map((att, idx) => {
        const kind = att.url ? mediaKind(att.url) : null;
        if (att.url && (att.kind === "image" || kind === "image")) {
          const displaySrc = sentPreviewFor(att.name, att.url) ?? att.url;
          return (
            <div key={`${att.name}-${idx}`} className="overflow-hidden rounded-2xl border border-border/60">
              <MediaPreview src={displaySrc} label={att.name || "image"} kind="image" eager />
            </div>
          );
        }
        return (
          <div
            key={`${att.name}-${idx}`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border/60 bg-card/70 px-2.5 py-1 text-xs text-muted-foreground"
          >
            {kind === "image" ? (
              <ImageIcon className="h-3.5 w-3.5 shrink-0" aria-hidden />
            ) : (
              <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden />
            )}
            <span className="max-w-[200px] truncate">{att.name || "Attachment"}</span>
          </div>
        );
      })}
    </div>
  );
}

/** Right-aligned muted chat bubble with automatic Show more / Show less. */
const UserBubble = memo(function UserBubble({
  text,
  attachments,
}: {
  text: string;
  attachments?: readonly UserAttachment[];
}) {
  const collapsible = useMemo(() => isLongUserMessage(text), [text]);
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="flex w-full flex-col items-end" data-testid="dodaios-user-message">
      {attachments && attachments.length > 0 && <AttachmentList attachments={attachments} />}
      {text.trim().length > 0 && (
        <div className="dodaios-user-bubble">
          <div
            className={cn(
              "whitespace-pre-wrap",
              collapsible && !expanded && "dodaios-user-bubble-clamped",
            )}
            data-testid="dodaios-user-text"
          >
            {text}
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
      )}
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

const TurnView = memo(function TurnView({
  turn,
  onDecide,
}: {
  turn: TurnItem;
  onDecide: DodaiosDecide;
}) {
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

  const showWorkingStatus = live && interactiveTools.length === 0;

  if (!showWorkingStatus && segments.length === 0 && interactiveTools.length === 0 && !turn.error) {
    return null;
  }

  return (
    <div className="flex w-full flex-col gap-1.5" data-testid="dodaios-turn" data-status={turn.status}>
      {segments.map((seg, idx) => {
        if (seg.kind === "steer") {
          return (
            <div key={seg.key} className="my-2.5">
              <UserBubble text={seg.block.text} attachments={seg.block.attachments} />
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
        return (
          <div key={seg.key} className="flex w-full justify-start" data-testid="dodaios-assistant-message">
            <div
              className="dodaios-assistant-bubble dodaios-prose"
              data-group-pos={groupPos}
              data-testid="dodaios-assistant-prose"
            >
              <ChatMarkdown text={seg.block.text} />
            </div>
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
        <DodaiosWorkingStatus blocks={turn.blocks} testId="dodaios-turn-thinking" />
      )}

      {turn.error && (
        <div
          role="alert"
          className="max-w-[82%] rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"
          data-testid="dodaios-turn-error"
        >
          {turn.error}
        </div>
      )}
    </div>
  );
});

function NoticeRow({ item }: { item: NoticeItem }) {
  if (item.kind === "approval_request") {
    return <ApprovalRequestCard item={item} />;
  }
  if (item.kind === "call_recap") {
    return <CallRecap item={item} />;
  }
  if (!item.text) return null;
  return (
    <div className="py-1 text-xs text-muted-foreground" data-testid="dodaios-notice">
      {item.text}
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
}

export const DodaiosMessageRow = memo(function DodaiosMessageRow({
  item,
  onDecide,
}: DodaiosMessageRowProps) {
  if (item.type === "user") {
    const userItem: UserItem = item;
    if (userItem.origin === "control" || userItem.origin === "background") return null;
    return <UserBubble text={userItem.text} attachments={userItem.attachments} />;
  }
  if (item.type === "turn") {
    return <TurnView turn={item} onDecide={onDecide} />;
  }
  if (item.type === "error") {
    return <ErrorRow item={item} />;
  }
  if (item.type === "notice") {
    return <NoticeRow item={item} />;
  }
  return null;
});
