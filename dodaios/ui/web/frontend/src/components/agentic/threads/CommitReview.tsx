import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, Copy, FileCode2, Folder, GitCommitHorizontal, RefreshCw, Search, X } from "lucide-react";
import { useT, useUiLanguage } from "@/i18n";
import { cn } from "@/lib/utils";
import { DiffView } from "../sidePanel/explorer/DiffView";
import { Counts, useColors } from "../sidePanel/explorer/ReviewFile";
import { scmApi, type CommitDetails, type CommitFile, type CommitFileDiff, type GraphCommit } from "../sidePanel/git/scm/scmApi";
import { commitHunks } from "./commitHunks";

const LargeDiff = lazy(() => import("../sidePanel/git/scm/MonacoDiff"));
const action = "inline-flex shrink-0 items-center gap-1 rounded-md p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-30";
const note = "p-5 text-center text-sm text-muted-foreground";
const key = (name: string) => "thread_overview." + name;

function CopyValue({ value }: { value: string }) {
  const t = useT();
  const [state, set] = useState<"idle" | "ok" | "error">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = window.setTimeout(() => set("idle"), 1800);
    return () => clearTimeout(timer);
  }, [state]);
  return <button type="button" className={action} aria-label={t(key("copy")) + " " + value} title={value}
    onClick={async () => {
      try { await navigator.clipboard.writeText(value); set("ok"); }
      catch { set("error"); }
    }}>
    {state === "ok" ? <Check className="size-4 text-success" /> : state === "error" ?
      <X className="size-4 text-destructive" /> : <Copy className="size-3.5" />}
  </button>;
}

function changeTone({ letter }: CommitFile) {
  if (letter === "D") return "text-destructive";
  if (["A", "M", "C", "R", "T"].includes(letter)) return "text-success";
  return "";
}

function Status({ file }: { file: CommitFile }) {
  return <code className={cn("ml-auto text-xs", changeTone(file))}>{file.letter}</code>;
}

function Directory({ name, files }: { name: string; files: CommitFile[] }) {
  const green = files.some(file => changeTone(file) === "text-success");
  const red = files.some(file => file.letter === "D");
  return <summary className={cn(
    "flex cursor-pointer items-center gap-1.5 rounded px-1 py-1.5 hover:bg-secondary [&::-webkit-details-marker]:hidden",
    green && !red && "text-success", red && !green && "text-destructive",
  )}>
    <ChevronRight className="size-3 shrink-0 text-muted-foreground" />
    <Folder className="size-4 shrink-0 fill-current fill-opacity-20" />
    <span className="truncate">{name}</span>
    {green && red && <span className="ml-auto flex gap-1 font-mono text-xs font-semibold">
      <span className="text-success">+</span><span className="text-destructive">−</span>
    </span>}
  </summary>;
}

function Tree({ files, active, jump, prefix = "" }: {
  files: CommitFile[]; active: string; jump: (path: string) => void; prefix?: string;
}) {
  const groups = new Map<string, CommitFile[]>();
  const leaves: CommitFile[] = [];
  for (const file of files) {
    const rest = file.path.slice(prefix.length);
    const slash = rest.indexOf("/");
    if (slash < 0) { leaves.push(file); continue; }
    const dir = rest.slice(0, slash);
    if (!groups.has(dir)) groups.set(dir, []);
    groups.get(dir)!.push(file);
  }
  return <>
    {[...groups].map(([dir, children]) => <details open key={dir} className="[&[open]>summary>svg:first-child]:rotate-90">
      <Directory name={dir} files={children} />
      <div className="ml-2 border-l border-border pl-2">
        <Tree files={children} active={active} jump={jump} prefix={prefix + dir + "/"} />
      </div>
    </details>)}
    {leaves.map(file => <button key={file.path} type="button" title={file.path} aria-current={file.path === active}
      className={cn("flex w-full items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-secondary aria-[current=true]:bg-accent/15",
        changeTone(file))}
      onClick={() => jump(file.path)}>
      <FileCode2 className="size-3.5 shrink-0" />
      <span className="truncate">{file.path.slice(prefix.length)}</span><Status file={file} />
    </button>)}
  </>;
}

