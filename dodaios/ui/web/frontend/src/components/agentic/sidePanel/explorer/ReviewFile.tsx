import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, FileCode2 } from "lucide-react";
import { useThemeValue } from "@/hooks/useTheme";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useSideFileStore } from "@/store/sideFile";
import { startChatPathDrag } from "@/components/agentchat/chatPaths";
import { loadTextFileCached } from "../../editor/filePrefetch";
import { editHunks, fileEditHunks } from "../file/editHunks";
import { NO_FILE_COMMENTS, normalizeCommentFileKey, useFileCommentsStore } from "../file/fileComments";
import { fetchFileDiff, type DiffHunk } from "./explorerApi";
import { DiffView, type DiffReviewConfig } from "./DiffView";
import { FileTypeIcon } from "./FileTypeIcon";
import type { ReviewRow } from "./reviewModel";

export function Counts({ added, removed }: { added: number | null; removed: number | null }) {
  if (added === null && removed === null) return null;
  return <span className="inline-flex shrink-0 gap-1 font-mono text-[11px] font-medium tabular-nums">
    {added !== null && <span className="text-success">+{added}</span>}
    {removed !== null && <span className="text-destructive">−{removed}</span>}
  </span>;
}

interface Preview {
  hunks: DiffHunk[];
  binary?: boolean;
  truncated?: boolean;
  error?: boolean;
}

function usePreview(row: ReviewRow, refresh: number) {
  const { project, path } = row;
  // Project polls recreate the row while immutable tool diffs retain identity.
  const recorded = useRef(row.edits);
  if (!row.edits || recorded.current?.length !== row.edits.length
    || row.edits.some((edit, i) => recorded.current?.[i] !== edit)) recorded.current = row.edits;
  const edits = recorded.current;
  const [preview, setPreview] = useState<Preview>();
  useEffect(() => {
    let live = true;
    async function read() {
      if (edits) {
        // Recorded edits are immutable. Current text can supply missing line
        // numbers when a hunk still matches, never replace an older turn.
        const fallback = edits.flatMap((edit) => editHunks(edit, null));
        const truncated = edits.some((edit) => edit.truncated > 0);
        setPreview({ hunks: fallback, truncated });
        if (!project || !fallback.length) return;
        try {
          const file = await loadTextFileCached(project.id, path, { force: refresh > 0 });
          if (live && file.text != null) setPreview({ hunks: fileEditHunks(edits, file.text).flat(), truncated });
        } catch {
          // A deleted or inaccessible file can still show the recorded patch.
        }
      } else if (project) {
        try {
          const next = await fetchFileDiff(project.id, path);
          if (live) setPreview(next);
        } catch {
          if (live) setPreview({ hunks: [], error: true });
        }
      }
    }
    void read();
    return () => { live = false; };
  }, [project?.id, path, edits, refresh, row.added, row.removed, row.status]);
  return preview;
}

export function useColors(hunks: DiffHunk[] | undefined, path: string) {
  const dark = useThemeValue() === "dark";
  const [reading, setReading] = useState<{ source: DiffHunk[]; tokens: { content: string; color?: string }[][] }>();
  useEffect(() => {
    if (!hunks?.length) return;
    const lang = path.split(".").pop()?.toLowerCase() ?? "";
    const lines = hunks.flatMap((hunk) => hunk.lines.map((line) => line.text));
    if (lines.length > 900 || lines.some((line) => line.length > 1200)) return;
    let live = true;
    void import("@/components/docs/CodeBlock")
      .then(({ reviewTokens }) => live ? reviewTokens(lines.join("\n"), lang, dark) : undefined)
      .then((tokens) => { if (live && tokens?.length === lines.length) setReading({ source: hunks, tokens }); })
      .catch(() => { /* Keep the plain code readable if an optional grammar fails to load. */ });
    return () => { live = false; };
  }, [hunks, path, dark]);
  return reading && reading.source === hunks ? reading.tokens : undefined;
}

function openFile(row: ReviewRow, line?: number) {
  useSideFileStore.getState().show({
    path: row.absolute, folder: row.project?.path ?? "", diff: row.edits ?? null, lookupGitDiff: !row.edits, line,
  });
}

interface Display {
  row: ReviewRow;
  session: string | null;
  wrap: boolean;
  split: boolean;
  refresh: number;
}

