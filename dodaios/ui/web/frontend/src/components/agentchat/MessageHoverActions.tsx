import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Copy, Hash, MoreHorizontal, Reply } from "lucide-react";
import { useAgentChat, useAgentChatApi } from "./AgentChatStoreContext";
import { setComposerReplyTo } from "./composerDrafts";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

async function writeClipboardText(value: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch {
    // Fall through to legacy selection copy when clipboard permission is denied.
  }
  try {
    const area = document.createElement("textarea");
    area.value = value;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export interface MessageHoverActionsProps {
  /** Raw text/markdown of the assistant bubble. */
  text: string;
  /** Optional message or block identifier (enables Copy ID in the menu). */
  messageId?: string;
  /** Optional author label shown in the composer's reply banner. */
  author?: string;
  /** Optional custom reply handler; defaults to pinning onto the active chat composer. */
  onReply?: () => void;
  className?: string;
}

/**
 * Floating side action rail revealed on hover/focus beside an assistant message
 * bubble: Reply (pins the message onto the composer for the next prompt) and a
 * More menu (Copy text, Copy ID).
 */
export function MessageHoverActions({
  text,
  messageId,
  author,
  onReply,
  className,
}: MessageHoverActionsProps) {
  const t = useT();
  const store = useAgentChatApi();
  const activeSessionId = useAgentChat((s) => s.activeSessionId);
  const [menuOpen, setMenuOpen] = useState(false);
  const [copiedKind, setCopiedKind] = useState<"text" | "id" | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    return () => {
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);

  const handleReply = useCallback(() => {
    setMenuOpen(false);
    if (onReply) {
      onReply();
      return;
    }
    setComposerReplyTo(store, activeSessionId, {
      id: messageId,
      text,
      author,
    });
  }, [activeSessionId, author, messageId, onReply, store, text]);

  const handleCopy = useCallback(async (value: string, kind: "text" | "id") => {
    const ok = await writeClipboardText(value);
    if (ok) {
      setCopiedKind(kind);
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopiedKind(null), 1500);
    }
    setMenuOpen(false);
  }, []);

  const visible = menuOpen || copiedKind !== null;

  return (
    <div
      ref={wrapRef}
      data-testid="message-hover-actions"
      data-open={menuOpen ? "true" : undefined}
      className={cn(
        "relative flex shrink-0 items-center gap-0.5 self-center transition-opacity duration-150",
        visible
          ? "pointer-events-auto opacity-100"
          : "pointer-events-none opacity-0 group-hover/bubble:pointer-events-auto group-hover/bubble:opacity-100 group-focus-within/bubble:pointer-events-auto group-focus-within/bubble:opacity-100",
        className,
      )}
    >
      <button
        type="button"
        onClick={handleReply}
        data-testid="message-action-reply"
        title={t("agent_chat.message_reply")}
        aria-label={t("agent_chat.message_reply")}
        className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Reply className="h-[15px] w-[15px]" strokeWidth={1.85} aria-hidden />
      </button>

      <div className="relative">
        <button
          type="button"
          onClick={() => setMenuOpen((open) => !open)}
          data-testid="message-action-more"
          title={t("agent_chat.message_more")}
          aria-label={t("agent_chat.message_more")}
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          className={cn(
            "inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            menuOpen && "bg-secondary text-foreground",
          )}
        >
          {copiedKind ? (
            <Check className="h-[15px] w-[15px] text-success" strokeWidth={2} aria-hidden />
          ) : (
            <MoreHorizontal className="h-[15px] w-[15px]" strokeWidth={1.85} aria-hidden />
          )}
        </button>

        {menuOpen && (
          <div
            role="menu"
            data-testid="message-action-menu"
            aria-label={t("agent_chat.message_more")}
            className="absolute left-0 top-full z-30 mt-1 min-w-[152px] rounded-xl border border-border bg-popover p-1 text-popover-foreground shadow-lg"
          >
            <button
              type="button"
              role="menuitem"
              data-testid="message-action-copy"
              onClick={() => void handleCopy(text, "text")}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs font-medium text-foreground transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none"
            >
              {copiedKind === "text" ? (
                <Check className="h-3.5 w-3.5 shrink-0 text-success" aria-hidden />
              ) : (
                <Copy className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
              )}
              <span>{copiedKind === "text" ? t("agent_chat.message_copied") : t("agent_chat.message_copy")}</span>
            </button>
            {messageId ? (
              <button
                type="button"
                role="menuitem"
                data-testid="message-action-copy-id"
                onClick={() => void handleCopy(messageId, "id")}
                className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs font-medium text-foreground transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none"
              >
                {copiedKind === "id" ? (
                  <Check className="h-3.5 w-3.5 shrink-0 text-success" aria-hidden />
                ) : (
                  <Hash className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                )}
                <span>{copiedKind === "id" ? t("agent_chat.message_copied") : t("agent_chat.message_copy_id")}</span>
              </button>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
}
