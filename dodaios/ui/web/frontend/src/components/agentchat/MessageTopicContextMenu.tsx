import { useEffect, useRef } from "react";
import { Check, Tag } from "lucide-react";

import { useT } from "@/i18n";
import type { ChatTopic } from "@/lib/chatTopicsApi";
import { cn } from "@/lib/utils";

export interface MessageTopicContextMenuProps {
  x: number;
  y: number;
  turnId: string;
  topics: readonly ChatTopic[];
  assignedTopicId?: string;
  onAssign: (turnId: string, topicId: string | null) => void;
  onClose: () => void;
}

/**
 * Right-click context menu for reassigning a message/turn to a chat topic
 * (integrates with Lote 5's per-session topic model).
 */
export function MessageTopicContextMenu({
  x,
  y,
  turnId,
  topics,
  assignedTopicId,
  onAssign,
  onClose,
}: MessageTopicContextMenuProps) {
  const t = useT();
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        onClose();
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  if (topics.length === 0) return null;

  return (
    <div
      ref={menuRef}
      role="menu"
      data-testid="message-topic-context-menu"
      aria-label={t("agent_chat.topic_context_reassign")}
      style={{ top: y, left: x }}
      className="fixed z-50 min-w-[180px] rounded-lg border border-border bg-popover p-1 text-xs text-popover-foreground shadow-lg"
    >
      <div className="flex items-center gap-1.5 px-2 py-1 font-medium text-muted-foreground">
        <Tag className="h-3 w-3 shrink-0" aria-hidden />
        <span>{t("agent_chat.topic_context_reassign")}</span>
      </div>
      <button
        type="button"
        role="menuitem"
        data-testid="topic-context-option-none"
        onClick={() => {
          onAssign(turnId, null);
          onClose();
        }}
        className={cn(
          "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-secondary",
          !assignedTopicId && "font-medium text-foreground",
        )}
      >
        <span>{t("agent_chat.topics_unassigned")}</span>
        {!assignedTopicId && <Check className="h-3 w-3 shrink-0 text-primary" aria-hidden />}
      </button>
      {topics.map((topic) => {
        const selected = assignedTopicId === topic.topic_id;
        return (
          <button
            key={topic.topic_id}
            type="button"
            role="menuitem"
            data-testid={`topic-context-option-${topic.topic_id}`}
            onClick={() => {
              onAssign(turnId, topic.topic_id);
              onClose();
            }}
            className={cn(
              "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-secondary",
              selected && "font-medium text-foreground",
            )}
          >
            <span className="truncate">{topic.name}</span>
            {selected && <Check className="h-3 w-3 shrink-0 text-primary" aria-hidden />}
          </button>
        );
      })}
    </div>
  );
}
