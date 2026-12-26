import { Fragment, useEffect, useRef, useState } from "react";
import { Plus, UnfoldVertical } from "lucide-react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { DiffHunk, DiffLine } from "./explorerApi";
import type { FileReviewComment } from "../file/fileComments";
import { InlineCommentCard, InlineCommentComposer } from "../file/InlineCommentBox";

export interface DiffReviewConfig {
  displayPath: string;
  comments: readonly FileReviewComment[];
  onAddComment: (input: {
    startLine: number;
    endLine: number;
    side: "new" | "old";
    codeSnippet: string;
    comment: string;
  }) => void;
  onUpdateComment: (commentId: string, comment: string) => void;
  onRemoveComment: (commentId: string) => void;
}

interface RowMeta {
  hunkIndex: number;
  rowIndex: number;
  line: DiffLine;
  /** 1-based file line number when known, or 0 for unplaced diff lines without line numbers. */
  lineNo: number;
  hasLineNo: boolean;
  side: "new" | "old";
}

function lineIdentity(line: DiffLine): { lineNo: number; hasLineNo: boolean; side: "new" | "old" } {
  if (line.kind === "del") {
    return line.old_no !== null
      ? { lineNo: line.old_no, hasLineNo: true, side: "old" }
      : { lineNo: 0, hasLineNo: false, side: "old" };
  }
  if (line.new_no !== null) {
    return { lineNo: line.new_no, hasLineNo: true, side: "new" };
  }
  if (line.old_no !== null) {
    return { lineNo: line.old_no, hasLineNo: true, side: "old" };
  }
  return { lineNo: 0, hasLineNo: false, side: "new" };
}

// Pair replacement lines in the grid, retaining original indices for comments.
function displayRows(lines: DiffLine[], split: boolean) {
  const rows = lines.map((line, row) => ({ line, row, column: !split ? "" : line.kind === "ctx" ? "both" : line.kind === "del" ? "old" : "new" }));
  if (!split) return rows;
  const result: typeof rows = [];
  for (let i = 0; i < rows.length;) {
    if (rows[i].column === "both") { result.push(rows[i++]); continue; }
    const start = i;
    while (rows[i]?.column === "old") i++;
    const middle = i;
    while (rows[i]?.column === "new") i++;
    for (let j = 0; j < Math.max(middle - start, i - middle); j++) {
      if (start + j < middle) result.push(rows[start + j]);
      if (middle + j < i) result.push(rows[middle + j]);
    }
  }
  return result;
}

function buildSnippet(rows: readonly RowMeta[], startIdx: number, endIdx: number): string {
  const lo = Math.min(startIdx, endIdx);
  const hi = Math.max(startIdx, endIdx);
  return rows
    .slice(lo, hi + 1)
    .slice(0, 12)
    .map((entry) => (entry.hasLineNo ? `${entry.lineNo} | ${entry.line.text}` : entry.line.text))
    .join("\n");
}

/**
 * A unified diff, read top to bottom: removed lines red, added lines green,
 * unchanged context in the body ink, with both line numbers in the gutter.
 * A long line wraps beside its gutter instead of making the view scroll
 * sideways, so a narrow panel still shows every line whole.
 *
 * When `review` is supplied, hovering any numbered line reveals a blue "+"
 * button in the gutter (click for one line, drag or Shift+click for a range)
 * to leave inline comments that stage directly in the active thread composer.
 */
