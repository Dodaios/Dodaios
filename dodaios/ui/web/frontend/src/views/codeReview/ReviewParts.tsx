import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { LoaderCircle, CheckCircle2, ChevronDown, ChevronRight, CircleDashed, CircleMinus, FileDiff, GitCommitHorizontal, ListChecks, MessageSquare, XCircle } from "lucide-react";
import { useUiLanguage } from "@/i18n";
import { openExternalUrl, safeHttpUrl } from "@/lib/openExternal";
import { folderViewId } from "@/store/panelWorkspace";
import { scmApi } from "@/components/agentic/sidePanel/git/scm/scmApi";
import { DiffDialog, type DiffSource } from "@/components/agentic/sidePanel/git/scm/DiffDialog";
import "@/components/agentic/sidePanel/git/scm/scm.css";
import { cn } from "@/lib/utils";
import { useText, type Check, type Commit } from "./api";
import { localDiff, useLabels, type Card, type LocalFile, type Work } from "./agentWork";

export type Section = "summary" | "commits" | "checks" | "changes";
type Fact = boolean | null | undefined;

export function MainStatus({ local, github, pr, remote = true, checking = false }: { remote?: boolean; local: Fact; github: Fact; pr?: number | null; checking?: boolean }) {
  const t = useLabels();
  const status = (name: string, value: Fact, custom?: string) => {
    const loading = checking && !custom;
    const Icon = loading ? LoaderCircle : value == null ? CircleDashed : value ? CheckCircle2 : CircleMinus;
    return <span className="cr-fact">
      <Icon aria-hidden size={16} className={cn(loading ? "animate-spin" : value && "cr-plus", (loading || !value) && "text-muted-foreground")}/>
      <span>{name}</span><strong aria-busy={loading}>{loading ? t("pending") : custom || t(value == null ? "unknown" : value ? "yes" : "no")}</strong>
    </span>;
  };
  if (!remote && local == null) return null;
  return <div className="cr-facts">
    {remote && status("GitHub PR", pr === undefined ? undefined : Boolean(pr), pr ? "#" + pr : pr === null ? t("noPR") : undefined)}
    {remote && status(t("remote"), github)}
    {status(t("local"), local)}
  </div>;
}

export function Tabs({ active, change, commits, files, checks, messages, children }: {
  active: Section; change: (tab: Section) => void; commits?: number; files?: number; checks?: number;
  messages?: number; children?: ReactNode;
}) {
  const t = useLabels();
  const tabs = [
    ["summary", MessageSquare, messages], ["commits", GitCommitHorizontal, commits],
    ["checks", ListChecks, checks], ["changes", FileDiff, files],
  ] as const;
  return <div className="cr-tabs">{tabs.map(([id, Icon, count]) =>
    <button key={id} type="button" aria-pressed={id === active} onClick={() => change(id)}>
      <Icon size={16}/>{t(id)}{count !== undefined && <span>{count}</span>}
    </button>)}{children}</div>;
}

export function Count({ added, removed }: { added: number; removed: number }) {
  return <div className="cr-count"><span className="cr-plus">+{added}</span><span className="cr-minus">−{removed}</span></div>;
}

export function CommitList({ commits, folder, more, url }: { commits: Commit[]; folder?: string; more?: boolean; url?: string }) {
  const t = useLabels();
  const label = useText();
  const lang = useUiLanguage();
  const [picked, pick] = useState("");
  const [diff, setDiff] = useState<DiffSource>();
  const id = folder ? folderViewId(folder) : "";
  const detail = useQuery({ queryKey: ["code-review", "commit", id, picked],
    queryFn: () => scmApi.commit(id, picked), enabled: Boolean(id && picked), retry: false });
  return <div className="cr-rows">
    {!commits.length && <p className="cr-empty">{t("emptyCommits")}</p>}
    {commits.map((c) => {
      const link = safeHttpUrl(c.url);
      const date = c.timestamp ? new Date(c.timestamp * 1000) : c.committedDate ? new Date(c.committedDate) : null;
      return <div key={c.oid}>
        <button className="cr-data-row" disabled={!link && !folder}
          onClick={() => link ? void openExternalUrl(link) : pick(picked === c.oid ? "" : c.oid)}>
          <GitCommitHorizontal size={19}/><span className="min-w-0 flex-1">
            <strong>{c.messageHeadline}</strong>
            <span className="mt-1 block text-muted-foreground">{[c.author?.name, date?.toLocaleDateString(lang)].filter(Boolean).join(" · ")}</span>
          </span>
          <code>{c.oid.slice(0, 7)}</code>
        </button>
        {picked === c.oid && <div className="px-8 pb-4">
          {detail.isError ? label("failed") : detail.data?.files.map((f) =>
            <button key={f.path} className="block break-all py-1 text-left hover:underline" onClick={() => setDiff({
              title: f.path + " · " + c.oid.slice(0, 7), path: f.path,
              load: () => scmApi.commitFile(id, c.oid, f.path, f.original),
            })}>{f.path}</button>)}
        </div>}
      </div>;
    })}
    {more && (url ? <button className="cr-link" onClick={() => void openExternalUrl(url + "/commits")}>{label("more")}</button> : <p>{t("limited")}</p>)}
    {diff && <DiffDialog source={diff} onClose={() => setDiff(undefined)}/>}
  </div>;
}

