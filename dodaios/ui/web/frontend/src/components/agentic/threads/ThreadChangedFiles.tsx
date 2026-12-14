import { createContext, useContext, useMemo, useState } from "react";
import { PanelRight } from "lucide-react";
import type { TurnItem } from "@/components/agentchat/reduce";
import { toolDiff, type DiffFile } from "@/components/agentchat/toolDiff";
import { plural } from "@/components/agentchat/traceEntries";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { startChatPathDrag } from "@/components/agentchat/chatPaths";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { usePanelWorkspace } from "@/store/ideChat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { prefetchSideFile } from "@/components/agentic/editor/filePrefetch";
import { DiffView } from "./ThreadDiff";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { projectPath, splitPath } from "./threadPaths";

/** Every file the turn's edits touched, with the size of the change. */
function changedFiles(turn: TurnItem): { path: string; added: number; removed: number; files: DiffFile[] }[] {
  const byPath = new Map<string, { path: string; added: number; removed: number; files: DiffFile[] }>();
  for (const block of turn.blocks) {
    if (block.kind !== "tool" || block.isError || block.output === null) continue;
    for (const file of toolDiff(block.name, block.input, block.output) ?? []) {
      if (!file.path) continue;
      const row = byPath.get(file.path) ?? { path: file.path, added: 0, removed: 0, files: [] };
      row.added += file.added;
      row.removed += file.removed;
      row.files.push(file);
      byPath.set(file.path, row);
    }
  }
  return [...byPath.values()];
}

/** The thread's project folder, so changed files read relative to it. */
export const ThreadFolder = createContext("");

/** How many files a finished turn lists before the rest fold behind "Show all". */
export const CHANGED_FILES_FOLDED = 3;

/** Both counts, even a zero — the card's columns line up on them. */
function ChangeCount({ added, removed, className }: { added: number; removed: number; className?: string }) {
  return <span className={cn("shrink-0 tabular-nums", className)}>
    <span className="text-success">+{added}</span> <span className="text-destructive">-{removed}</span>
  </span>;
}

/**
 * The card under a finished turn: "2 files edited" on top, then one row per
 * file — the explorer's own file-type icon, the file name, the counts on the
 * right — and a last row "Show all" with the turn's totals. The name stands
 * alone; its folder shows (quieter) only when two changed files share a name.
 * Only the first few rows show; "Show all" lists every file with its diff
 * open, and "Show less" folds them again. A row opens to its own diff, and
 * the button beside its counts opens the file in the side panel.
 */
export function ChangedFiles({ turn }: { turn: TurnItem }) {
  const t = useT();
  const lang = t("trace_report.locale");
  const root = useContext(ThreadFolder);
  const panelWorkspace = usePanelWorkspace();
  const activeWorkspace = useIdeProjectsStore((state) => state.activeWorkspaceId);
  const workspaceId = panelWorkspace?.id ?? activeWorkspace;
  const workspacePath = panelWorkspace?.path ?? null;
  const rows = useMemo(() => changedFiles(turn), [turn]);
  const [openPaths, setOpenPaths] = useState<ReadonlySet<string>>(() => new Set());
  const [expanded, setExpanded] = useState(false);
  if (rows.length === 0) return null;
  const added = rows.reduce((sum, row) => sum + row.added, 0);
  const removed = rows.reduce((sum, row) => sum + row.removed, 0);
  const shown = expanded ? rows : rows.slice(0, CHANGED_FILES_FOLDED);
  // "Show all" lists every file with its diff open; once it did, the same row folds them again.
  const allShown = expanded;
  const named = rows.map((row) => splitPath(projectPath(row.path, root)));
  const nameCount = new Map<string, number>();
  for (const { name } of named) nameCount.set(name.toLowerCase(), (nameCount.get(name.toLowerCase()) ?? 0) + 1);
  const togglePath = (path: string) => setOpenPaths((prev) => {
    const next = new Set(prev);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const toggleAll = () => {
    if (allShown) { setOpenPaths(new Set()); setExpanded(false); return; }
    setOpenPaths(new Set(rows.map((row) => row.path)));
    setExpanded(true);
  };
  const title = fill(t(`thread_turn.files_changed_${plural(lang, rows.length)}`), { count: rows.length });
  return <section aria-label={t("thread_turn.changed_files")} data-testid="thread-changed-files" className="overflow-hidden rounded-xl border border-border bg-card text-sm">
    <div className="border-b border-border px-4 py-3 text-foreground">{title}</div>
    <ul className="pt-1">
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
            {/* The whole row toggles the diff; only the side-panel button sits above it. */}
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
              onClick={() => useSideFileStore.getState().show({ path: row.path, folder: root, diff: row.files })}
              className="relative z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground opacity-0 transition-opacity hover:bg-secondary hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover/file:opacity-100">
              <PanelRight aria-hidden className="h-3.5 w-3.5" />
            </button>
            <ChangeCount added={row.added} removed={row.removed} />
          </div>
          {open && <div className="px-4 pb-2 pt-0.5"><DiffView files={row.files.map((file) => ({ ...file, path: "" }))} /></div>}
        </li>;
      })}
    </ul>
    <button type="button" aria-expanded={allShown} onClick={toggleAll} data-testid="thread-changed-files-all"
      className="mt-1 flex w-full items-center gap-2 px-4 pb-3 pt-1.5 text-left text-foreground hover:bg-secondary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      <span className="min-w-0 flex-1 truncate">{t(allShown ? "thread_turn.show_less" : "thread_turn.show_all")}</span>
      <ChangeCount added={added} removed={removed} />
    </button>
  </section>;
}
