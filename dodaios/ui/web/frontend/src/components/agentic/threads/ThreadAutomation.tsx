import { useEffect, useState } from "react";
import { ChevronRight, GitCommitHorizontal, Repeat2, RefreshCw } from "lucide-react";
import { useLocaleChunk, useT, useUiLanguage } from "@/i18n";
import { Button } from "@/components/ui/button";
import { LoopInterval, intervalParts, intervalMinutes, intervalLabel } from "./LoopInterval";
import { cn } from "@/lib/utils";
import { folderViewId } from "@/store/panelWorkspace";
import { DiffDialog, type DiffSource } from "../sidePanel/git/scm/DiffDialog";
import { onHistoryChange, scmApi, type CommitDetails, type GraphCommit } from "../sidePanel/git/scm/scmApi";
import "../sidePanel/git/scm/scm.css";

const key = (name: string) => "thread_overview." + name;
const button = "rounded-md bg-secondary px-2.5 py-1.5 text-xs hover:bg-secondary/70 disabled:opacity-50";
const field = "min-w-0 rounded-md border border-border bg-background px-2 py-1.5 text-sm focus:ring-1 focus:ring-ring";
const inset = "mx-2 mb-1.5 flex flex-col gap-2 rounded-lg border border-border p-2 text-xs text-muted-foreground";
type Props = { visible: boolean; row: string };

export function ThreadCommits({ folder, revision, visible, row }: Props & { folder: string; revision: number }) {
  const ready = useLocaleChunk("thread_overview");
  const t = useT();
  const locale = useUiLanguage();
  const [open, setOpen] = useState(false);
  const [limit, setLimit] = useState(5);
  const [total, setTotal] = useState<number>();
  const [history, setHistory] = useState<GraphCommit[]>();
  const [more, setMore] = useState(false);
  const [selected, select] = useState("");
  const [details, setDetails] = useState<CommitDetails>();
  const [diff, setDiff] = useState<DiffSource>();
  const [refresh, reload] = useState(0);
  const [failed, fail] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const id = folder ? folderViewId(folder) : "";

  useEffect(() => {
    if (!visible || !id) return;
    const update = () => reload(n => n + 1);
    const unsubscribe = onHistoryChange(update);
    window.addEventListener("focus", update);
    return () => { unsubscribe(); window.removeEventListener("focus", update); };
  }, [visible, id]);

  useEffect(() => {
    if (!visible || !id) return;
    const controller = new AbortController();
    const { signal } = controller;
    void scmApi.commitCount(id, signal).then(({ count }) => {
      if (!signal.aborted) setTotal(count);
    }).catch(() => {
      // A folder outside Git or a server without this route has no reliable count.
      if (!signal.aborted) setTotal(undefined);
    });
    return () => controller.abort();
  }, [visible, id, revision, refresh]);

  useEffect(() => {
    if (!visible || !open || !id) return;
    const controller = new AbortController();
    const { signal } = controller;
    fail(false);
    scmApi.graph(id, "current", 0, limit, signal).then(page => {
      if (signal.aborted) return;
      setHistory(page.commits);
      setMore(page.more);
    }).catch(() => { if (!signal.aborted) fail(true); });
    return () => controller.abort();
  }, [visible, open, id, revision, refresh, limit]);

  useEffect(() => {
    if (!selected) return;
    let live = true;
    setDetails(undefined);
    setDetailError(false);
    scmApi.commit(id, selected).then(data => { if (live) setDetails(data); })
      .catch(() => { if (live) setDetailError(true); });
    return () => { live = false; };
  }, [id, selected, refresh]);

  if (!ready) return null;
  return <>
    <button type="button" className={row} data-testid="overview-commits" disabled={!id} aria-expanded={open}
      onClick={() => setOpen(!open)}>
      <GitCommitHorizontal className="size-4 text-muted-foreground" />
      {t(key("commits"))}
      <span className="ml-auto truncate text-xs tabular-nums text-muted-foreground" title={t(key("recent"))}>
        {total?.toLocaleString(locale)}
      </span>
      <ChevronRight className={cn("size-3.5 text-muted-foreground", open && "rotate-90")} />
    </button>
    {open && <div className="mx-2 mb-1 max-h-80 overflow-y-auto scrollbar-jarvis">
      <div className="flex items-center justify-between pl-1 text-xs text-muted-foreground">
        {t(key(failed ? "history_error" : !history ? "loading" : history.length ? "recent" : "empty"))}
        <button type="button" aria-label={t(key("refresh"))} className="rounded p-1.5 hover:bg-secondary" onClick={() => reload(refresh + 1)}>
          <RefreshCw className="size-3.5" />
        </button>
      </div>
      {!failed && history?.map(commit => <div key={commit.id} className="ml-2 border-l border-border pl-1">
        <button type="button" aria-expanded={selected === commit.id} title={commit.subject}
          className="relative block w-full rounded-md px-2 py-1.5 text-left hover:bg-secondary"
          onClick={() => select(selected === commit.id ? "" : commit.id)}>
          <span className="absolute -left-2 top-3 size-[7px] rounded-full border border-accent bg-background" />
          <span className="block truncate text-sm">{commit.subject}</span>
          <span className="flex gap-2 text-xs text-muted-foreground">
            <code className="text-accent">{commit.id.slice(0, 7)}</code>
            <span className="flex-1 truncate">{commit.author}</span>
            <time title={new Date(commit.date * 1000).toLocaleString(locale)}>
              {new Date(commit.date * 1000).toLocaleDateString(locale, { day: "numeric", month: "short" })}
            </time>
          </span>
        </button>
        {selected === commit.id && <div className={inset}>
          {detailError ? t(key("history_error")) : details?.id !== selected ? t(key("loading")) : <>
            <p className="whitespace-pre-wrap break-words">{details.message}</p>
            <p>{details.stat}</p>
            {details.files.map(file => <button key={file.path} type="button" title={file.path}
              className="flex gap-2 text-left hover:text-foreground" onClick={() => setDiff({
                title: file.path + " (" + selected.slice(0, 7) + ")", path: file.path,
                load: () => scmApi.commitFile(id, selected, file.path, file.original),
              })}><code className="shrink-0">{file.letter}</code>
              <span className="min-w-0">
                <span className="block truncate text-foreground">{file.path.split("/").pop()}</span>
                {file.path.includes("/") && <span className="block truncate" dir="rtl">
                  <bdi dir="ltr">{file.path.slice(0, file.path.lastIndexOf("/"))}</bdi>
                </span>}
              </span></button>)}
          </>}
        </div>}
      </div>)}
      {!failed && more && limit < 100 && <button type="button" className={row}
        onClick={() => setLimit(Math.min(limit + 15, 100))}>{t(key("older"))}</button>}
    </div>}
    {diff && <DiffDialog source={diff} onClose={() => setDiff(undefined)} />}
  </>;
}

