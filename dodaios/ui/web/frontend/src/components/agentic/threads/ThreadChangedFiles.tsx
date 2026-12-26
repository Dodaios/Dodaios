import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { PanelRight } from "lucide-react";
import type { TurnItem } from "@/components/agentchat/reduce";
import type { DiffFile } from "@/components/agentchat/toolDiff";
import { editedFiles, editedTotals, type EditedFile } from "./threadOverviewModel";
import { editedFileDiff, openEditedFile } from "./turnFileDiff";
import { openTurnReview } from "./turnReview";
import { plural } from "@/components/agentchat/traceEntries";
import { fill, useT } from "@/i18n";
import { startChatPathDrag } from "@/components/agentchat/chatPaths";
import { absoluteFilePath } from "@/store/sideFile";
import { usePanelWorkspace } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { prefetchSideFile } from "@/components/agentic/editor/filePrefetch";
import { DiffStat, DiffView } from "./ThreadDiff";
import { TimeMachine } from "./TimeMachine";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { projectPath, splitPath } from "./threadPaths";

/** The thread's project folder, so changed files read relative to it. */
export const ThreadFolder = createContext("");

/** How many files a finished turn lists before the rest fold behind "Show all". */
export const CHANGED_FILES_FOLDED = 3;

/** The widest bar, in pixels: the card's largest change fills it. */
const BAR_PX = 44;

/** How much of the turn's work a file holds, as a green and a red bar; the counts are its name. */
function ChangeBar({ added, removed, largest }: { added: number; removed: number; largest: number }) {
  if (!added && !removed) return null;
  const width = (count: number) => Math.max(5, Math.round((count / largest) * BAR_PX));
  const counts = `+${added} −${removed}`;
  return <span role="img" aria-label={counts} title={counts} data-testid="thread-change-bar" className="relative z-10 flex shrink-0 items-center gap-1 py-1">
    {added > 0 && <span className="h-1.5 rounded-full bg-success" style={{ width: width(added) }} />}
    {removed > 0 && <span className="h-1 rounded-full bg-destructive" style={{ width: width(removed) }} />}
  </span>;
}

/** The lines of an opened row; Git is asked for them only now when the calls carried none. */
function RowDiff({ row, sessionId }: { row: EditedFile; sessionId?: string | null }) {
  const t = useT();
  const root = useContext(ThreadFolder);
  const inline = !row.recorded && row.files.length > 0;
  const [read, setDiff] = useState<DiffFile[] | null>(null);
  const diff = inline ? row.files : read;
  useEffect(() => {
    if (inline) return;
    let live = true;
    void editedFileDiff(row, root, sessionId).catch(() => []).then((files) => { if (live) setDiff(files); });
    return () => { live = false; };
  }, [inline, row, root, sessionId]);
  if (!diff?.length) return <p role="status" className="py-1 text-xs text-muted-foreground">
    {t(diff ? "ide_side_panel.changes_review.missing" : "ide_side_panel.explorer.loading")}
  </p>;
  return <DiffView files={diff.map((file) => ({ ...file, path: "" }))} />;
}

/** Whether `folder` is the thread's own checkout: Undo works on that one alone. */
function isOwnCheckout(folder: string, root: string): boolean {
  const clean = (path: string) => path.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  return `${clean(root)}/`.startsWith(`${clean(folder)}/`);
}

/**
 * The card under a finished turn: "Edited 3 files +35 −4", View changes and
 * Undo on top, then one row per file with the explorer's own file-type icon
 * and a bar for the size of its change. The name stands alone; its folder
 * shows (quieter) only when two changed files share a name. A row opens to its
 * own diff, and the button beside its bar opens the file in the side panel.
 * More than a few files fold behind "Show all", which lists every file with
 * its diff open.
 */