function PreviewBody({ row, session, wrap, split, refresh }: Display) {
  const t = useT();
  const reading = usePreview(row, refresh);
  const colors = useColors(reading?.hunks, row.path);
  const hunks = useMemo(() => {
    let end = 0;
    return reading?.hunks.map((hunk) => {
      const match = /^@@ -(\d+)(?:,(\d+))? \+/.exec(hunk.header);
      if (!match) return hunk;
      const start = Number(match[1]);
      const size = Number(match[2] ?? 1);
      const count = start - end - (size ? 1 : 0);
      end = start + size - (size ? 1 : 0);
      return { ...hunk, header: count > 0
        ? fill(t(count === 1 ? "ide_side_panel.changes_review.one_line" : "ide_side_panel.changes_review.unchanged"), { count })
        : count < 0 ? hunk.header : "" };
    });
  }, [reading, t]);
  const comments = useFileCommentsStore((s) => session ? s.byTarget[session] ?? NO_FILE_COMMENTS : NO_FILE_COMMENTS);
  const review = useMemo<DiffReviewConfig | undefined>(() => {
    if (!session) return;
    const key = normalizeCommentFileKey(row.absolute);
    return {
      displayPath: row.path,
      comments: comments.filter((item) => normalizeCommentFileKey(item.filePath) === key),
      onAddComment: (input) => useFileCommentsStore.getState().addComment(session, {
        ...input, filePath: row.absolute, displayPath: row.path, folder: row.project?.path ?? "",
      }),
      onUpdateComment: (id, value) => useFileCommentsStore.getState().updateComment(session, id, value),
      onRemoveComment: (id) => useFileCommentsStore.getState().removeComment(session, id),
    };
  }, [session, comments, row]);
  const note = "px-4 py-3 text-xs text-muted-foreground";
  if (!reading) return <p className={note}>{t("ide_side_panel.explorer.loading")}</p>;
  if (reading.error) return <p className={note} role="alert">{t("ide_side_panel.file.unavailable")}</p>;
  if (reading.binary) return <p className={note}>{t("ide_side_panel.file.binary")}</p>;
  return <>
    {hunks?.length ? <div className="overflow-x-auto scrollbar-jarvis">
      <DiffView hunks={hunks} review={review} wrap={wrap} split={split} colors={colors}
        onEditLine={({ lineNo }) => openFile(row, lineNo ?? undefined)} />
    </div> : <p className={note}>{t("ide_side_panel.changes_review.missing")}</p>}
    {reading.truncated && <p className={note}>{t("ide_side_panel.changes_review.shortened")}</p>}
  </>;
}

export function ReviewFile({ expanded, toggle, active, ...display }: Display & {
  expanded: boolean; toggle: () => void; active: boolean;
}) {
  const t = useT();
  const { row } = display;
  const host = useRef<HTMLElement>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (!host.current || typeof IntersectionObserver === "undefined") return;
    // Do not request hundreds of Git diffs just to paint the first screen.
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setNear(true); observer.disconnect(); }
    }, { rootMargin: "400px" });
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  const slash = row.path.lastIndexOf("/") + 1;
  return <article ref={host} data-review-path={row.id} className="border-b border-border/70">
    <div className={cn("sticky top-0 z-[2] flex h-10 items-center gap-2 border-b border-border/40 bg-card px-2", active && "bg-secondary")}>
      <button type="button" aria-expanded={expanded} onClick={toggle} draggable
        onDragStart={(event) => startChatPathDrag(event, { path: row.absolute })}
        title={row.absolute} className="flex min-w-0 flex-1 items-center gap-1.5 rounded text-left text-xs hover:text-primary focus-visible:ring-2 focus-visible:ring-ring">
        <ChevronRight className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground", expanded && "rotate-90")} />
        <FileTypeIcon path={row.path} />
        <span className="flex min-w-0 items-center">
          <span dir="rtl" className="min-w-0 truncate text-muted-foreground"><bdi dir="ltr">{row.path.slice(0, slash)}</bdi></span>
          <span className="max-w-full shrink-0 truncate font-medium">{row.path.slice(slash)}</span>
        </span>
      </button>
      <Counts {...row} />
      <button type="button" title={t("ide_side_panel.changes_review.open")} aria-label={t("ide_side_panel.changes_review.open")}
        className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground" onClick={() => openFile(row)}>
        <FileCode2 className="h-3.5 w-3.5" />
      </button>
    </div>
    {expanded && (near || active ? <PreviewBody {...display} /> : <div className="h-36" />)}
  </article>;
}
