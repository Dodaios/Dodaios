import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Check, Copy, MoreHorizontal, Quote, Reply, Smile } from "lucide-react";

import type { ReplyToPayload } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";

export interface ReplyReference {
  /** Stable identifier of the referenced message bubble. */
  messageId: string;
  /** Who sent the referenced message. */
  author: "assistant" | "user";
  /** Full text of the referenced message sent as context to Dodaios. */
  text: string;
  /** Cleaned compact preview shown in the composer and chat reply chip. */
  excerpt: string;
}

export const QUICK_REACTIONS = ["👍", "❤️", "😂", "😮", "🔥", "🎉"] as const;

const MAX_EXCERPT_CHARS = 180;
const REACTION_STORAGE_PREFIX = "dodaios-chat-reactions:";

/** Produce a clean single-line UI preview from raw message / markdown text. */
export function makeReplyExcerpt(raw: string, limit = MAX_EXCERPT_CHARS): string {
  const cleaned = raw
    .replace(/```[\s\S]*?```/g, " [code] ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/(^|\s)[#>*_~]+(?=\s|$)/g, "$1")
    .replace(/[*_~`]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return "";
  if (cleaned.length <= limit) return cleaned;
  return `${cleaned.slice(0, limit - 1).trimEnd()}…`;
}

export function buildReplyReference(
  messageId: string,
  author: "assistant" | "user",
  text: string,
): ReplyReference {
  const cleanText = text.trim();
  const excerpt = makeReplyExcerpt(cleanText) || cleanText.slice(0, MAX_EXCERPT_CHARS);
  return { messageId, author, text: cleanText, excerpt };
}

export function toReplyPayload(ref: ReplyReference): ReplyToPayload {
  return {
    message_id: ref.messageId,
    author: ref.author,
    text: ref.text,
    excerpt: ref.excerpt,
  };
}

export function formatAsMarkdownQuote(text: string): string {
  return text
    .trim()
    .split(/\r?\n/)
    .map((line) => (line.length > 0 ? `> ${line}` : ">"))
    .join("\n");
}

/** Reliable clipboard write with textarea fallback for desktop WebViews. */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to execCommand fallback below.
  }
  if (typeof document === "undefined") return false;
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    area.style.pointerEvents = "none";
    document.body.appendChild(area);
    area.select();
    const ok = typeof document.execCommand === "function" && document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export type ReactionMap = Record<string, string[]>;

export function loadStoredReactions(sessionId: string | null): ReactionMap {
  if (!sessionId || typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(`${REACTION_STORAGE_PREFIX}${sessionId}`);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object") return {};
    const out: ReactionMap = {};
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (Array.isArray(v)) {
        const emojis = v.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
        if (emojis.length > 0) out[k] = emojis;
      }
    }
    return out;
  } catch {
    return {};
  }
}

export function saveStoredReactions(sessionId: string | null, reactions: ReactionMap): void {
  if (!sessionId || typeof window === "undefined") return;
  try {
    const key = `${REACTION_STORAGE_PREFIX}${sessionId}`;
    if (Object.keys(reactions).length === 0) {
      window.localStorage.removeItem(key);
    } else {
      window.localStorage.setItem(key, JSON.stringify(reactions));
    }
  } catch {
    // Ignore quota / private-storage errors cleanly.
  }
}

export interface DodaiosMessageActionsContextValue {
  onReply: (ref: ReplyReference) => void;
  reactions: ReactionMap;
  onToggleReaction: (messageId: string, emoji: string) => void;
  onJumpToMessage: (messageId: string) => void;
}

const DEFAULT_ACTIONS_CONTEXT: DodaiosMessageActionsContextValue = {
  onReply: () => undefined,
  reactions: {},
  onToggleReaction: () => undefined,
  onJumpToMessage: () => undefined,
};

const DodaiosMessageActionsContext = createContext<DodaiosMessageActionsContextValue>(
  DEFAULT_ACTIONS_CONTEXT,
);

export function DodaiosMessageActionsProvider({
  value,
  children,
}: {
  value: DodaiosMessageActionsContextValue;
  children: ReactNode;
}) {
  return (
    <DodaiosMessageActionsContext.Provider value={value}>
      {children}
    </DodaiosMessageActionsContext.Provider>
  );
}

export function useDodaiosMessageActions(): DodaiosMessageActionsContextValue {
  return useContext(DodaiosMessageActionsContext);
}

export interface MessageHoverActionsProps {
  messageId: string;
  author: "assistant" | "user";
  text: string;
  /** Which side of the message bubble this bar sits on. */
  side: "left" | "right";
}

/**
 * Compact 3-button hover action cluster positioned beside each chat bubble:
 *  1. Smile — quick emoji reaction picker
 *  2. Reply — left-pointing curved arrow to quote/reply in the composer
 *  3. MoreHorizontal — dropdown menu (Copy message, Reply, Copy as quote)
 */
export function MessageHoverActions({
  messageId,
  author,
  text,
  side,
}: MessageHoverActionsProps) {
  const { onReply, reactions, onToggleReaction } = useDodaiosMessageActions();
  const [openMenu, setOpenMenu] = useState<"none" | "reactions" | "more">("none");
  const [openDown, setOpenDown] = useState(false);
  const [copied, setCopied] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  const toggleMenu = useCallback((next: "reactions" | "more") => {
    setOpenMenu((prev) => {
      if (prev === next) return "none";
      const rect = rootRef.current?.getBoundingClientRect();
      setOpenDown(Boolean(rect && rect.top > 0 && rect.top < 160));
      return next;
    });
  }, []);

  const activeReactions = reactions[messageId] ?? [];

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (openMenu === "none") return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpenMenu("none");
      }
    };
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setOpenMenu("none");
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenu]);

  const markCopied = useCallback(() => {
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => {
      setCopied(false);
      copyTimerRef.current = null;
    }, 1400);
  }, []);

  const handleReply = useCallback(() => {
    setOpenMenu("none");
    onReply(buildReplyReference(messageId, author, text));
  }, [author, messageId, onReply, text]);

  const handleCopy = useCallback(async () => {
    setOpenMenu("none");
    const ok = await copyTextToClipboard(text);
    if (ok) markCopied();
  }, [markCopied, text]);

  const handleCopyQuote = useCallback(async () => {
    setOpenMenu("none");
    const ok = await copyTextToClipboard(formatAsMarkdownQuote(text));
    if (ok) markCopied();
  }, [markCopied, text]);

  const isOpen = openMenu !== "none";

  return (
    <div
      ref={rootRef}
      data-testid="dodaios-message-actions"
      data-side={side}
      data-open={isOpen ? "true" : undefined}
      data-copied={copied ? "true" : undefined}
      className={cn(
        "dodaios-msg-actions relative flex shrink-0 items-center gap-0.5 rounded-full px-1 py-0.5",
        isOpen && "dodaios-msg-actions-open",
      )}
    >
      <button
        type="button"
        onClick={() => toggleMenu("reactions")}
        aria-label="Add reaction"
        aria-expanded={openMenu === "reactions"}
        aria-haspopup="menu"
        title="Add reaction"
        data-testid="dodaios-action-react"
        className={cn(
          "dodaios-msg-action-btn",
          openMenu === "reactions" && "bg-secondary text-foreground",
        )}
      >
        <Smile className="h-[15px] w-[15px]" strokeWidth={1.85} aria-hidden />
      </button>

      <button
        type="button"
        onClick={handleReply}
        aria-label="Reply to message"
        title="Reply"
        data-testid="dodaios-action-reply"
        className="dodaios-msg-action-btn"
      >
        <Reply className="h-[15px] w-[15px]" strokeWidth={1.85} aria-hidden />
      </button>

      <button
        type="button"
        onClick={() => toggleMenu("more")}
        aria-label="More actions"
        aria-expanded={openMenu === "more"}
        aria-haspopup="menu"
        title={copied ? "Copied" : "More actions"}
        data-testid="dodaios-action-more"
        className={cn(
          "dodaios-msg-action-btn",
          openMenu === "more" && "bg-secondary text-foreground",
        )}
      >
        {copied ? (
          <Check className="h-[15px] w-[15px] text-emerald-500" strokeWidth={2.1} aria-hidden />
        ) : (
          <MoreHorizontal className="h-[15px] w-[15px]" strokeWidth={1.85} aria-hidden />
        )}
      </button>

      {openMenu === "reactions" && (
        <div
          role="menu"
          aria-label="Quick reactions"
          data-testid="dodaios-reaction-picker"
          className={cn(
            "dodaios-msg-popover absolute left-1/2 z-30 flex -translate-x-1/2 items-center gap-0.5 rounded-full border border-border/80 bg-popover px-1.5 py-1 shadow-lg",
            openDown ? "top-full mt-1.5" : "bottom-full mb-1.5",
          )}
        >
          {QUICK_REACTIONS.map((emoji) => {
            const selected = activeReactions.includes(emoji);
            return (
              <button
                key={emoji}
                type="button"
                role="menuitem"
                aria-label={`React with ${emoji}`}
                aria-pressed={selected}
                data-testid={`dodaios-reaction-option-${emoji}`}
                onClick={() => {
                  onToggleReaction(messageId, emoji);
                  setOpenMenu("none");
                }}
                className={cn(
                  "inline-flex h-7 w-7 items-center justify-center rounded-full text-[15px] transition-transform hover:scale-110 hover:bg-secondary",
                  selected && "bg-secondary ring-1 ring-border",
                )}
              >
                {emoji}
              </button>
            );
          })}
        </div>
      )}

      {openMenu === "more" && (
        <div
          role="menu"
          aria-label="Message actions"
          data-testid="dodaios-message-more-menu"
          className={cn(
            "dodaios-msg-popover absolute left-1/2 z-30 flex min-w-[164px] -translate-x-1/2 flex-col rounded-xl border border-border/80 bg-popover p-1 text-xs text-popover-foreground shadow-lg",
            openDown ? "top-full mt-1.5" : "bottom-full mb-1.5",
          )}
        >
          <button
            type="button"
            role="menuitem"
            data-testid="dodaios-more-copy"
            onClick={() => void handleCopy()}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-secondary"
          >
            <Copy className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span>Copy message</span>
          </button>
          <button
            type="button"
            role="menuitem"
            data-testid="dodaios-more-reply"
            onClick={handleReply}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-secondary"
          >
            <Reply className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span>Reply</span>
          </button>
          <button
            type="button"
            role="menuitem"
            data-testid="dodaios-more-copy-quote"
            onClick={() => void handleCopyQuote()}
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-secondary"
          >
            <Quote className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span>Copy as quote</span>
          </button>
        </div>
      )}
    </div>
  );
}

/** Interactive reaction chips rendered cleanly underneath a reacted message bubble. */
export function MessageReactionChips({
  messageId,
  align,
}: {
  messageId: string;
  align: "left" | "right";
}) {
  const { reactions, onToggleReaction } = useDodaiosMessageActions();
  const list = reactions[messageId];
  if (!list || list.length === 0) return null;

  return (
    <div
      data-testid="dodaios-message-reactions"
      className={cn(
        "mt-1 flex flex-wrap items-center gap-1",
        align === "right" ? "justify-end" : "justify-start",
      )}
    >
      {list.map((emoji) => (
        <button
          key={emoji}
          type="button"
          onClick={() => onToggleReaction(messageId, emoji)}
          aria-label={`Remove ${emoji} reaction`}
          data-testid={`dodaios-reaction-chip-${emoji}`}
          className="inline-flex items-center gap-1 rounded-full border border-border/75 bg-card/90 px-2 py-0.5 text-xs leading-none shadow-sm transition-colors hover:bg-secondary"
        >
          <span>{emoji}</span>
        </button>
      ))}
    </div>
  );
}
