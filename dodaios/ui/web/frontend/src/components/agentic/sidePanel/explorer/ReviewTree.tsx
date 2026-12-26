import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ChevronRight, Folder, Search, X } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { IdeWorkspace } from "@/store/ideChat";
import { useSideFileStore } from "@/store/sideFile";
import { fetchFileList, type FileList } from "../../editor/editorApi";
import { changeTree, type ReviewFolder, type ReviewRow } from "./reviewModel";
import { Counts } from "./ReviewFile";
import { FileTypeIcon } from "./FileTypeIcon";

function FolderRow({ label, nested, children, initial }: {
  label: string; nested?: boolean; children: ReactNode; initial: boolean;
}) {
  const [open, setOpen] = useState(initial);
  return <>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
      className={cn("flex h-7 w-full items-center gap-1 rounded px-1 text-left text-xs hover:bg-secondary focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring", !nested && "font-medium")}>
      <ChevronRight className={cn("h-3 w-3 shrink-0 text-muted-foreground", open && "rotate-90")} />
      {nested && <Folder className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
      <span className="truncate" title={label}>{label}</span>
    </button>
    {open && children}
  </>;
}

function Branch({ tree, active, jump, all }: {
  tree: ReviewFolder; active?: string; jump: (row: ReviewRow) => void; all?: boolean;
}) {
  return <>
    {Array.from(tree.folders, ([key, child]) => {
      let label = key;
      let next = child;
      while (!next.files.length && next.folders.size === 1) {
        const [part, only] = [...next.folders][0];
        label += "/" + part;
        next = only;
      }
      return <FolderRow key={key} nested label={label} initial={!all}>
        <div className="ml-2 border-l border-border/50 pl-1">
          <Branch tree={next} active={active} jump={jump} all={all} />
        </div>
      </FolderRow>;
    })}
    {tree.files.map((file) => <button key={file.id} type="button" title={file.absolute}
      data-review-jump={file.id} aria-current={file.id === active ? "true" : undefined} onClick={() => jump(file)}
      className={cn("flex h-7 w-full items-center gap-1.5 rounded px-1.5 text-left text-xs hover:bg-secondary focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
        file.id === active && "bg-secondary text-foreground")}>
      <FileTypeIcon path={file.path} className="h-3.5 w-3.5 shrink-0" />
      <span className={cn("min-w-0 flex-1 truncate", file.status === "deleted" && "line-through")}>{file.path.split("/").pop()}</span>
      <Counts {...file} />
    </button>)}
  </>;
}

function ProjectFiles({ project, query, refresh }: { project: IdeWorkspace; query: string; refresh: number }) {
  const t = useT();
  const [list, setList] = useState<FileList | null>();
  useEffect(() => {
    let live = true;
    void fetchFileList(project.id).then((value) => { if (live) setList(value); })
      .catch(() => { if (live) setList(null); });
    return () => { live = false; };
  }, [project.id, refresh]);
  const tree = useMemo(() => changeTree((list?.paths ?? [])
    .filter((path) => !query || path.toLowerCase().includes(query))
    .map((path) => ({ id: path, path, absolute: path, project, added: null, removed: null }))), [list, project, query]);
  if (!list) return <p className="p-2 text-xs text-muted-foreground">
    {t(list === null ? "ide_side_panel.file.unavailable" : "ide_side_panel.explorer.loading")}
  </p>;
  return <>
    <Branch key={query ? "matches" : "tree"} tree={tree} all={!query}
      jump={(row) => useSideFileStore.getState().show({ path: row.path, folder: project.path, diff: null })} />
    {list.truncated && <p className="p-2 text-xs text-muted-foreground">{t("ide_side_panel.explorer.truncated")}</p>}
  </>;
}

export function ReviewTree({ rows, active, jump, filter, setFilter, project, refresh }: {
  rows: ReviewRow[]; active: string; jump: (row: ReviewRow) => void;
  filter: string; setFilter: (value: string) => void; project: IdeWorkspace | null; refresh: number;
}) {
  const t = useT();
  const trees = useMemo(() => {
    const groups = new Map<string, ReviewRow[]>();
    for (const row of rows) {
      const key = row.project?.id ?? "";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(row);
    }
    return [...groups].map(([key, entries]) => ({ key, project: entries[0].project, tree: changeTree(entries) }));
  }, [rows]);
  return <nav aria-label={t("thread_turn.changed_files")} className="flex h-full min-h-0 flex-col border-l border-border/70 bg-card p-1.5">
    <label className="mb-1.5 flex h-7 shrink-0 items-center gap-1.5 rounded-full border border-border bg-background/60 px-2 text-xs focus-within:border-ring">
      <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      <input type="text" value={filter} onChange={(e) => setFilter(e.target.value)}
        aria-label={t("ide_side_panel.explorer.filter")} placeholder={t("ide_side_panel.explorer.filter")}
        className="min-w-0 flex-1 bg-transparent outline-none" />
      {filter && <button type="button" aria-label={t("ide_side_panel.explorer.clear_filter")} title={t("ide_side_panel.explorer.clear_filter")} onClick={() => setFilter("")}>
        <X className="h-3.5 w-3.5" />
      </button>}
    </label>
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain scrollbar-jarvis">
      <FolderRow label={t("thread_turn.changed_files") + " · " + rows.length} initial>
        {trees.map((group) => trees.length === 1
          ? <Branch key={group.key} tree={group.tree} active={active} jump={jump} />
          : <FolderRow key={group.key} label={group.project?.name ?? t("ide_side_panel.changes_review.outside")} initial>
            <Branch tree={group.tree} active={active} jump={jump} />
          </FolderRow>)}
      </FolderRow>
      {project && <div className="mt-1 border-t border-border/60 pt-1">
        <FolderRow label={t("ide_side_panel.changes_review.files")} initial={false}>
          <ProjectFiles key={project.id} project={project} query={filter.trim().toLowerCase()} refresh={refresh} />
        </FolderRow>
      </div>}
    </div>
  </nav>;
}