export function CheckList({ checks, more, url }: { checks: Check[]; more?: boolean; url?: string }) {
  const t = useLabels();
  const label = useText();
  return <div className="cr-rows">
    {!checks.length && <p className="cr-empty">{t("emptyChecks")}</p>}
    {checks.map((check, i) => {
      const status = check.conclusion ?? check.state ?? check.status ?? "";
      const good = status === "SUCCESS";
      const fail = ["FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"].includes(status);
      const Icon = good ? CheckCircle2 : fail ? XCircle : CircleDashed;
      const link = safeHttpUrl(check.detailsUrl ?? check.targetUrl);
      const state = good ? "passed" : fail ? "failed" : ["CANCELLED", "SKIPPED", "NEUTRAL", "STALE"].includes(status) ?
        "skipped" : status === "UNKNOWN" ? "unknown" : status === "IN_PROGRESS" ? "running" : "pending";
      return <button key={i} className="cr-data-row" disabled={!link} onClick={() => link && void openExternalUrl(link)}>
        <Icon size={18} className={cn(good ? "cr-plus" : fail ? "cr-minus" : "text-muted-foreground")}/>
        <span className="flex-1">{check.name || check.context}</span>
        <span className="text-muted-foreground" title={status}>{t(state)}</span>
      </button>;
    })}
    {more && url && <button className="cr-link" onClick={() => void openExternalUrl(url + "/checks")}>{label("more")}</button>}
  </div>;
}

function LocalPatch({ file, work, card, pending }: { file: LocalFile; work: Work; card: Card; pending: boolean }) {
  const [open, toggle] = useState(false);
  const t = useText();
  const diff = useQuery({ queryKey: ["code-review", "diff", card.id, file.commit ?? work.head, file.path, pending],
    queryFn: () => localDiff(card, file.commit ? { ...work, head: file.commit } : work, file.path, pending), enabled: open, retry: false });
  const Icon = open ? ChevronDown : ChevronRight;
  return <div>
    <button className="cr-data-row" aria-expanded={open} onClick={() => toggle(!open)}>
      <Icon size={16}/><span className="flex-1 break-all font-mono">{file.path}</span>{file.commit && <code>{file.commit.slice(0, 7)}</code>}
      {file.added != null && file.removed != null && <Count added={file.added} removed={file.removed}/>}
    </button>
    {open && <div className="overflow-x-auto text-[13px]">
      {diff.isFetching && <span>…</span>}
      {diff.isError && <p role="alert">{t("stale")}</p>}
      {diff.data && !diff.data.hunks.length && <p className="p-3">{t("noPatch")}</p>}
      {diff.data?.hunks.map((h, i) => <div key={i} className="w-max min-w-full">
        <pre className="bg-secondary px-3 py-1">{h.header}</pre>
        {h.lines.map((l, n) => <div className={"cr-line cr-" + l.kind} key={n}>
          <span>{l.old_no}</span><span>{l.new_no}</span><span>{l.kind === "del" ? "−" : l.kind === "add" ? "+" : " "}</span>
          <pre>{l.text}</pre></div>)}
      </div>)}
    </div>}
  </div>;
}

export function LocalFiles({ work, card }: { work: Work; card: Card }) {
  const t = useLabels();
  if (!work.pending?.length && !work.files?.length) return <p className="cr-empty">{t("emptyFiles")}</p>;
  return <div className="cr-rows">
    {work.pending?.length ? <h3>{t("uncommitted")}</h3> : null}
    {work.pending?.map((file) => <LocalPatch key={(file.commit ?? "pending") + ":" + file.path} file={file} card={card} work={work} pending/>)}
    {work.pending?.length && work.files?.length ? <h3>{t("committed")}</h3> : null}
    {work.files?.map((file) => <LocalPatch key={(file.commit ?? "pending") + ":" + file.path} file={file} card={card} work={work} pending={false}/>)}
    {work.partial && <p>{t("limited")}</p>}
  </div>;
}
