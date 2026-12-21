import { Fragment, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight, FileCode2, LoaderCircle, Plus, X } from "lucide-react";
import { parsePatch } from "@/views/folio/parsePatch";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/openExternal";
import { errorKey, getFiles, keyOf, urlOf, useSavedList, useText, type Detail, type FileChange, type LineNote } from "./api";

export function Changes({ pr, notes, update, refresh, wrap = false }: {
  pr: Detail; notes: LineNote[]; update: (notes: LineNote[]) => void; refresh: () => void;
  /** Break long lines instead of scrolling sideways, for a narrow panel. */
  wrap?: boolean;
}) {
  const t = useText();
  const id = [pr.login, keyOf(pr), pr.baseRefOid, pr.headRefOid].join(":");
  const [viewed, setViewed] = useSavedList("review:viewed:" + id);
  const [filter, setFilter] = useState("");
  const files = useInfiniteQuery({
    queryKey: ["code-review", "files", id], initialPageParam: 1,
    queryFn: ({ pageParam }) => getFiles(pr, pageParam),
    getNextPageParam: (last, pages) => last.rows.length === 30 && pages.length < 100
      && pages.length * 30 < pr.changedFiles ? pages.length + 1 : undefined,
    retry: false, staleTime: Infinity,
  });
  const rows = files.data?.pages.flatMap((page) => page.rows) ?? [];
  const visible = rows.filter((entry) => entry.filename.toLowerCase().includes(filter.toLowerCase()));
  return <div className={cn("cr-changes", wrap && "cr-wrap")}>
    <div className="mb-4 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
      <input className="cr-input max-w-64" aria-label={t("filter")} placeholder={t("filter")} value={filter} onChange={(e) => setFilter(e.target.value)}/>
      <span>{viewed.length} / {pr.changedFiles} {t("viewed")}</span>
      <button className="cr-link ml-auto" onClick={() => void openExternalUrl(urlOf(pr) + "/files")}>{t("github")}</button>
    </div>
    {visible.map((file) => <Patch key={file.filename} file={file} pr={pr} wrap={wrap}
      viewed={viewed.includes(file.filename)} notes={notes} update={update}
      toggle={() => setViewed((old) => old.includes(file.filename) ? old.filter((x) => x !== file.filename) : [...old, file.filename])}/>)}
    {files.error && <p role="alert">{t(errorKey(files.error))} <button className="cr-link" onClick={refresh}>{t("refresh")}</button></p>}
    {files.isFetching && <LoaderCircle size={18} className="mx-auto animate-spin"/>}
    {files.hasNextPage && <button className="cr-button" disabled={files.isFetching} onClick={() => void files.fetchNextPage()}>{t("more")} · {rows.length}/{pr.changedFiles}</button>}
    {files.isSuccess && !files.hasNextPage && rows.length < pr.changedFiles && <p>{t("partial")}</p>}
    {files.isSuccess && !visible.length && <p>{t("empty")}</p>}
  </div>;
}

function Patch({ file, pr, viewed, toggle, notes, update, wrap }: {
  file: FileChange; pr: Detail; viewed: boolean; toggle: () => void;
  notes: LineNote[]; update: (notes: LineNote[]) => void; wrap: boolean;
}) {
  const t = useText();
  const [open, setOpen] = useState(!viewed);
  const [editing, edit] = useState<LineNote | null>(null);
  const path = file.filename;
  const threads = pr.reviewThreads.nodes.filter((x) => x.path === path && !x.isOutdated);
  const hunks = open && file.patch ? parsePatch("--- a/file\n+++ b/file\n" + file.patch)[0]?.hunks : [];
  return <section className="mb-4 min-w-0 overflow-hidden rounded-lg border border-border">
    <div className="flex items-center gap-2 bg-secondary/60 px-3 py-2 text-xs">
      <button className="flex min-w-0 flex-1 items-center gap-2 text-left" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronRight className={cn("shrink-0", open && "rotate-90")} size={14}/><FileCode2 size={14} className="shrink-0"/>
        <span className="break-all font-mono">{file.previous_filename && file.previous_filename + " → "}{path}</span>
      </button>
      <span className="cr-plus">+{file.additions}</span><span className="cr-minus">−{file.deletions}</span>
      <label className="flex items-center gap-1"><input type="checkbox" checked={viewed} onChange={() => { toggle(); setOpen(viewed); }}/>{t("viewed")}</label>
    </div>
    {open && (hunks?.length ? <div className={cn("text-xs", !wrap && "overflow-x-auto")}>
      {hunks.map((hunk, idx) => <div key={idx} className={wrap ? "w-full" : "min-w-full w-max"}>
        <pre className="bg-blue-500/10 px-3 py-1 text-muted-foreground">{hunk.header}</pre>
        {hunk.lines.map((line, i) => {
          const side = line.newNo === null ? "LEFT" : "RIGHT";
          const number = (line.newNo ?? line.oldNo)!;
          const matches = (n: LineNote) => n.path === path && n.side === side && n.line === number;
          const note = notes.find(matches);
          const active = editing && matches(editing);
          const existing = threads.filter((x) => x.line === number && x.diffSide === side);
          return <Fragment key={i}>
            <div className={cn("cr-line group", "cr-" + line.kind)}>
              <span>{line.oldNo}</span><span>{line.newNo}</span>
              {pr.state === "OPEN" ? <button className="opacity-0 group-hover:opacity-100 focus:opacity-100" aria-label={t("inline") + " " + number}
                onClick={() => edit(note ?? { path, line: number, side, body: "" })}><Plus size={14}/></button> : <span/>}
              <pre>{line.kind === "add" ? "+" : line.kind === "del" ? "−" : " "} {line.text}</pre>
            </div>
            {existing.map((x, index) => <div className="cr-note" key={index}>{x.comments.nodes.map((c) =>
              <p key={c.url}><strong>{c.author?.login}</strong> {c.body}</p>)}</div>)}
            {note && !active && <div className="cr-note flex items-center justify-between gap-2">
              <button className="text-left" onClick={() => edit(note)}>{t("draft")} · {note.body}</button>
              <button aria-label={t("remove")} onClick={() => update(notes.filter((n) => !matches(n)))}><X size={15}/></button>
            </div>}
            {active && <div className="cr-note">
              <textarea autoFocus className="cr-input" aria-label={t("inline")} rows={3} value={editing.body} onChange={(e) => edit({ ...editing, body: e.target.value })}/>
              <div className="mt-1 flex gap-2"><button className="cr-button" disabled={!editing.body.trim()} onClick={() => {
                update([...notes.filter((n) => !matches(n)), editing]); edit(null);
              }}>{t("save")}</button><button className="cr-link" onClick={() => edit(null)}>{t("cancel")}</button></div>
            </div>}
          </Fragment>;
        })}
      </div>)}
    </div> : <p className="p-3 text-sm text-muted-foreground">{t("noPatch")}</p>)}
  </section>;
}
