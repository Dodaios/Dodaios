import * as Dialog from "@radix-ui/react-dialog";
import { ArrowUpRight, CheckCircle2, Cloud, CloudUpload, Laptop, Loader2, RefreshCw, Server, X } from "lucide-react";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { BrandedSelect } from "@/components/ui/select";
import { useT } from "@/i18n";
import type { CloudEnvironmentOption } from "@/lib/agentCloudApi";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";

interface Destination {
  target: string;
  runner: string;
  label: string;
  mode: "computer" | "bundle" | "environment";
  seat?: string;
  computer?: string;
  user?: string;
  pin?: string;
  portal?: string;
  available?: boolean;
}
interface Preview extends Destination {
  id: string;
  digest: string;
  changes?: string;
  archive?: string;
  base?: string;
  prompt: string;
  files: string[];
  omitted: string[];
  bytes: number;
  head: string;
  environment: string;
  /** "github": starts from the published commit plus the patch; "upload": a copy of the files. */
  source?: "github" | "upload";
  folder?: string;
  repo?: string;
  branch?: string;
}
interface RecordText {
  seq: number;
  text: string;
  messages: number;
  excluded: number[];
}
interface Result {
  verified?: boolean;
  phase: "sending" | "verifying" | "unknown" | "running" | "failed" | "done";
  answer?: string;
  exit?: string;
}
interface Receipt extends Destination, Result {
  id: string;
  url?: string;
  remote?: string;
}
const button = "inline-flex min-h-8 items-center justify-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";
const primary = cn(button, "bg-foreground text-background hover:bg-foreground/90");
const field = "w-full rounded-lg border border-border bg-background px-3 py-2 text-sm focus-visible:outline-ring";
const details = "max-h-44 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-secondary/60 p-3 font-mono text-xs leading-relaxed select-text";
const errors = new Set(["brief_failed", "missing", "environment", "offline", "busy", "permissions", "changed", "unsafe", "size", "repository", "publish", "login", "setup", "untracked", "restart"]);

/** A refusal: a stable reason plus the files the person has to change. */
class Refusal extends Error {
  readonly files: string[];
  constructor(reason: string, files: string[] = []) { super(reason); this.files = files; }
}

async function request<T>(sid: string, data?: Record<string, unknown>): Promise<T> {
  const res = await fetch("/api/agent-chat/sessions/" + encodeURIComponent(sid) + "/handoff", data
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }
    : { cache: "no-store" });
  const result = await res.json().catch(() => ({}));
  // No route at all: the app updated its window but still runs the previous
  // backend until it restarts. Retrying cannot help; a restart does.
  if (res.status === 404 && result?.detail === "Not Found") throw new Refusal("restart");
  if (res.status === 413 || result?.detail?.[0]?.type === "string_too_long") throw new Refusal("size");
  if (!res.ok) throw new Refusal(String(result?.detail ?? ""), Array.isArray(result?.files) ? result.files.map(String) : []);
  return result;
}

/** Both entry points belong to this composer, even in a split view. */
const OpenCloud = createContext<((anchor: HTMLButtonElement | null) => void) | null>(null);

export function useCloudHandoff() {
  return useContext(OpenCloud);
}

export function ThreadCloudShortcut() {
  const open = useCloudHandoff();
  const t = useT();
  if (!open) return null;
  const label = t("ide_threads.transfer.cloud_action");
  return <button type="button" aria-label={label} title={label} aria-haspopup="dialog"
    data-testid="thread-handoff" onClick={(event) => open(event.currentTarget)}
    className="inline-flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-full px-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
    <CloudUpload size={16} aria-hidden />
    <span className="hidden [@container_(min-width:640px)]:inline">{label}</span>
  </button>;
}

