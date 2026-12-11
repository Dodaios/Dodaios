import { useEffect, useRef, useState } from "react";
import { Pencil, Trash2 } from "lucide-react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { formatLineRange, shortCommentFileName, type FileReviewComment } from "./fileComments";

/**
 * Inline GitHub-style comment composer embedded right below a code line or
 * docked inside the editor. Enter submits (Shift+Enter adds a newline) and
 * Escape cancels.
 */
export function InlineCommentComposer({
  displayPath,
  startLine,
  endLine,
  side = "new",
  initialText = "",
  submitLabel,
  onSubmit,
  onCancel,
  className,
}: {
  displayPath: string;
  startLine: number;
  endLine: number;
  side?: "new" | "old";
  initialText?: string;
  submitLabel?: string;
  onSubmit: (comment: string) => void;
  onCancel: () => void;
  className?: string;
}) {
  const t = useT();
  const [text, setText] = useState(initialText);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
    const len = inputRef.current?.value.length ?? 0;
    inputRef.current?.setSelectionRange(len, len);
  }, []);

  const commit = () => {
    const trimmed = text.trim();
    if (!trimmed) return;
    onSubmit(trimmed);
  };

  return (
    <div
      data-testid="inline-comment-composer"
      className={cn(
        "my-1.5 mx-3 overflow-hidden rounded-lg border border-blue-500/45 bg-card font-sans text-xs shadow-sm",
        className,
      )}
      onClick={(event) => event.stopPropagation()}
    >
      <div className="flex items-center gap-2 border-b border-border/60 bg-secondary/40 px-2.5 py-1 text-[11px] text-muted-foreground">
        <span className="truncate font-mono font-medium text-foreground">
          {shortCommentFileName(displayPath)}
        </span>
        <span className="shrink-0 rounded bg-blue-500/15 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-blue-400">
          {formatLineRange(startLine, endLine, side)}
        </span>
      </div>
      <div className="p-2">
        <textarea
          ref={inputRef}
          rows={2}
          value={text}
          data-testid="inline-comment-input"
          aria-label={t("ide_side_panel.file_comments.placeholder")}
          placeholder={t("ide_side_panel.file_comments.placeholder")}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              event.stopPropagation();
              onCancel();
            } else if (event.key === "Enter" && (!event.shiftKey || event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              event.stopPropagation();
              commit();
            }
          }}
          className="block w-full resize-none rounded-md border border-border/70 bg-background/70 px-2.5 py-1.5 text-xs leading-5 text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
        />
        <div className="mt-2 flex items-center justify-end gap-1.5">
          <button
            type="button"
            data-testid="inline-comment-cancel"
            onClick={onCancel}
            className="rounded-md px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("common.cancel")}
          </button>
          <button
            type="button"
            data-testid="inline-comment-submit"
            disabled={!text.trim()}
            onClick={commit}
            className="rounded-md bg-blue-600 px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-blue-500 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
          >
            {submitLabel ?? t("ide_side_panel.file_comments.add")}
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * Saved inline review comment card displayed directly beneath the commented
 * line in the diff, with inline editing and deletion.
 */
export function InlineCommentCard({
  item,
  onUpdate,
  onRemove,
}: {
  item: FileReviewComment;
  onUpdate: (comment: string) => void;
  onRemove: () => void;
}) {
  const t = useT();
  const [editing, setEditing] = useState(false);

  if (editing) {
    return (
      <InlineCommentComposer
        displayPath={item.displayPath}
        startLine={item.startLine}
        endLine={item.endLine}
        side={item.side}
        initialText={item.comment}
        submitLabel={t("common.save")}
        onSubmit={(next) => {
          onUpdate(next);
          setEditing(false);
        }}
        onCancel={() => setEditing(false)}
      />
    );
  }

  return (
    <div
      data-testid="inline-comment-card"
      className="group my-1.5 mx-3 flex items-start gap-2 rounded-lg border border-border/75 border-l-2 border-l-blue-500 bg-secondary/45 px-2.5 py-1.5 font-sans text-xs text-foreground"
      onClick={(event) => event.stopPropagation()}
    >
      <span className="mt-0.5 shrink-0 rounded bg-blue-500/15 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-blue-400">
        {formatLineRange(item.startLine, item.endLine, item.side)}
      </span>
      <p className="min-w-0 flex-1 whitespace-pre-wrap leading-5 text-foreground [overflow-wrap:anywhere]">
        {item.comment}
      </p>
      <div className="flex shrink-0 items-center gap-0.5 opacity-75 transition-opacity group-hover:opacity-100">
        <button
          type="button"
          aria-label={t("ide_side_panel.file_comments.edit")}
          title={t("ide_side_panel.file_comments.edit")}
          data-testid="inline-comment-edit"
          onClick={() => setEditing(true)}
          className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Pencil className="h-3 w-3" aria-hidden />
        </button>
        <button
          type="button"
          aria-label={t("ide_side_panel.file_comments.remove")}
          title={t("ide_side_panel.file_comments.remove")}
          data-testid="inline-comment-remove"
          onClick={onRemove}
          className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-secondary hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Trash2 className="h-3 w-3" aria-hidden />
        </button>
      </div>
    </div>
  );
}
