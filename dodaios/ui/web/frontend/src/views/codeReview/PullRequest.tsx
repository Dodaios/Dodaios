import { useState } from "react";
import ReactMarkdown from "react-markdown";
import { ArrowLeft, Check, CheckCircle2, CircleDashed, CircleX, GitMerge, GitPullRequest, Github, Link2, Pencil, Pin, PinOff, Plus, X } from "lucide-react";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { openExternalUrl, safeHttpUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { useUiLanguage } from "@/i18n";
import { Changes } from "./Changes";
import { DecisionDialog } from "./DecisionDialog";
import { useLabels, type Work } from "./agentWork";
import { CheckList, CommitList, Count, MainStatus, Tabs, type Section } from "./ReviewParts";
import { ReviewMark } from "./ReviewMark";
import { ReviewChat } from "./ReviewChat";
import { keyOf, rollup, urlOf, useText, type Detail, type LineNote, type Note } from "./api";

export function StatusIcon({ status }: { status?: string }) {
  const ok = status && ["SUCCESS", "APPROVED"].includes(status);
  const bad = status && ["FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "CONFLICTING", "CHANGES_REQUESTED", "ACTION_REQUIRED"].includes(status);
  const Icon = ok ? CheckCircle2 : bad ? CircleX : CircleDashed;
  return status ? <span title={status} aria-label={status} className={cn("inline-flex shrink-0", ok ? "cr-plus" : bad ? "cr-minus" : "text-muted-foreground")}>
    <Icon size={14} />
  </span> : null;
}

// Contributor content never mounts chat actions, live embeds or remote tracking images.
export function Markdown({ text }: { text: string }) {
  return <div className="cr-prose prose prose-sm prose-neutral max-w-none dark:prose-invert">
    <ReactMarkdown skipHtml components={{
      img: ({ alt }) => <span>{alt}</span>,
      a: ({ href, children }) => safeHttpUrl(href) ?
        <button className="cr-link" onClick={() => void openExternalUrl(href!)}>{children}</button> : <span>{children}</span>,
    }}>{text}</ReactMarkdown>
  </div>;
}

function Activity({ pr, jump }: { pr: Detail; jump: () => void }) {
  const t = useText();
  const lang = useUiLanguage();
  const notes: (Note & { file?: string; resolved?: boolean; outdated?: boolean })[] = [
    ...pr.comments.nodes, ...pr.reviews.nodes.filter((review) => review.body || review.state !== "COMMENTED"),
    ...pr.reviewThreads.nodes.flatMap((thread) => thread.comments.nodes.map((note) => ({
      ...note, file: thread.path + ":" + (thread.line ?? thread.originalLine ?? ""), resolved: thread.isResolved, outdated: thread.isOutdated,
    }))),
  ];
  const limited = [pr.comments, pr.reviews, pr.reviewThreads, ...pr.reviewThreads.nodes.map((r) => r.comments)]
    .some((set) => set.totalCount > set.nodes.length);
  notes.sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return <section className="mt-8 border-t border-border pt-5">
    <h3 className="mb-3 font-semibold">{t("activity")} · {notes.length}</h3>
    {!notes.length && <p className="text-sm text-muted-foreground">{t("silent")}</p>}
    {notes.map((item) => <article key={item.url} className="mb-5">
      <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <StatusIcon status={item.state}/><strong>{item.author?.login}</strong>
        {item.state && <span>{item.state.replaceAll("_", " ").toLowerCase()}</span>}
        {item.file && <button className="cr-link break-all" onClick={jump}>{item.file}</button>}
        {item.resolved && t("resolved")}{item.outdated && t("outdated")}
        <button className="ml-auto hover:underline" onClick={() => void openExternalUrl(item.url)}>{new Date(item.createdAt).toLocaleString(lang)}</button>
      </div>
      <Markdown text={item.body}/>
    </article>)}
    {limited && <button className="cr-link" onClick={() => void openExternalUrl(urlOf(pr))}>{t("partial")}</button>}
  </section>;
}

function Metadata({ pr, edit, checksTab }: { pr: Detail; checksTab: () => void; edit: (action: string, value?: string) => void }) {
  const manage = pr.state === "OPEN" && ["ADMIN", "MAINTAIN", "WRITE", "TRIAGE"].includes(pr.repository.viewerPermission);
  const t = useText();
  const checks = rollup(pr)?.contexts;
  const reviewers = pr.reviewRequests.nodes.map((r) => r.requestedReviewer?.login ?? t("teamName"));
  const conflict = pr.mergeable === "CONFLICTING";
  return <aside className="cr-meta">
    <section>
      <h3>{t("agent")}</h3>
      {pr.agents?.length ? pr.agents.map((a) => <button key={a.thread} className="block w-full text-left hover:underline" onClick={() => openCodingThread(a.thread)}>
        <span className="flex items-center gap-1.5 font-medium"><ReviewMark label={a.name} small/>{a.name || t("thread")}</span>
        {a.model && <span className="block break-all text-xs text-muted-foreground">{a.model}</span>}
        <span className="mt-1 line-clamp-2 text-xs text-muted-foreground">{a.title || t("thread")} ↗</span>
      </button>) : <span className="text-muted-foreground">{t("unknown")}</span>}
    </section>
    <section>
      <h3 className="flex items-center justify-between">{t("reviewers")}
        {pr.state === "OPEN" && (manage || pr.viewerDidAuthor) && <button className="cr-icon" aria-label={t("REVIEWER")} onClick={() => edit("REVIEWER")}><Plus size={14}/></button>}
      </h3>
      <span>{reviewers.join(", ") || t("none")}</span>
      {pr.reviewDecision && <div className="mt-2 flex items-center gap-1"><StatusIcon status={pr.reviewDecision}/>{pr.reviewDecision.replaceAll("_", " ").toLowerCase()}</div>}
    </section>
    <section>
      <button className="cr-data-row !p-0" onClick={checksTab}>
        <StatusIcon status={rollup(pr)?.state}/><strong>{t("checks")}</strong>
        <span className="ml-auto">{checks?.totalCount ?? 0} →</span>
      </button>
    </section>
    <section><h3 className="flex items-center justify-between">{t("labels")}
      {manage && <button className="cr-icon" aria-label={t("ADD_LABEL")} onClick={() => edit("ADD_LABEL")}><Plus size={14}/></button>}
    </h3>
      <div className="flex flex-wrap gap-1">{pr.labels.nodes.length ? pr.labels.nodes.map((label) =>
        <span key={label.name} className="flex max-w-full items-center gap-1.5 rounded-full bg-secondary px-2 py-1 text-xs">
          <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: "#" + label.color }}/><span className="truncate">{label.name}</span>
          {manage && <button aria-label={t("REMOVE_LABEL") + " " + label.name} onClick={() => edit("REMOVE_LABEL", label.name)}><X size={12}/></button>}
        </span>) : t("none")}</div>
    </section>
    {pr.state === "OPEN" && <section>
      <div className="flex items-center gap-2">
        <StatusIcon status={pr.mergeable}/>
        {t(conflict ? "conflicts" : pr.mergeable === "MERGEABLE" ? "clean" : "pending")}
      </div>
      {pr.mergeQueueEntry && <p>{t("queue")} #{pr.mergeQueueEntry.position}</p>}
      {pr.autoMergeRequest && <p>{t("auto")} · {pr.autoMergeRequest.mergeMethod}</p>}
    </section>}
  </aside>;
}

type Props = { work?: Work; pr: Detail; pinned: boolean; togglePin: () => void; back: () => void; refresh: () => void };
const drafts = new Map<string, LineNote[]>();

export function PullRequest({ pr, pinned, togglePin, back, refresh, work }: Props) {
  const t = useText();
  const lang = useUiLanguage();
  const l = useLabels();
  const [section, change] = useState<Section>("summary");
  const checks = rollup(pr)?.contexts;
  const matching = work?.head === pr.headRefOid;
  const commits = pr.history?.nodes.map((n) => n.commit) ?? (matching ? work?.commits : undefined) ?? [];
  const [expanded, expand] = useState(false);
  const paragraphs = pr.body?.trim().split(/\n\s*\n/) ?? [];
  const excerpt = paragraphs.slice(0, 2).join("\n\n").slice(0, 650).trim();
  const brief = excerpt.replace(/\n+#{1,6}\s+[^\n]+$/, "").trim();
  const long = pr.body?.trim().length > brief.length;
  const [copied, setCopied] = useState(false);
  const [dialog, open] = useState("");
  const [label, chooseLabel] = useState("");
  const draftKey = [pr.login, keyOf(pr), pr.baseRefOid, pr.headRefOid].join(":");
  const [notes, setNotes] = useState<LineNote[]>(() => drafts.get(draftKey) ?? []);
  const update = (next: LineNote[]) => { setNotes(next); if (next.length) drafts.set(draftKey, next); else drafts.delete(draftKey); };
  const state = pr.isDraft && pr.state === "OPEN" ? "draft" : pr.state.toLowerCase();
  const auto = pr.autoMergeRequest ? "DISABLE" : "ENABLE";
  const canAuto = pr.autoMergeRequest ? pr.viewerCanDisableAutoMerge : pr.viewerCanEnableAutoMerge;
  const copy = async () => {
    try { await navigator.clipboard.writeText(urlOf(pr)); setCopied(true); setTimeout(() => setCopied(false), 1800); }
    catch (error) { console.warn("Clipboard unavailable", error); open("copy"); }
  };
  return <>
    <div className="cr-toolbar">
      <button className="cr-icon cr-back" aria-label={t("back")} onClick={back}><ArrowLeft size={17}/></button>
      <span className={cn("cr-state", "cr-state-" + state)}>{state === "merged" ? <GitMerge size={15}/> : <GitPullRequest size={15}/>}{t(state)}</span>
      {!work && <span className="truncate">{pr.repo} #{pr.number}</span>}
      <div className="ml-auto flex items-center gap-1">
        <button className="cr-icon" title={t(pinned ? "unpin" : "pin")} aria-label={t(pinned ? "unpin" : "pin")} aria-pressed={pinned} onClick={togglePin}>{pinned ? <PinOff size={15}/> : <Pin size={15}/>}</button>
        <button className="cr-icon" title={t("copy")} aria-label={t("copy")} onClick={() => void copy()}>{copied ? <Check size={15}/> : <Link2 size={15}/>}</button>
        <button className="cr-icon" title={t("github")} aria-label={t("github")} onClick={() => void openExternalUrl(urlOf(pr))}><Github size={16}/></button>
      </div>
      {pr.state === "OPEN" && <>
        <button className="cr-button" onClick={() => open("COMMENT")}>{t("review")}{notes.length > 0 && " (" + notes.length + ")"}</button>
        <button className="cr-button" disabled={pr.viewerDidAuthor || pr.isDraft} title={pr.viewerDidAuthor ? t("own") : undefined} onClick={() => open("APPROVE")}>{t("APPROVE")}</button>
        {canAuto && <button className="cr-button" onClick={() => open(auto)}>{t(auto)}</button>}
      </>}
    </div>
    <div className="cr-heading">
      <h2>{pr.title}</h2>
      {pr.viewerCanUpdate && <button className="cr-icon" aria-label={t("title")} onClick={() => open("TITLE")}><Pencil size={15}/></button>}
    </div>
    <div className="cr-byline">
      <strong>{pr.author?.login}</strong>
      <span>{new Date(pr.createdAt).toLocaleDateString(lang)}</span>
      <code>{pr.headRefName}</code> → <code>{pr.baseRefName}</code>
    </div>
    <MainStatus local={pr.localMain ?? (matching ? work?.localMain : null)}
      github={pr.githubMain ?? (state === "merged" && pr.baseRefName === "main" ? true : undefined)}
      pr={pr.number}/>
    <Tabs active={section} change={change} commits={pr.history?.totalCount ?? (commits.length || undefined)}
      files={pr.changedFiles} checks={checks?.totalCount ?? 0} messages={pr.comments.totalCount + pr.reviewThreads.totalCount}>
      <Count added={pr.additions} removed={pr.deletions}/>
    </Tabs>
    {pr.partial && <div className="px-5 text-sm text-muted-foreground">{t("partial")}</div>}
    <div className="cr-scroll" key={section}>
      {section === "changes" && <Changes pr={pr} notes={notes} update={update} refresh={refresh}/>}
      {section === "commits" && (pr.history || commits.length ?
        <CommitList commits={commits} url={urlOf(pr)} more={Boolean(pr.history && pr.history.totalCount > commits.length)}/> :
        <button className="cr-link m-6" onClick={() => void openExternalUrl(urlOf(pr) + "/commits")}>{t("github")} · {l("commits")}</button>)}
      {section === "checks" && <CheckList checks={checks?.nodes ?? []}
        more={Boolean(checks && checks.totalCount > checks.nodes.length)} url={urlOf(pr)}/>}
      {section === "summary" && <div className="cr-summary">
        <article className="min-w-0">
          <div className="cr-description">
            <h3>{l("description")}</h3>
            <Markdown text={(expanded ? pr.body : brief) || t("noDescription")}/>
            {long && <button className="cr-link mt-3" onClick={() => expand(!expanded)}>{t(expanded ? "less" : "more")}</button>}
          </div>
          <Activity pr={pr} jump={() => change("changes")}/>
        </article>
        <Metadata pr={pr} checksTab={() => change("checks")} edit={(action, value) => { chooseLabel(value ?? ""); open(action); }}/>
      </div>}
    </div>
    <ReviewChat pr={pr}/>
    {dialog && <DecisionDialog pr={pr} initial={dialog} label={label} notes={notes} close={() => open("")}
      completed={(review) => { if (review) update([]); open(""); refresh(); }}/>}
  </>;
}