export function ChangedFiles({ turn, sessionId, undoDisabled }: { turn: TurnItem; sessionId?: string | null; undoDisabled?: boolean }) {
  const t = useT();
  const lang = t("trace_report.locale");
  const root = useContext(ThreadFolder);
  const panelWorkspace = usePanelWorkspace();
  const activeWorkspace = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const workspaceId = panelWorkspace?.id ?? activeWorkspace;
  const workspacePath = panelWorkspace?.path ?? null;
  const rows = useMemo(() => editedFiles([turn]), [turn]);
  const [openPaths, setOpenPaths] = useState<ReadonlySet<string>>(() => new Set());
  const [expanded, setExpanded] = useState(false);
  if (rows.length === 0) return null;
  const totals = editedTotals(rows);
  const largest = Math.max(1, ...rows.map((row) => row.added + row.removed));
  const shown = expanded ? rows : rows.slice(0, CHANGED_FILES_FOLDED);
  const named = rows.map((row) => splitPath(projectPath(row.path, root)));
  const nameCount = new Map<string, number>();
  for (const { name } of named) nameCount.set(name.toLowerCase(), (nameCount.get(name.toLowerCase()) ?? 0) + 1);
  const togglePath = (path: string) => setOpenPaths((prev) => {
    const next = new Set(prev);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const toggleAll = () => {
    setOpenPaths(new Set(expanded ? [] : rows.map((row) => row.path)));
    setExpanded(!expanded);
  };
  const recorded = turn.changedFiles?.files ?? [];
  const undoable = turn.checkpoint?.paired && sessionId && !sessionId.startsWith("agent:")
    && recorded.length > 0 && recorded.every((file) => isOwnCheckout(file.folder, root));
  const title = fill(t(`thread_turn.files_changed_${plural(lang, rows.length)}`), { count: rows.length });
  return <section aria-label={t("thread_turn.changed_files")} data-testid="thread-changed-files" className="overflow-hidden rounded-xl border border-border bg-card text-sm">
    <div className="flex items-center gap-3 border-b border-border px-4 py-2.5">
      <span className="min-w-0 truncate text-foreground">{title}</span>
      <DiffStat {...totals} />
      <button type="button" data-testid="thread-review-turn" onClick={() => openTurnReview(turn, root, sessionId)}
        className="shrink-0 rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        {t("thread_turn.view_changes")}
      </button>
      {undoable && <span className="ml-auto flex"><TimeMachine turn={turn} sessionId={sessionId} disabled={undoDisabled} asUndo /></span>}
    </div>
    <ul className="py-1">
      {shown.map((row, index) => {
        const { folder, name } = named[index];
        const twin = (nameCount.get(name.toLowerCase()) ?? 0) > 1;
        const open = openPaths.has(row.path);
        const dragPath = absoluteFilePath(row.path, root);
        return <li key={row.path}>
          <div
            draggable={Boolean(dragPath)}
            onDragStart={dragPath ? (event) => startChatPathDrag(event, { path: dragPath }) : undefined}
            className="group/file relative flex items-center gap-2 px-4 py-1.5 hover:bg-secondary/60">
            {/* The whole row toggles the diff; only the bar's tooltip and the side-panel button sit above it. */}
            <button type="button" aria-expanded={open} onClick={() => togglePath(row.path)} title={row.path}
              className="flex min-w-0 flex-1 items-center gap-2.5 text-left after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-ring">
              <FileTypeIcon path={row.path} />
              <span className="min-w-0 max-w-full shrink-0 truncate text-foreground">{name}</span>
              {/* A twin's folder gives way first, cut from its left, so the name stays readable. */}
              {twin && folder && <span dir="rtl" className="min-w-0 shrink-[999] truncate text-left text-muted-foreground">
                <bdi dir="ltr">{folder.replace(/\/$/, "")}</bdi>
              </span>}
            </button>
            <button type="button" aria-label={fill(t("thread_turn.open_file_beside"), { file: name })} title={t("thread_turn.open_beside")}
              data-testid="thread-changed-file-open"
              onPointerEnter={() => prefetchSideFile(workspaceId, workspacePath, { path: row.path, folder: root, diff: row.files })}
              onClick={() => openEditedFile(row, root, sessionId)}
              className="relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-0 transition-opacity hover:bg-secondary hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover/file:opacity-100">
              <PanelRight aria-hidden className="h-3.5 w-3.5" />
            </button>
            <ChangeBar added={row.added} removed={row.removed} largest={largest} />
          </div>
          {open && <div className="px-4 pb-2 pt-0.5"><RowDiff row={row} sessionId={sessionId} /></div>}
        </li>;
      })}
      {turn.changedFiles?.partial && <li className="py-1.5 pl-[42px] pr-4 text-muted-foreground">{t("thread_turn.changes_partial")}</li>}
    </ul>
    {rows.length > CHANGED_FILES_FOLDED && <button type="button" aria-expanded={expanded} onClick={toggleAll} data-testid="thread-changed-files-all"
      className="flex w-full items-center px-4 pb-2.5 pt-1 text-left text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      {t(expanded ? "thread_turn.show_less" : "thread_turn.show_all")}
    </button>}
  </section>;
}