type Loop = { state: string; prompt: string; minutes: number; next: number };
type Operation = "save" | "pause" | "resume" | "remove";

export function ThreadLoop({ sessionId, visible, row }: Props & { sessionId: string }) {
  const ready = useLocaleChunk("thread_overview");
  const t = useT();
  const locale = useUiLanguage();
  const url = "/api/agent-chat/sessions/" + encodeURIComponent(sessionId) + "/loop";
  const [open, setOpen] = useState(false);
  const [loop, setLoop] = useState<Loop | null>();
  const [editing, edit] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [interval, setIntervalParts] = useState(() => intervalParts(60));
  const minutes = intervalMinutes(interval);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const [retry, refresh] = useState(0);
  const [unsupported, setUnsupported] = useState(false);
  useEffect(() => {
    if (!visible || !sessionId || pending) return;
    const controller = new AbortController();
    const { signal } = controller;
    const load = async () => {
      try {
        const response = await fetch(url, { signal, cache: "no-store" });
        if (signal.aborted) return;
        setUnsupported(response.status === 404);
        if (response.status === 404) window.clearInterval(timer);
        if (!response.ok) throw Error();
        const data = await response.json();
        if (!signal.aborted) { setLoop(data.loop); setError(false); }
      } catch {
        if (!signal.aborted) setError(true);
      }
    };
    const timer = window.setInterval(load, 30000);
    void load();
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [url, pending, visible, sessionId, retry]);

  const [saveError, setSaveError] = useState(false);
  const change = async (operation: Operation) => {
    if (pending || (operation === "save" && (!minutes || !prompt.trim()))) return;
    setPending(true);
    setSaveError(false);
    try {
      const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation, ...(operation === "save" && { prompt, minutes }) }) });
      if (!response.ok) throw Error();
      setLoop((await response.json()).loop);
      edit(false);
      if (operation === "remove") { setIntervalParts(intervalParts(60)); setPrompt(""); setOpen(false); }
    } catch { setSaveError(true); }
    finally { setPending(false); }
  };
  const paused = loop?.state === "paused";
  const active = loop?.state === "scheduled" || loop?.state === "running";
  const label = (value: number) => intervalLabel(value, t);
  if (!ready) return null;
  return <>
    <button type="button" data-testid="overview-loop" className={row} aria-expanded={open} disabled={!sessionId}
      onClick={() => setOpen(!open)}>
      <Repeat2 className={cn("size-4", active ? "text-accent" : "text-muted-foreground")} />
      {t(key("loop"))}
      <span className="ml-auto truncate text-xs text-muted-foreground">{loop && (active ? label(loop.minutes) : t(key(paused ? "paused" : "stopped")))}</span>
      <ChevronRight className={cn("size-3.5 text-muted-foreground", open && "rotate-90")} />
    </button>
    {open && <div className={inset}>
      {unsupported && <p>{t(key("loop_server"))}</p>}
      {error ? <button type="button" className={button} onClick={() => refresh(retry + 1)}>{t(key("retry"))}</button>
      : loop === undefined ? t(key("loading"))
      : !loop || editing ? <form className="flex flex-col gap-3 text-sm text-foreground"
        onSubmit={event => { event.preventDefault(); void change("save"); }}>
        <textarea required maxLength={16384} rows={3}
          className={cn(field, "resize-y border-border-strong bg-input p-2 placeholder:text-foreground-faint focus:border-accent focus:outline-none")}
          aria-label={t(key("prompt"))} placeholder={t(key("prompt"))} value={prompt} onChange={event => setPrompt(event.target.value)} />
        <LoopInterval parts={interval} onChange={setIntervalParts} paused={paused} />
        <div className="flex gap-2">
          {editing && <Button type="button" size="sm" variant="secondary" disabled={pending}
            className="min-w-0 px-2" onClick={() => edit(false)}>{t(key("cancel"))}</Button>}
          <Button type="submit" size="sm" className="min-w-0 flex-1 px-2"
            disabled={!prompt.trim() || !minutes || pending}>{t(key(loop ? "save" : "start"))}</Button>
        </div>
      </form> : <>
        <p className="whitespace-pre-wrap break-words text-sm text-foreground">{loop.prompt}</p>
        <div className="flex flex-col gap-1 text-sm text-foreground-secondary">
          <div className="flex flex-wrap justify-between gap-x-1">
            {t(key("interval"))}<span className="tabular-nums text-accent">{label(loop.minutes)}</span>
          </div>
          {active && loop.next > 0 && <div className="flex flex-wrap justify-between gap-x-1">
            {t(key("next"))}<time className="tabular-nums">{new Date(loop.next).toLocaleString(locale,
              { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time>
          </div>}
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(paused || active) && <>
            <Button type="button" size="sm" variant="secondary" disabled={pending} className="flex-1 px-2"
              onClick={() => void change(paused ? "resume" : "pause")}>
              {t(key(paused ? "resume" : "pause"))}</Button>
            <Button type="button" size="sm" variant="secondary" disabled={pending} className="flex-1 px-2" onClick={() => {
              setPrompt(loop.prompt); setIntervalParts(intervalParts(loop.minutes)); edit(true);
            }}>{t(key("edit"))}</Button>
          </>}
          <Button type="button" size="sm" variant="ghost" disabled={pending} className="px-2 text-muted-foreground"
            onClick={() => void change("remove")}>{t(key("remove"))}</Button>
        </div>
      </>}
      {saveError && <p role="alert">{t(key("save_error"))}</p>}
    </div>}
  </>;
}