function FilePatch({ workspace, sha, file, active }: {
  workspace: string; sha: string; file: CommitFile; active: boolean;
}) {
  const t = useT();
  const host = useRef<HTMLElement>(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  const [open, setOpen] = useState(true);
  const [data, setData] = useState<CommitFileDiff>();
  const [failed, fail] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    if (near || !host.current) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) setNear(true);
    }, { rootMargin: "300px" });
    observer.observe(host.current);
    return () => observer.disconnect();
  }, [near]);
  useEffect(() => {
    if (!near || !open || data) return;
    let live = true;
    fail(false);
    void scmApi.commitFile(workspace, sha, file.path, file.original)
      .then(result => { if (live) setData(result); })
      .catch(() => { if (live) fail(true); });
    return () => { live = false; };
  }, [near, open, data, workspace, sha, file, attempt]);
  const diff = useMemo(() => data && !data.binary ? commitHunks(data.before ?? "", data.after ?? "") : null, [data]);
  const colors = useColors(diff?.hunks, file.path);
  const loading = <p className={note}>{t(key("loading"))}</p>;
  return <article ref={host} data-commit-file={file.path} className={cn("rounded-lg border bg-background", active ? "border-accent/60" : "border-border")}>
    <header className="sticky top-0 z-[3] flex items-center gap-2 rounded-t-lg border-b border-border bg-card px-3 py-1.5 text-xs">
      <button type="button" className="flex min-w-0 flex-1 items-center gap-2 text-left" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronRight className={cn("size-4 shrink-0", open && "rotate-90")} />
        <code className="break-all font-semibold">{file.original && file.original + " → "}{file.path}</code>
      </button>
      {diff && <Counts {...diff} />}<Status file={file} /><CopyValue value={file.path} />
    </header>
    {open && <div className="overflow-hidden rounded-b-lg">
      {failed ? <p className={note} role="alert">{t(key("history_error"))} <button type="button" className="underline" onClick={() => retry(attempt + 1)}>{t("common.retry")}</button></p>
        : !data ? loading : data.binary ? <p className={note}>{t(key("binary_file"))}</p>
        : !diff ? <div className="h-[55vh]"><Suspense fallback={loading}><LargeDiff path={file.path} before={data.before ?? ""} after={data.after ?? ""} /></Suspense></div>
        : diff.hunks.length ? <DiffView hunks={diff.hunks} colors={colors} />
        : <p className={note}>{t(key("no_text"))}</p>}
    </div>}
  </article>;
}

function Changes({ workspace, commit }: { workspace: string; commit: GraphCommit }) {
  const t = useT();
  const locale = useUiLanguage();
  const [details, setDetails] = useState<CommitDetails>();
  const [failed, fail] = useState(false);
  const [attempt, retry] = useState(0);
  const [query, filter] = useState("");
  const [active, activate] = useState("");
  const content = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    fail(false);
    void scmApi.commit(workspace, commit.id).then(result => { if (live) setDetails(result); })
      .catch(() => { if (live) fail(true); });
    return () => { live = false; };
  }, [workspace, commit.id, attempt]);
  if (failed) return <p role="alert" className={note}>{t(key("history_error"))} <button type="button" className="underline" onClick={() => retry(attempt + 1)}>{t("common.retry")}</button></p>;
  if (!details) return <p className={note}>{t(key("loading"))}</p>;
  const files = details.files.filter(file => (file.path + " " + file.original).toLowerCase().includes(query.trim().toLowerCase()));
  function jump(path: string) {
    activate(path);
    for (const el of content.current?.querySelectorAll<HTMLElement>("[data-commit-file]") ?? []) {
      if (el.dataset.commitFile === path) el.scrollIntoView({ block: "start" });
    }
  }
  return <div className="flex min-h-0 flex-1 flex-col md:flex-row">
    <aside className="flex max-h-[28vh] shrink-0 flex-col gap-3 border-b border-border p-3 text-xs md:max-h-none md:w-[26%] md:max-w-80 md:border-b-0 md:border-r">
      <label className="flex items-center gap-2 rounded-md border border-border bg-card px-2.5 py-2 focus-within:ring-1 focus-within:ring-ring">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input aria-label={t(key("filter_files"))} placeholder={t(key("filter_files"))} value={query} onChange={e => { filter(e.target.value); activate(""); content.current?.scrollTo?.(0, 0); }}
          className="min-w-0 flex-1 bg-transparent outline-none" />
      </label>
      <div className="flex items-center justify-between font-medium text-muted-foreground">{t(key("files"))}<span>{files.length}</span></div>
      <div className="min-h-0 overflow-auto scrollbar-jarvis"><Tree key={query} files={files} active={active} jump={jump} /></div>
    </aside>
    <div ref={content} className="min-h-0 min-w-0 flex-1 space-y-4 overflow-auto overscroll-contain p-4 scrollbar-jarvis">
      <div className="rounded-lg border border-border bg-card">
        <div className="p-4">
          <h3 className="break-words text-base font-semibold">{commit.subject}</h3>
          {details.message.includes("\n") && <p className="mt-2 whitespace-pre-wrap break-words text-sm text-muted-foreground">{details.message.split("\n").slice(1).join("\n").trim()}</p>}
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <strong className="text-foreground">{details.author}</strong>
            <time>{new Date(details.date * 1000).toLocaleString(locale)}</time>
            <span className="ml-auto flex min-w-0 items-center"><code className="truncate">{details.id}</code><CopyValue value={details.id} /></span>
          </div>
        </div>
        {details.stat && <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">{details.stat}</p>}
      </div>
      {files.map(file => <FilePatch key={file.path} file={file} workspace={workspace} sha={commit.id} active={active === file.path} />)}
      {!files.length && <p className={note}>{t(key(details.files.length ? "no_match" : "no_text"))}</p>}
    </div>
  </div>;
}

