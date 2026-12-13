import { useEffect, useRef, useState } from "react";
import { Bold, Code, FileDiff, Italic, List, MessageSquareCode, Pencil, Trash2 } from "lucide-react";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { formatLineRange, shortCommentFileName, type FileReviewComment } from "./fileComments";

/**
 * GitHub-style inline review comment composer embedded right beneath a code
 * line or docked inside the editor:
 * - Clear line header ("Add a comment on L29")
 * - Write / Preview tabs with Markdown formatting toolbar + "Suggest a change"
 * - Blue-ringed textarea with Enter / Ctrl+Enter to attach and Escape to cancel
 * - Cancel + green primary submit button
 */
export function InlineCommentComposer({
  displayPath,
  startLine,
  endLine,
  side = "new",
  codeForSuggestion = "",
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
  codeForSuggestion?: string;
  initialText?: string;
  submitLabel?: string;
  onSubmit: (comment: string) => void;
  onCancel: () => void;
  className?: string;
}) {
  const t = useT();
  const [text, setText] = useState(initialText);
  const [tab, setTab] = useState<"write" | "preview">("write");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (tab !== "write") return;
    inputRef.current?.focus();
    const len = inputRef.current?.value.length ?? 0;
    inputRef.current?.setSelectionRange(len, len);
  }, [tab]);

  const commit = () => {
    const trimmed = text.trim();
    if (!trimmed) return;
    onSubmit(trimmed);
  };

  const applyFormat = (before: string, after = "", fallback = "") => {
    const box = inputRef.current;
    if (!box) {
      setText((prev) => `${prev}${before}${fallback}${after}`);
      return;
    }
    const start = box.selectionStart ?? text.length;
    const end = box.selectionEnd ?? text.length;
    const selected = text.slice(start, end) || fallback;
    const next = `${text.slice(0, start)}${before}${selected}${after}${text.slice(end)}`;
    setText(next);
    const caretStart = start + before.length;
    const caretEnd = caretStart + selected.length;
    requestAnimationFrame(() => {
      box.focus();
      box.setSelectionRange(caretStart, caretEnd);
    });
  };

  const insertSuggestion = () => {
    const prefix = text.trim().length > 0 ? "\n" : "";
    const block = `${prefix}\`\`\`suggestion\n${codeForSuggestion}\n\`\`\`\n`;
    setText((prev) => `${prev}${block}`);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const lineLabel = formatLineRange(startLine, endLine, side);
  const toolbarButtonClass =
    "inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

  return (
    <div
      data-testid="inline-comment-composer"
      className={cn(
        "mx-3 my-2 overflow-hidden rounded-lg border border-border/85 bg-card font-sans text-xs shadow-md",
        className,
      )}
      onClick={(event) => event.stopPropagation()}
    >
      {/* Header row matching GitHub's "Add a comment on line ..." */}
      <div className="flex items-center justify-between gap-2 px-3 pb-2 pt-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <MessageSquareCode aria-hidden className="h-3.5 w-3.5 shrink-0 text-[#1f6feb]" />
          <span className="truncate text-xs font-semibold text-foreground">
            {fill(t("ide_side_panel.file_comments.header_line"), { line: lineLabel })}
          </span>
        </div>
        <span className="shrink-0 truncate font-mono text-[11px] text-muted-foreground" title={displayPath}>
          {shortCommentFileName(displayPath)}
        </span>
      </div>

      {/* Inner GitHub-style Write / Preview + Toolbar + Textarea container */}
      <div className="mx-3 overflow-hidden rounded-md border border-border/80 bg-background/60">
        <div className="flex flex-wrap items-center justify-between gap-1 border-b border-border/75 bg-secondary/35 px-2 pt-1.5">
          <div role="tablist" className="flex items-center gap-0.5">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "write"}
              data-testid="inline-comment-tab-write"
              onClick={() => setTab("write")}
              className={cn(
                "-mb-px rounded-t-md border px-2.5 py-1 text-xs font-medium transition-colors",
                tab === "write"
                  ? "border-border/80 border-b-background bg-background text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              {t("ide_side_panel.file_comments.write")}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "preview"}
              data-testid="inline-comment-tab-preview"
              onClick={() => setTab("preview")}
              className={cn(
                "-mb-px rounded-t-md border px-2.5 py-1 text-xs font-medium transition-colors",
                tab === "preview"
                  ? "border-border/80 border-b-background bg-background text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              {t("ide_side_panel.file_comments.preview")}
            </button>
          </div>

          {tab === "write" && (
            <div className="flex items-center gap-0.5 pb-1">
              {codeForSuggestion && (
                <button
                  type="button"
                  title={t("ide_side_panel.file_comments.fmt_suggest")}
                  aria-label={t("ide_side_panel.file_comments.fmt_suggest")}
                  data-testid="inline-comment-fmt-suggest"
                  onClick={insertSuggestion}
                  className={toolbarButtonClass}
                >
                  <FileDiff className="h-3.5 w-3.5" aria-hidden />
                </button>
              )}
              <button
                type="button"
                title={t("ide_side_panel.file_comments.fmt_bold")}
                aria-label={t("ide_side_panel.file_comments.fmt_bold")}
                onClick={() => applyFormat("**", "**", "text")}
                className={toolbarButtonClass}
              >
                <Bold className="h-3.5 w-3.5" aria-hidden />
              </button>
              <button
                type="button"
                title={t("ide_side_panel.file_comments.fmt_italic")}
                aria-label={t("ide_side_panel.file_comments.fmt_italic")}
                onClick={() => applyFormat("*", "*", "text")}
                className={toolbarButtonClass}
              >
                <Italic className="h-3.5 w-3.5" aria-hidden />
              </button>
              <button
                type="button"
                title={t("ide_side_panel.file_comments.fmt_code")}
                aria-label={t("ide_side_panel.file_comments.fmt_code")}
                onClick={() => applyFormat("`", "`", "code")}
                className={toolbarButtonClass}
              >
                <Code className="h-3.5 w-3.5" aria-hidden />
              </button>
              <button
                type="button"
                title={t("ide_side_panel.file_comments.fmt_list")}
                aria-label={t("ide_side_panel.file_comments.fmt_list")}
                onClick={() => applyFormat("\n- ", "", "item")}
                className={toolbarButtonClass}
              >
                <List className="h-3.5 w-3.5" aria-hidden />
              </button>
            </div>
          )}
        </div>

        <div className="p-2">
          {tab === "write" ? (
            <textarea
              ref={inputRef}
              rows={3}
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
              className="block min-h-[84px] w-full resize-y rounded-md border border-border/75 bg-background px-2.5 py-2 text-[13px] leading-5 text-foreground placeholder:text-muted-foreground focus-visible:border-[#1f6feb] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1f6feb]/35"
            />
          ) : (
            <div
              data-testid="inline-comment-preview"
              className="min-h-[84px] rounded-md border border-border/50 bg-background/50 px-2.5 py-2 text-xs leading-5 text-foreground"
            >
              {text.trim() ? (
                <ReactMarkdown
                  skipHtml
                  remarkPlugins={[remarkGfm]}
                  components={{
                    // A draft shows formatting without opening resources or invoking chat tools.
                    a: ({ children }) => <span className="underline">{children}</span>,
                    img: ({ alt }) => <span>{alt}</span>,
                  }}
                >
                  {text}
                </ReactMarkdown>
              ) : (
                <span className="text-muted-foreground">{t("ide_side_panel.file_comments.nothing_to_preview")}</span>
              )}
            </div>
          )}
          <p className="mt-1.5 text-[11px] text-muted-foreground/80">
            {t("ide_side_panel.file_comments.hint_keys")}
          </p>
        </div>
      </div>

      {/* Footer action bar */}
      <div className="flex items-center justify-end gap-2 px-3 py-2.5">
        <button
          type="button"
          data-testid="inline-comment-cancel"
          onClick={onCancel}
          className="rounded-md border border-border/80 bg-secondary/50 px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t("common.cancel")}
        </button>
        <button
          type="button"
          data-testid="inline-comment-submit"
          disabled={!text.trim()}
          onClick={commit}
          className="rounded-md bg-[#238636] px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-[#2ea043] disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2ea043]"
        >
          {submitLabel ?? t("ide_side_panel.file_comments.add")}
        </button>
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
      className="group mx-3 my-1.5 flex items-start gap-2 rounded-lg border border-border/80 border-l-2 border-l-[#1f6feb] bg-card px-3 py-2 font-sans text-xs text-foreground shadow-sm"
      onClick={(event) => event.stopPropagation()}
    >
      <span className="mt-0.5 shrink-0 rounded bg-[#1f6feb]/15 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-[#58a6ff]">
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
