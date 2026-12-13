import { useEffect, useMemo, useState } from "react";
import { ChevronRight } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { fetchPaneChanges, fetchPaneFileDiff } from "../paneChangesApi";
import { DiffView } from "../sidePanel/explorer/DiffView";
import type { ChangedFile, FileDiff } from "../sidePanel/explorer/explorerApi";
import type { ScmFile, ScmStatus } from "../sidePanel/git/scm/scmApi";

// Never silently include a newly installed environment in a source commit.
// Already tracked or explicitly staged paths keep their Git semantics.
function generated(file: ScmFile) {
  return file.status === "untracked" && (
    /(^|\/)(site-packages|node_modules|__pycache__|\.venv|venv|\.pytest_cache|\.mypy_cache)\//i.test(file.path)
    || /\.(exe|dll|pyd|pyc|pyo)$/i.test(file.path)
    || /(^|\/)\.env(?:$|\.(?!example$|sample$))/i.test(file.path)
  );
}

export function initialSelection(status: ScmStatus) {
  return status.staged.length ? [] : status.changes.filter((file) => !generated(file)).map((file) => file.path);
}

function Lines({ added, removed }: { added: number; removed: number }) {
  return <span className="shrink-0 font-mono tabular-nums">
    <span className="text-success">+{added}</span><span className="text-muted-foreground"> / </span>
    <span className="text-destructive">−{removed}</span>
  </span>;
}

function Preview({ folder, path }: { folder: string; path: string }) {
  const t = useT();
  const [diff, setDiff] = useState<FileDiff>();
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void fetchPaneFileDiff({ folder, workspaceId: "", pane: "" }, path)
      .then((next) => { if (live) setDiff(next); })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [folder, path]);
  return <div className="max-h-48 overflow-auto rounded-lg border border-border bg-background text-xs">
    {diff?.hunks.length ? <DiffView hunks={diff.hunks} /> :
      <p className="p-3 text-muted-foreground">{error || t(!diff ? "common.loading" : diff.binary ? "ide_side_panel.git.scm.binary" : "ide_git.no_changes")}</p>}
  </div>;
}

export function CommitFiles({ status, checked, onChange, busy }: {
  status: ScmStatus; checked: string[]; onChange: (paths: string[]) => void; busy: boolean;
}) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [showGenerated, setShowGenerated] = useState(false);
  const [preview, setPreview] = useState("");
  const [stats, setStats] = useState(new Map<string, ChangedFile>());
  useEffect(() => {
    let live = true;
    void fetchPaneChanges({ folder: status.root, workspaceId: "", pane: "" }, "folder")
      .then((result) => { if (live) setStats(new Map(result.files.map((file) => [file.path, file]))); })
      .catch(() => { /* An older host may lack line counts. File selection still uses Git status. */ });
    return () => { live = false; };
  }, [status.root]);

  const { normal, extra } = useMemo(() => ({
    normal: status.changes.filter((file) => !generated(file)),
    extra: status.changes.filter(generated),
  }), [status]);
  const selected = new Set(checked);
  const included = new Set([...checked, ...status.staged.map((file) => file.path)]);
  const total = new Set([...included, ...status.changes.map((file) => file.path)]).size;
  const visible = showGenerated ? [...normal, ...extra] : normal;
  const all = visible.every((file) => selected.has(file.path));
  const some = visible.some((file) => selected.has(file.path));
  let added = 0, removed = 0, counted = 0;
  for (const path of included) {
    const file = stats.get(path);
    if (file?.added != null && file.removed != null) {
      added += file.added;
      removed += file.removed;
      counted++;
    }
  }

  function row(file: ScmFile, staged: boolean) {
    const path = file.path;
    const active = staged || selected.has(path);
    const stat = stats.get(path);
    return <div key={(staged ? "index:" : "tree:") + path} className="flex items-center gap-2 rounded-md px-2 py-1 hover:bg-foreground/5">
      {editing && <input type="checkbox" checked={active} disabled={busy || staged} aria-label={path}
        onChange={() => onChange(active ? checked.filter((entry) => entry !== path) : [...checked, path])} />}
      <button type="button" className="flex min-w-0 flex-1 items-center justify-between gap-2 font-mono text-xs"
        title={path} aria-expanded={preview === path} onClick={() => setPreview(preview === path ? "" : path)}>
        <span className={cn("min-w-0 truncate text-left", !active && "text-muted-foreground")} dir="rtl"><bdi>{path}</bdi></span>
        {staged && <span className="ml-auto text-muted-foreground">{t("ide_threads.toolbar.staged")}</span>}
        {!active ? <span className="text-muted-foreground">{t("ide_threads.toolbar.excluded")}</span>
          : stat?.added != null && stat.removed != null ? <Lines added={stat.added} removed={stat.removed} />
          : <span className="text-muted-foreground">{file.letter}</span>}
      </button>
    </div>;
  }

  return <div className="space-y-1">
    <div className="flex items-center gap-2 text-muted-foreground">
      {editing && <input type="checkbox" aria-label={t("ide_threads.toolbar.select_visible")} checked={all && visible.length > 0}
        ref={(element) => { if (element) element.indeterminate = some && !all; }}
        disabled={busy || !visible.length} onChange={() => {
          for (const file of visible) {
            if (all) selected.delete(file.path);
            else selected.add(file.path);
          }
          onChange([...selected]);
        }} />}
      <span>{t("ide_threads.toolbar.files")}</span>
      <span className="text-xs tabular-nums">{included.size} / {total}</span>
      {status.changes.length > 0 && <button type="button" className="ml-auto rounded-md px-2 py-1 text-xs font-medium text-foreground hover:bg-foreground/10"
        disabled={busy} onClick={() => setEditing(!editing)}>{t(editing ? "ide_threads.toolbar.done" : "common.edit")}</button>}
    </div>
    <div className="max-h-44 overflow-y-auto rounded-lg border border-border/70 bg-background/50 p-1 scrollbar-jarvis">
      {status.staged.map((file) => row(file, true))}
      {normal.map((file) => row(file, false))}
      {extra.length > 0 && <button type="button" className="flex w-full items-center gap-1 rounded-md p-1.5 text-left text-xs text-muted-foreground hover:bg-secondary"
        aria-expanded={showGenerated} onClick={() => setShowGenerated(!showGenerated)}>
        <ChevronRight className={cn("size-3.5", showGenerated && "rotate-90")} />
        {fill(t("ide_threads.toolbar.extra"), { count: extra.length })}
        <span className="ml-auto">{extra.filter((file) => selected.has(file.path)).length} / {extra.length}</span>
      </button>}
      {showGenerated && extra.map((file) => row(file, false))}
    </div>
    {preview && <Preview key={preview} folder={status.root} path={preview} />}
    {counted > 0 && <div className="flex items-center justify-end gap-2 pt-1 text-xs">
      {counted < included.size && <span className="text-muted-foreground">{counted} / {included.size}</span>}
      <Lines added={added} removed={removed} />
    </div>}
  </div>;
}