export function ThreadHandoff({ sid, running, children }: { sid: string; running: boolean; children: ReactNode }) {
  const t = useT();
  const word = (key: string) => t("ide_threads.transfer." + key);
  const [open, setOpen] = useState(false);
  const [job, setJob] = useState<Receipt>();
  const [choices, setChoices] = useState<Destination[]>([]);
  const [target, setTarget] = useState("");
  const [text, setText] = useState("");
  const [record, setRecord] = useState<RecordText>();
  const [preparing, setPreparing] = useState(false);
  const [manual, setManual] = useState(false);
  const [environment, setEnvironment] = useState("");
  const [environments, setEnvironments] = useState<CloudEnvironmentOption[]>([]);
  const [preview, setPreview] = useState<Preview>();
  const [consent, setConsent] = useState(false);
  /** Files Git does not track yet travel too; off leaves them on this computer. */
  const [newFiles, setNewFiles] = useState(true);
  const [tab, setTab] = useState<"cloud" | "computer" | "recover">("cloud");
  const reader = tab === "recover";
  const opener = useRef<HTMLButtonElement | null>(null);
  const [search, setSearch] = useState("");
  const [found, setFound] = useState<Result>();
  const [patch, setPatch] = useState("");
  const [error, setError] = useState("");
  const [errorFiles, setErrorFiles] = useState<string[]>([]);
  const [restarting, setRestarting] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const dest = choices.find((v) => v.target === target);
  const result = job ?? found;
  const completed = result?.phase === "running" || result?.phase === "done";
  const safe = completed && result?.verified === true;
  const context = { text, history: record?.text, seq: record?.seq };

  useEffect(() => {
    let live = true;
    if (sid) void request<Receipt>(sid).then((receipt) => {
      if (live && receipt?.id) setJob({ ...receipt, phase: "unknown" });
    }).catch(() => { /* An older server may lack the action. Opening it checks again. */ });
    return () => { live = false; };
  }, [sid]);

  async function run(fn: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError(""); setErrorFiles([]);
    try { await fn(); }
    catch (e) {
      const known = e instanceof Error && errors.has(e.message);
      setError(known ? e.message : "unavailable");
      setErrorFiles(known && e instanceof Refusal ? e.files : []);
    } finally { pending.current = false; setBusy(false); }
  }

  async function check(id: string) {
    try {
      setJob(await request<Receipt>(sid, { action: "check", id }));
    } catch (e) {
      setJob((v) => v && { ...v, phase: "unknown" });
      throw e;
    }
  }

  useEffect(() => {
    if (!job || !open || ["done", "failed"].includes(job.phase)) return;
    const timer = window.setInterval(() => void run(() => check(job.id)), 10000);
    return () => window.clearInterval(timer);
  }, [job, open, sid]);

  function reset() {
    setPatch(""); setConsent(false); setPreview(undefined); setFound(undefined); setError(""); setErrorFiles([]);
  }
  async function review(withNew: boolean) {
    setPreview(await request<Preview>(sid, { action: "preview", target, environment, ...context, new_files: withNew }));
  }
  async function restart() {
    setRestarting(true);
    try {
      const res = await fetch("/api/settings/restart-app", { method: "POST" });
      // 409: a running mission would stop. The window goes away on success.
      if (!res.ok) { setError(res.status === 409 ? "restart_blocked" : "restart_failed"); setRestarting(false); }
    } catch {
      setError("restart_failed"); setRestarting(false);
    }
  }
  async function load() {
    reset();
    setRecord(undefined); setManual(false);
    setTab("cloud"); setTarget(""); setChoices([]); setText(""); setNewFiles(true);
    const receipt = await request<Receipt>(sid);
    if (receipt.id) {
      setJob({ ...receipt, phase: "unknown" });
      await check(receipt.id);
      return;
    }
    setJob(undefined);
    const options = await request<RecordText & { choices: Destination[]; runner: string }>(sid, { action: "options" });
    if (!options.runner || options.seq == null) throw new Refusal("restart");
    const allowed = options.choices.filter((c) => c.mode === "computer" || c.runner === options.runner);
    setChoices(allowed);
    setRecord(options);
    if (!allowed.some((c) => c.mode !== "computer")) setTab("computer");
  }
  async function prepareBrief() {
    setPreparing(true);
    try {
      const prepared = await request<RecordText & { brief: string }>(sid, { action: "brief", seq: record?.seq });
      if (!prepared.brief?.trim()) throw new Refusal("brief_failed");
      setText(prepared.brief);
      setRecord(prepared);
    } catch (e) {
      // A failed read-only turn can itself advance the event sequence.
      await load();
      throw e;
    } finally { setPreparing(false); }
  }
  function openCloud(anchor: HTMLButtonElement | null) {
    opener.current = anchor;
    setOpen(true);
    void run(load);
  }
  async function pick(value: Destination) {
    reset(); setTarget(value.target); setEnvironment(""); setEnvironments([]);
    if (value.mode === "environment") {
      const data = await request<{ environments: CloudEnvironmentOption[] }>(sid, { action: "environments", target: value.target });
      setEnvironments(data.environments);
      if (!data.environments.length) setError("environment");
    }
  }
  async function start() {
    if (!preview || !consent) return;
    const { id, digest } = preview;
    setJob({ ...preview, phase: "sending" });
    reset();
    try {
      setJob(await request<Receipt>(sid, { action: "start", target, ...context, environment, id, digest, confirm: true, new_files: newFiles }));
    } catch (e) {
      const receipt = await request<Receipt>(sid);
      setJob(receipt.id ? { ...receipt, phase: "unknown" } : undefined);
      throw e;
    }
  }

  const status = (phase: Result["phase"]) => <span role="status" className={cn("flex items-center gap-2 text-sm font-medium",
    safe ? "text-emerald-500" : "text-amber-500")}>
    {safe ? <CheckCircle2 size={16} /> : <Laptop size={16} />}{word(completed && !safe ? reader ? "read_only" : "unverified" : phase)}
  </span>;
  const agree = (label: string) => <label className="flex items-start gap-2 text-sm">
    <input className="mt-1 shrink-0" type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
    {word(label)}
  </label>;

  return <>
    {sid && <Dialog.Root open={open} onOpenChange={(value) => { setOpen(value); if (value) void run(load); }}>
      {job && <div className="mb-1 flex flex-wrap items-center justify-end gap-2">
        {status(job.phase)}
        <Dialog.Trigger className={cn(button, "min-h-7 border-transparent py-1 text-xs text-muted-foreground")} data-testid="thread-handoff-status">
          <ArrowUpRight size={14} />{job.label}
        </Dialog.Trigger>
      </div>}
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[140] bg-scrim/40" />
        <Dialog.Content onCloseAutoFocus={(event) => {
          if (opener.current?.isConnected) { event.preventDefault(); opener.current.focus(); }
          opener.current = null;
        }} className="fixed left-1/2 top-1/2 z-[141] max-h-[88vh] w-[min(40rem,94vw)] -translate-x-1/2 -translate-y-1/2 space-y-4 overflow-auto rounded-2xl border border-border bg-popover p-5 text-sm text-popover-foreground shadow-float">
          <div className="flex items-center justify-between gap-2">
            <Dialog.Title className="text-base font-semibold">{word(!job && tab === "cloud" ? "cloud_action" : "title")}</Dialog.Title>
            <Dialog.Close aria-label={word("close")} className="rounded p-1 hover:bg-secondary"><X size={17} /></Dialog.Close>
          </div>
          <Dialog.Description className="text-muted-foreground">{word(job ? (safe ? "accepted" : "locked") : reader ? "reader" : "about")}</Dialog.Description>
          {!job && !preview && <>
            <div className="flex flex-wrap gap-2">
              {(["cloud", "computer", "recover"] as const).filter((v) => v !== "cloud" || choices.some((c) => c.mode !== "computer")).map((next) => <button key={next} disabled={busy}
                className={cn(button, tab === next && "bg-secondary")}
                aria-pressed={tab === next} onClick={() => { reset(); setTarget(""); setTab(next); }}>
                {next === "recover" ? word("recover") : t(next === "cloud" ? "ide_threads.machine_cloud" : "ide_threads.machine_computers")}
              </button>)}
            </div>
            <div className={cn("grid gap-2", tab !== "cloud" && "sm:grid-cols-2")}>
              {choices.filter((c, i) => tab === "cloud" ? c.mode !== "computer" : c.mode === "computer" && (!reader || choices.findIndex((v) => v.computer === c.computer) === i)).map((c) =>
                <button key={c.target} disabled={busy || c.available === false} aria-pressed={target === c.target}
                  onClick={() => void run(() => pick(c))}
                  className={cn("flex min-w-0 items-center gap-2 rounded-xl border border-border p-3 text-left hover:bg-secondary disabled:opacity-50",
                    target === c.target && "border-accent bg-accent/10")}>
                  {c.mode === "computer" ? <Server size={17} /> : <Cloud size={17} />}
                  <span className="min-w-0"><span className="block truncate font-medium">{c.label}</span>
                    <span className="block truncate text-xs text-muted-foreground">{c.available === false ? word("offline") : c.user ?? c.seat}</span></span>
                </button>)}
            </div>
            {!busy && !error && tab !== "cloud" && !choices.some((c) => c.mode === "computer") && <p>{word("offline")}</p>}
            {reader ? <>
              <input className={field} aria-label={word("code")} placeholder={word("code")} value={search}
                onChange={(e) => { reset(); setSearch(e.target.value.trim()); }} />
              <button className={button} disabled={busy || !dest || !/^[0-9a-f]{32}$/.test(search)}
                onClick={() => void run(async () => { setFound(await request<Result>(sid, { action: "read", target, id: search })); })}>{word("check")}</button>
            </> : <>
              {dest?.mode === "environment" && <BrandedSelect className={field} value={environment}
                ariaLabel={word("env")} placeholder={word("env")} onValueChange={setEnvironment}
                disabled={busy || !environments.length}
                options={environments.map((e) => ({ value: e.id, label: e.label, hint: e.detail }))} />}
              {preparing ? <p role="status">{word("preparing")}</p> : running ? <p>{word("busy")}</p> : record && <>
                {!text && !manual ? <div className="space-y-3 rounded-xl bg-secondary/60 p-4">
                  <p>{word("brief_help")}</p>
                  <div className="flex flex-wrap gap-2">
                    <button className={primary} disabled={busy} onClick={() => void run(prepareBrief)}>{word("prepare")}</button>
                    <button className={button} disabled={busy} onClick={() => { setManual(true); setError(""); }}>{word("manual")}</button>
                  </div>
                </div> : <label className="block space-y-1">
                  <span className="font-medium">{word(manual ? "manual" : "context")}</span>
                  <textarea rows={7} className={field} value={text} disabled={busy} onChange={(e) => { if (!e.target.value) setManual(true); setText(e.target.value); }} />
                </label>}
                <details>
                  <summary className="cursor-pointer font-medium">{word("history")} ({record.messages})</summary>
                  <textarea aria-label={word("history")} rows={7} className={field} value={record.text} disabled={busy}
                    onChange={(e) => setRecord({ ...record, text: e.target.value })} />
                </details>
                <p className="text-xs text-muted-foreground">{word("exclusions")}</p>
                {!!record.excluded.length && <p className="break-all text-amber-500">{word("left")} ? {record.excluded.join(", ")}</p>}
                <label className="flex items-start gap-2 text-sm">
                  <input className="mt-1 shrink-0" type="checkbox" checked={newFiles} disabled={busy}
                    data-testid="thread-handoff-new-files" onChange={(e) => { reset(); setNewFiles(e.target.checked); }} />
                  {word("new_files")}
                </label>
                <button className={primary} disabled={busy || !dest || !record.text.trim() || !text.trim() || (dest.mode === "environment" && !environment)}
                  onClick={() => void run(() => review(newFiles))}>{word("review")}</button>
              </>}
            </>}
          </>}
          {preview && !job && <>
            <h3 className="break-all font-medium">{preview.label} · {preview.user ?? preview.seat} {preview.environment}</h3>
            {preview.folder && <p className="break-all text-xs text-muted-foreground" data-testid="thread-handoff-source">
              {word("project")} <span className="font-mono">{preview.folder}</span>
              {preview.branch && <> · <span className="font-mono">{preview.repo ? preview.repo + " " : ""}{preview.branch}</span></>}
            </p>}
            <p>{word(preview.mode === "bundle" && preview.source === "github" ? "github" : preview.mode)}</p>
            <p className="break-all font-mono text-xs">{preview.base && preview.base !== preview.head && preview.base + " ? "}{preview.head}</p>
            {preview.changes && <pre className={details}>{preview.changes}</pre>}
            <pre className={details}>{preview.prompt}</pre>
            {preview.archive && <details><summary className="cursor-pointer">{word("history")} ? {preview.archive}</summary>
              <pre className={details}>{record?.text}</pre></details>}
            <p className="text-xs text-muted-foreground">{word("exclusions")}</p>
            {preview.files.length > 0 && <details><summary className="cursor-pointer">{word("files")} ({preview.files.length} · {Math.ceil(preview.bytes / 1024)} KiB)</summary>
              <pre className={details}>{preview.files.join("\n")}</pre></details>}
            {preview.omitted.length > 0 && <details open><summary className="cursor-pointer text-amber-500">{word("left")} ({preview.omitted.length})</summary>
              <pre className={details}>{preview.omitted.join("\n")}</pre></details>}
            {agree("confirm")}
            <div className="flex justify-between gap-2">
              <button className={button} onClick={reset}>{word("back")}</button>
              <button className={primary} disabled={busy || !consent} onClick={() => void run(start)}>{word("send")}</button>
            </div>
          </>}
          {result && <>
            {status(result.phase)}
            {job && <>
              <p className="break-all font-medium">{job.label} · {job.user ?? job.seat}</p>
              <div>{word("code")}<pre className={details}>{job.id}{job.remote && "\n" + job.remote}</pre></div>
              <p className="text-xs text-muted-foreground">{word(job.mode === "computer" ? "reader" : "portal")}</p>
              <div className="flex flex-wrap gap-2">
                <button className={button} disabled={busy} onClick={() => void run(() => check(job.id))}><RefreshCw size={14} />{word("check")}</button>
                {job.portal && <button className={button} onClick={() => void openExternalUrl(job.url || job.portal!)}>{word("open")}</button>}
              </div>
            </>}
            {result.answer && <pre className={details}>{result.answer}</pre>}
            {((job?.mode ?? dest?.mode) === "computer" && ["done", "failed"].includes(result.phase)
              || (job?.mode === "environment" && result.phase === "done")) &&
              <button className={button} disabled={busy} onClick={() => void run(async () => {
                const data = await request<{ patch: string }>(sid, { action: "patch", target: job?.target ?? target, id: job?.id ?? search });
                setPatch(data.patch || word("empty"));
              })}>{word("patch")}</button>}
            {patch && <pre className={details}>{patch}</pre>}
            {job && !["sending", "verifying", "running"].includes(job.phase) && <>
              {agree("verify")}
              <button className={button} disabled={!consent || busy} onClick={() => void run(async () => {
                await request(sid, { action: "release", id: job.id, confirm: true });
                reset(); setJob(undefined); setOpen(false);
              })}>{word("release")}</button>
            </>}
          </>}
          {busy && <Loader2 className="animate-spin" size={18} />}
          {error && <div role="alert" className="space-y-2 text-destructive">
            <p>{word(error)}</p>
            {errorFiles.length > 0 && <pre className={details} data-testid="thread-handoff-files">{errorFiles.join("\n")}</pre>}
            {newFiles && dest && text.trim() && !preview && (error === "untracked" || error === "unsafe" || error === "size") &&
              <button type="button" className={button} disabled={busy}
                onClick={() => { setNewFiles(false); void run(() => review(false)); }}>{word("leave_new")}</button>}
            {(error === "restart" || error === "restart_failed") && <button type="button" className={button}
              disabled={restarting} onClick={() => void restart()}>
              {restarting ? <Loader2 className="animate-spin" size={14} /> : <RefreshCw size={14} />}{word("restart_now")}
            </button>}
          </div>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>}
    <OpenCloud.Provider value={sid && !job ? openCloud : null}>
      {(!sid || !job) && children}
    </OpenCloud.Provider>
  </>;
}
