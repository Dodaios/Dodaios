import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { ChevronRight, FileCode2, UnfoldVertical } from "lucide-react";
import { useThemeValue } from "@/hooks/useTheme";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useSideFileStore } from "@/store/sideFile";
import { startChatPathDrag } from "@/components/agentchat/chatPaths";
import { loadTextFileCached } from "../../editor/filePrefetch";
import { editHunks, expandFullFileHunks, fileEditHunks } from "../file/editHunks";
import { NO_FILE_COMMENTS, normalizeCommentFileKey, useFileCommentsStore } from "../file/fileComments";
import { fetchFileDiff, type DiffHunk } from "./explorerApi";
import { DiffView, type DiffReviewConfig } from "./DiffView";
import { FileTypeIcon } from "./FileTypeIcon";
import type { ReviewRow } from "./reviewModel";
import { fetchTurnFileDiff } from "../../threads/turnFileDiff";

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

function usePreview(row: ReviewRow, session: string | null, refresh: number) {
  const { project, path } = row;
  const kept = useRef(row.recorded);
  if (JSON.stringify(kept.current) !== JSON.stringify(row.recorded)) kept.current = row.recorded;
  const recordedByGit = kept.current;
  // Project polls recreate the row while immutable tool diffs retain identity.
  const recorded = useRef(row.edits);
  if (!row.edits || recorded.current?.length !== row.edits.length
    || row.edits.some((edit, i) => recorded.current?.[i] !== edit)) recorded.current = row.edits;
  const edits = recorded.current;
  const [preview, setPreview] = useState<Preview>();
  useEffect(() => {
    let live = true;
    async function read() {
      if (recordedByGit && session) {
        try {
          const diffs = await Promise.all(recordedByGit.map((change) => fetchTurnFileDiff(session, change)));
          if (live) setPreview({
            hunks: [...(edits ?? []).flatMap((edit) => editHunks(edit, null)), ...diffs.flatMap((diff) => diff.hunks)],
            binary: diffs.some((diff) => diff.binary),
            truncated: diffs.some((diff) => diff.truncated),
          });
        } catch {
          if (live) setPreview({ hunks: [], error: true });
        }
      } else if (edits) {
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
  }, [project?.id, path, edits, recordedByGit, session, refresh, row.added, row.removed, row.status]);
  return preview;
}

/** The file as it is on disk, read only once the reader asks for the whole file. */
function useFullText(row: ReviewRow, full: boolean, refresh: number) {
  const { project, path } = row;
  const [text, setText] = useState<{ value: string | null }>();
  useEffect(() => {
    if (!full || !project) return;
    let live = true;
    loadTextFileCached(project.id, path, { force: refresh > 0 })
      .then((file) => { if (live) setText({ value: file.text ?? null }); })
      // A deleted or unreadable file keeps its hunks and says why it cannot grow.
      .catch(() => { if (live) setText({ value: null }); });
    return () => { live = false; };
  }, [full, project?.id, path, refresh]);
  return full ? text : undefined;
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
  /** Show every line of the file with the changes in place, not only the changed hunks. */
  full: boolean;
  /** Reveals the whole file, keeping the row `selector` names where it is on screen. */
  showFull: (selector?: string) => void;
  anchor: MutableRefObject<{ selector: string; top: number } | undefined>;
  session: string | null;
  wrap: boolean;
  split: boolean;
  refresh: number;
}

function PreviewBody({ row, session, wrap, split, refresh, full, showFull, anchor }: Display) {
  const t = useT();
  const reading = usePreview(row, session, refresh);
  const text = useFullText(row, full, refresh);
  // `expandFullFileHunks` hands the hunks back unchanged when they cannot be placed in the file.
  const whole = useMemo(() => {
    if (!reading?.hunks.length || typeof text?.value !== "string") return null;
    const merged = expandFullFileHunks(reading.hunks, text.value);
    return merged === reading.hunks ? null : merged;
  }, [reading, text]);
  const shown = whole ?? reading?.hunks;
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    // Lines appear above the clicked change; scroll by as much so it stays under the pointer.
    const mark = anchor.current;
    const node = mark && box.current?.querySelector(mark.selector);
    if (!whole || !mark || !node) return;
    anchor.current = undefined;
    let scroller = box.current?.parentElement ?? null;
    while (scroller && scroller.scrollHeight <= scroller.clientHeight) scroller = scroller.parentElement;
    if (scroller) scroller.scrollTop += node.getBoundingClientRect().top - mark.top;
  }, [whole, anchor]);
  const colors = useColors(shown, row.path);
  const hunks = useMemo(() => {
    let end = 0;
    return shown?.map((hunk) => {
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
  }, [shown, t]);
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
    {full && text && !whole && <p className={note} role="status">{t("ide_side_panel.changes_review.full_unavailable")}</p>}
    {hunks?.length ? <div ref={box} className="overflow-x-auto scrollbar-jarvis">
      <DiffView hunks={hunks} review={review} wrap={wrap} split={split} colors={colors}
        onExpandContext={row.project && !full ? (line) => showFull(line ? `[data-new-line="${line}"]` : undefined) : undefined}
        onEditLine={({ lineNo }) => openFile(row, lineNo ?? undefined)} />
    </div> : <p className={note}>{t("ide_side_panel.changes_review.missing")}</p>}
    {reading.truncated && <p className={note}>{t("ide_side_panel.changes_review.shortened")}</p>}
  </>;
}

export function ReviewFile({ expanded, toggle, active, ...display }: Omit<Display, "full" | "showFull" | "anchor"> & {
  expanded: boolean; toggle: () => void; active: boolean;
}) {
  const t = useT();
  const { row } = display;
  const [full, setFull] = useState(false);
  const anchor = useRef<{ selector: string; top: number }>();
  const showFull = (selector = '[data-first-change="true"]') => {
    const node = host.current?.querySelector(selector);
    anchor.current = node ? { selector, top: node.getBoundingClientRect().top } : undefined;
    setFull(true);
    if (!expanded) toggle();
  };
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
      {row.project && <button type="button" title={t("ide_side_panel.changes_review.full_file")} aria-label={t("ide_side_panel.changes_review.full_file")}
        aria-pressed={full} data-testid="review-full-file" onClick={() => full ? setFull(false) : showFull()}
        className={cn("rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground", full && "bg-secondary text-foreground")}>
        <UnfoldVertical className="h-3.5 w-3.5" />
      </button>}
      <button type="button" title={t("ide_side_panel.changes_review.open")} aria-label={t("ide_side_panel.changes_review.open")}
        className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground" onClick={() => openFile(row)}>
        <FileCode2 className="h-3.5 w-3.5" />
      </button>
    </div>
    {expanded && (near || active ? <PreviewBody {...display} full={full} showFull={showFull} anchor={anchor} /> : <div className="h-36" />)}
  </article>;
}
