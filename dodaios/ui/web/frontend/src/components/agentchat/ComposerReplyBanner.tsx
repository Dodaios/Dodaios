import { Reply, X } from "lucide-react";
import { replyPreviewText, type ReplyTarget } from "./replyQuote";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";

/**
 * Compact pinned reply strip docked above the composer input when the user
 * clicks Reply on an assistant message bubble.
 */
export function ComposerReplyBanner({
  replyTo,
  onClear,
  className,
}: {
  replyTo: ReplyTarget;
  onClear: () => void;
  className?: string;
}) {
  const t = useT();
  const label = replyTo.author
    ? fill(t("agent_chat.replying_to_author"), { author: replyTo.author })
    : t("agent_chat.replying_to");
  const preview = replyPreviewText(replyTo.text, 180);

  return (
    <div
      data-testid="composer-reply-banner"
      className={cn(
        "flex min-w-0 items-center gap-2.5 rounded-xl border-l-2 border-primary/70 bg-secondary/65 px-3 py-2 text-xs",
        className,
      )}
    >
      <Reply className="h-3.5 w-3.5 shrink-0 text-muted-foreground" strokeWidth={1.85} aria-hidden />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-[11px] font-medium leading-tight text-muted-foreground">{label}</span>
        <span
          data-testid="composer-reply-preview"
          className="truncate text-xs leading-snug text-foreground"
        >
          {preview}
        </span>
      </div>
      <button
        type="button"
        onClick={onClear}
        data-testid="composer-reply-dismiss"
        aria-label={t("agent_chat.reply_cancel")}
        title={t("agent_chat.reply_cancel")}
        className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  );
}