export function CommitReview({ workspace, history, failed, refresh, close }: {
  workspace: string; history?: GraphCommit[]; failed: boolean; refresh: () => void; close: () => void;
}) {
  const t = useT();
  const locale = useUiLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const [selected, select] = useState("");
  useEffect(() => {
    if (selected && !history?.some(item => item.id === selected)) select("");
  }, [selected, history]);
  const index = history?.findIndex(c => c.id === selected) ?? -1;
  const commit = history?.[index];
  useEffect(() => {
    const el = dialog.current!;
    el.showModal?.();
    return () => el.close?.();
  }, []);
  const dates = new Map<string, GraphCommit[]>();
  for (const item of history ?? []) {
    const day = new Date(item.date * 1000).toLocaleDateString(locale, { dateStyle: "long" });
    if (!dates.has(day)) dates.set(day, []);
    dates.get(day)!.push(item);
  }
  return <dialog ref={dialog} aria-label={t(key("commits"))}
    className={cn("m-auto max-h-[94vh] max-w-[96vw] rounded-xl border border-border bg-background p-0 text-foreground shadow-2xl backdrop:bg-black/50", commit ? "h-[90vh] w-[94vw]" : "w-[56rem]")}
    onKeyDown={e => { if (e.key === "Escape") e.stopPropagation(); }}
    onCancel={e => { e.preventDefault(); close(); }}
    onClick={e => { if (e.target === e.currentTarget) close(); }}>
    <div className={cn("flex max-h-[90vh] flex-col", commit && "h-full")}>
      <header className="flex shrink-0 items-center gap-2 border-b border-border bg-card px-4 py-3 text-sm">
        {commit ? <button type="button" className={action} onClick={() => select("")}><ArrowLeft className="size-4" />{t(key("commits"))}</button>
          : <><GitCommitHorizontal className="size-5 text-muted-foreground" /><h2 className="font-semibold">{t(key("commits"))}</h2></>}
        <span className="hidden text-xs text-muted-foreground sm:inline">{t(key("recent"))}</span>
        <div className="ml-auto flex items-center gap-1 text-xs">
          {commit && history ? <>
            <button type="button" aria-label={t(key("prev"))} title={t(key("prev"))} className={action} disabled={index === 0} onClick={() => select(history[index - 1].id)}><ChevronLeft className="size-4" /></button>
            <span className="tabular-nums">{index + 1} / {history.length}</span>
            <button type="button" aria-label={t(key("next"))} title={t(key("next"))} className={action} disabled={index === history.length - 1} onClick={() => select(history[index + 1].id)}><ChevronRight className="size-4" /></button>
          </> : <button type="button" className={action} aria-label={t(key("refresh"))} onClick={refresh}><RefreshCw className="size-4" /></button>}
          <button type="button" className={action} aria-label={t("common.close")} onClick={close}><X className="size-4" /></button>
        </div>
      </header>
      {commit ? <Changes key={commit.id} workspace={workspace} commit={commit} /> :
        <div className="overflow-auto overscroll-contain px-5 pb-5 scrollbar-jarvis">
          {!history?.length && <p className={note}>{t(key(failed ? "history_error" : history ? "empty" : "loading"))}</p>}
          {[...dates].map(([day, items]) => <section key={day}>
            <h3 className="flex items-center gap-2 py-3 text-xs text-muted-foreground"><GitCommitHorizontal className="size-4" />{day}</h3>
            <div className="divide-y divide-border overflow-hidden rounded-lg border border-border">
              {items.map(item => <div key={item.id} className="flex items-center gap-1 px-3 hover:bg-secondary/60">
                <button type="button" className="min-w-0 flex-1 py-3 text-left" onClick={() => select(item.id)}>
                  <span className="block break-words text-sm font-semibold hover:text-accent">{item.subject}</span>
                  <span className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
                    <span className="truncate">{item.author}</span><time>{new Date(item.date * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}</time>
                  </span>
                </button>
                <button type="button" className="font-mono text-xs text-muted-foreground hover:text-accent" onClick={() => select(item.id)}>{item.id.slice(0, 7)}</button>
                <CopyValue value={item.id} />
              </div>)}
            </div>
          </section>)}
        </div>}
    </div>
  </dialog>;
}
