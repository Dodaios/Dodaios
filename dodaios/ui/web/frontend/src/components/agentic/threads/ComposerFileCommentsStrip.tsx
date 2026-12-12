import { useEffect, useRef, useState } from "react";
import { ChevronDown, MessageSquareCode, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useSideFileStore } from "@/store/sideFile";
import {
  formatLineRange,
  NO_FILE_COMMENTS,
  shortCommentFileName,
  useFileCommentsStore,
  type FileReviewComment,
} from "../sidePanel/file/fileComments";

/**
 * Reads staged inline file comments for a thread composer and focuses the
 * composer whenever a caller requests it.
 */
export function useComposerFileComments(threadKey: string, onFocusRequested: () => void) {
  const comments = useFileCommentsStore((state) => state.byTarget[threadKey] ?? NO_FILE_COMMENTS);
  const focusNonce = useFileCommentsStore((state) => state.focusNonce[threadKey] ?? 0);
  const lastFocusRef = useRef(focusNonce);
  const onFocusRef = useRef(onFocusRequested);
  onFocusRef.current = onFocusRequested;

  useEffect(() => {
    lastFocusRef.current = useFileCommentsStore.getState().focusNonce[threadKey] ?? 0;
  }, [threadKey]);

  useEffect(() => {
    if (focusNonce === lastFocusRef.current) return;
    lastFocusRef.current = focusNonce;
    onFocusRef.current();
  }, [focusNonce]);

  return comments;
}

/**
 * Compact strip inside `ThreadComposer` listing every inline file comment
 * staged from the side panel's File/Change view. Clicking a comment's file
 * badge jumps right back to that file and line.
 */
export function ComposerFileCommentsStrip({
  comments,
  onRemove,
  onClearAll,
  className,
}: {
  comments: readonly FileReviewComment[];
  onRemove: (commentId: string) => void;
  onClearAll: () => void;
  className?: string;
}) {
  const t = useT();
  const [collapsed, setCollapsed] = useState(false);
  if (comments.length === 0) return null;

  const countLabel =
    comments.length === 1
      ? t("ide_side_panel.file_comments.count_one")
      : fill(t("ide_side_panel.file_comments.count_many"), { count: comments.length });

  const openCommentLocation = (item: FileReviewComment) => {
    useSideFileStore.getState().show({
      path: item.filePath,
      folder: item.folder,
      diff: null,
      fromChat: true,
      line: item.startLine,
      lookupGitDiff: true,
      preferGitDiff: true,
    });
  };

  return (
    <div
      role="region"
      aria-label={t("ide_side_panel.file_comments.strip_label")}
      data-testid="composer-file-comments"
      className={cn("flex flex-col", className)}
    >
      <div className="min-w-0 overflow-hidden rounded-xl border border-border/75 bg-secondary/45 text-xs text-foreground">
        <div className="flex min-w-0 items-center gap-1.5 px-2.5 py-1.5">
          <button
            type="button"
            aria-expanded={!collapsed}
            data-testid="composer-file-comments-toggle"
            onClick={() => setCollapsed((prev) => !prev)}
            className="flex min-w-0 items-center gap-2 rounded-sm text-left transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <MessageSquareCode aria-hidden className="h-3.5 w-3.5 shrink-0 text-blue-500" />
            <span className="min-w-0 truncate font-medium text-foreground">
              {t("ide_side_panel.file_comments.strip_title")}
            </span>
            <span className="shrink-0 rounded-md border border-border/60 bg-background/80 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-muted-foreground">
              {countLabel}
            </span>
          </button>
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-label={t(
              collapsed
                ? "ide_side_panel.file_comments.expand"
                : "ide_side_panel.file_comments.collapse",
            )}
            onClick={() => setCollapsed((prev) => !prev)}
            className="ml-auto inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronDown
              aria-hidden
              className={cn("h-3.5 w-3.5 transition-transform duration-150", !collapsed && "rotate-180")}
            />
          </button>
          <button
            type="button"
            aria-label={t("ide_side_panel.file_comments.clear_all")}
            title={t("ide_side_panel.file_comments.clear_all")}
            data-testid="composer-file-comments-clear"
            onClick={onClearAll}
            className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="h-3 w-3" aria-hidden />
          </button>
        </div>

        {!collapsed && (
          <ul
            data-testid="composer-file-comments-list"
            className="max-h-36 divide-y divide-border/50 overflow-y-auto border-t border-border/60 bg-background/40 scrollbar-jarvis"
          >
            {comments.map((item) => (
              <li
                key={item.id}
                data-testid="composer-file-comment-item"
                className="group flex items-start gap-2 px-2.5 py-1.5 text-xs transition-colors hover:bg-secondary/40"
              >
                <div className="min-w-0 flex-1">
                  <button
                    type="button"
                    data-testid="composer-file-comment-jump"
                    onClick={() => openCommentLocation(item)}
                    title={item.displayPath}
                    className="inline-flex max-w-full items-center gap-1.5 rounded text-left font-mono text-[11px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span className="truncate font-medium text-foreground">
                      {shortCommentFileName(item.displayPath)}
                    </span>
                    <span className="shrink-0 rounded bg-blue-500/15 px-1 py-0.5 text-[10px] font-medium tabular-nums text-blue-400">
                      {formatLineRange(item.startLine, item.endLine, item.side)}
                    </span>
                  </button>
                  <p className="mt-0.5 whitespace-pre-wrap leading-4 text-foreground [overflow-wrap:anywhere]">
                    {item.comment}
                  </p>
                </div>
                <button
                  type="button"
                  aria-label={t("ide_side_panel.file_comments.remove")}
                  title={t("ide_side_panel.file_comments.remove")}
                  data-testid="composer-file-comment-remove"
                  onClick={() => onRemove(item.id)}
                  className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground/60 opacity-70 transition-opacity hover:bg-secondary hover:text-foreground group-hover:opacity-100"
                >
                  <X className="h-3 w-3" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