export function DiffView({
  hunks,
  review,
  onEditLine,
  wrap = true,
  split = false,
  colors,
  onExpandContext,
}: {
  /** Makes each hidden-lines separator a button that reveals the whole file; gets the first line below it. */
  onExpandContext?: (line: number | null) => void;
  wrap?: boolean;
  split?: boolean;
  colors?: readonly (readonly { content: string; color?: string }[])[];
  hunks: DiffHunk[];
  review?: DiffReviewConfig;
  /** Double-clicking a line opens the editable file at that line (when the file can be edited). */
  onEditLine?: (line: { lineNo: number | null; text: string }) => void;
}) {
  const t = useT();
  const [draftRange, setDraftRange] = useState<{ startIdx: number; endIdx: number } | null>(null);
  const [dragging, setDragging] = useState<{ anchorIdx: number; currentIdx: number } | null>(null);
  const lastClickedIdxRef = useRef<number | null>(null);

  // Flatten all diff rows so drag/Shift-click range selection works seamlessly on numbered and unplaced hunks alike.
  const flatRows: RowMeta[] = [];
  const rowIndexMap = new Map<string, number>();
  hunks.forEach((hunk, hunkIndex) => {
    hunk.lines.forEach((line, rowIndex) => {
      const id = lineIdentity(line);
      const flatIdx = flatRows.length;
      flatRows.push({ hunkIndex, rowIndex, line, lineNo: id.lineNo, hasLineNo: id.hasLineNo, side: id.side });
      rowIndexMap.set(`${hunkIndex}:${rowIndex}`, flatIdx);
    });
  });

  useEffect(() => {
    if (!dragging) return;
    const finish = () => {
      setDraftRange({
        startIdx: Math.min(dragging.anchorIdx, dragging.currentIdx),
        endIdx: Math.max(dragging.anchorIdx, dragging.currentIdx),
      });
      setDragging(null);
    };
    window.addEventListener("mouseup", finish);
    return () => window.removeEventListener("mouseup", finish);
  }, [dragging]);

  const activeRange = dragging
    ? { startIdx: Math.min(dragging.anchorIdx, dragging.currentIdx), endIdx: Math.max(dragging.anchorIdx, dragging.currentIdx) }
    : draftRange;

  let markedFirstChange = false;
  return (
    <div data-testid="explorer-diff" className="font-mono text-[12px] leading-[1.55]">
      {hunks.map((hunk, index) => (
        <div key={`${hunk.header}-${index}`}>
          {hunk.header && (onExpandContext
            ? <button type="button" data-testid="diff-expand-context"
              onClick={() => onExpandContext(hunk.lines.find((line) => line.new_no !== null)?.new_no ?? null)}
              title={t("ide_side_panel.changes_review.full_file")}
              className="sticky top-0 z-[1] flex w-full items-center gap-1.5 border-y border-border/60 bg-muted/80 px-3 py-1 text-left text-[11px] text-muted-foreground backdrop-blur-sm hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
              <UnfoldVertical className="h-3 w-3 shrink-0" aria-hidden />{hunk.header}
            </button>
            : <div className="sticky top-0 z-[1] border-y border-border/60 bg-muted/80 px-3 py-1 text-[11px] text-muted-foreground backdrop-blur-sm">
              {hunk.header}
            </div>
          )}
          <div className={cn(split && "grid grid-cols-2", !wrap && "w-max min-w-full")}>
          {displayRows(hunk.lines, split).map(({ line, row, column }) => {
            const isFirstChange = !markedFirstChange && (line.kind === "add" || line.kind === "del");
            if (isFirstChange) markedFirstChange = true;
            const flatIdx = rowIndexMap.get(`${index}:${row}`);
            const meta = flatIdx !== undefined ? flatRows[flatIdx] : undefined;
            const selected = Boolean(
              activeRange && flatIdx !== undefined && flatIdx >= activeRange.startIdx && flatIdx <= activeRange.endIdx,
            );
            const showComposerAfter = Boolean(review && draftRange && !dragging && flatIdx === draftRange.endIdx && meta);
            const savedAfter = review && meta
              ? review.comments.filter((item) => {
                  if (item.side !== meta.side) return false;
                  if (meta.hasLineNo) return item.endLine === meta.lineNo;
                  if (item.endLine !== 0) return false;
                  const lastSnippetLine = item.codeSnippet.split("\n").pop() ?? "";
                  return lastSnippetLine === meta.line.text;
                })
              : [];

            return (
              <Fragment key={row}>
                <div
                  data-kind={line.kind}
                  data-new-line={line.new_no ?? undefined}
                  data-first-change={isFirstChange ? "true" : undefined}
                  data-comment-selected={selected ? "true" : undefined}
                  onMouseEnter={() => {
                    if (dragging && flatIdx !== undefined) {
                      setDragging((prev) => (prev ? { ...prev, currentIdx: flatIdx } : null));
                    }
                  }}
                  onDoubleClick={(event) => {
                    if (!onEditLine) return;
                    if ((event.target as HTMLElement | null)?.closest("button, textarea, input, a")) return;
                    const lineNo = line.new_no ?? line.old_no ?? null;
                    onEditLine({ lineNo, text: line.text });
                  }}
                  className={cn(
                    "group relative flex",
                    column === "both" && "col-span-2",
                    column === "old" && "col-start-1 border-r border-border/60",
                    column === "new" && "col-start-2",
                    line.kind === "add" && "bg-success/10",
                    line.kind === "del" && "bg-destructive/10",
                    selected && "bg-blue-500/15",
                  )}
                >
                  <span className={cn("w-10 shrink-0 select-none pr-2 text-right tabular-nums text-muted-foreground/70", split && column !== "both" && "hidden")}>
                    {line.old_no ?? ""}
                  </span>
                  <span className="relative w-10 shrink-0 select-none pr-2 text-right tabular-nums text-muted-foreground/70">
                    {line.new_no ?? (split ? line.old_no : null) ?? ""}
                    {review && flatIdx !== undefined && meta && (
                      <button
                        type="button"
                        data-testid="diff-line-comment-trigger"
                        aria-label={t("ide_side_panel.file_comments.add_line_aria")}
                        title={t("ide_side_panel.file_comments.add_line_title")}
                        onMouseDown={(event) => {
                          if (event.button !== 0) return;
                          event.preventDefault();
                          if (event.shiftKey && lastClickedIdxRef.current !== null) {
                            const anchor = lastClickedIdxRef.current;
                            setDraftRange({
                              startIdx: Math.min(anchor, flatIdx),
                              endIdx: Math.max(anchor, flatIdx),
                            });
                            return;
                          }
                          lastClickedIdxRef.current = flatIdx;
                          setDragging({ anchorIdx: flatIdx, currentIdx: flatIdx });
                        }}
                        className={cn(
                          "absolute -right-2.5 top-1/2 z-10 inline-flex h-[19px] w-[19px] -translate-y-1/2 items-center justify-center rounded-[5px] bg-[#1f6feb] text-white shadow-sm transition-[opacity,transform,background-color] hover:scale-110 hover:bg-[#388bfd] focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#388bfd]",
                          selected ? "opacity-100" : "opacity-0 group-hover:opacity-100",
                        )}
                      >
                        <Plus className="h-3 w-3 stroke-[2.75]" aria-hidden />
                      </button>
                    )}
                  </span>
                  <span
                    aria-hidden="true"
                    className={cn(
                      "w-4 shrink-0 select-none text-center",
                      line.kind === "add" && "text-success",
                      line.kind === "del" && "text-destructive",
                    )}
                  >
                    {line.kind === "add" ? "+" : line.kind === "del" ? "−" : ""}
                  </span>
                  <span
                    className={cn(
                      "min-w-0 flex-1 pr-4",
                      wrap ? "whitespace-pre-wrap [overflow-wrap:anywhere]" : "whitespace-pre",
                      line.kind === "add" && "text-success",
                      line.kind === "del" && "text-destructive",
                      line.kind === "ctx" && "text-foreground/80",
                    )}
                  >
                    {flatIdx !== undefined && colors?.[flatIdx]?.length
                      ? colors[flatIdx].map((token, i) => <span key={i} style={{ color: token.color }}>{token.content}</span>)
                      : line.text || " "}
                  </span>
                </div>

                {(savedAfter.length > 0 || showComposerAfter) && <div className={cn(split && "col-span-2")}>
                {savedAfter.map((item) => (
                  <InlineCommentCard
                    key={item.id}
                    item={item}
                    onUpdate={(next) => review!.onUpdateComment(item.id, next)}
                    onRemove={() => review!.onRemoveComment(item.id)}
                  />
                ))}

                {showComposerAfter && draftRange && review && meta && (() => {
                  const startMeta = flatRows[draftRange.startIdx] ?? meta;
                  const endMeta = flatRows[draftRange.endIdx] ?? meta;
                  const rawCode = flatRows
                    .slice(Math.min(draftRange.startIdx, draftRange.endIdx), Math.max(draftRange.startIdx, draftRange.endIdx) + 1)
                    .map((entry) => entry.line.text)
                    .join("\n");
                  return (
                    <InlineCommentComposer
                      displayPath={review.displayPath}
                      startLine={startMeta.lineNo}
                      endLine={endMeta.lineNo}
                      side={endMeta.side}
                      codeForSuggestion={rawCode}
                      onCancel={() => setDraftRange(null)}
                      onSubmit={(comment) => {
                        review.onAddComment({
                          startLine: startMeta.lineNo,
                          endLine: endMeta.lineNo,
                          side: endMeta.side,
                          codeSnippet: buildSnippet(flatRows, draftRange.startIdx, draftRange.endIdx),
                          comment,
                        });
                        setDraftRange(null);
                      }}
                    />
                  );
                })()}
                </div>}
              </Fragment>
            );
          })}
          </div>
        </div>
      ))}
    </div>
  );
}
