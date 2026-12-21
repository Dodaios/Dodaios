import { lazy, Suspense, useContext, useRef, useState, type FormEvent, type UIEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowDownUp, ArrowLeft, Check, Copy, ExternalLink, FileDiff, GitCommitHorizontal, GitPullRequest, LoaderCircle, Lock,
  MessageSquare, Pencil, X,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { pullRequestOfUrl, usePullRequestPanelStore, type PullRequestRef } from "@/store/idePullRequest";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { PULL_REQUEST_TONE } from "@/components/agentic/pullRequestTone";
import { useT } from "@/i18n";
import { errorKey, getDetail, keyOf, takePrefetched, urlOf, type Detail, type LineNote } from "@/views/codeReview/api";
import "@/views/codeReview/review.css";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import {
  checksOf, checksState, checksSummary, groupChecks, mergeMethods, panelKey, pickMergeMethod, primaryControl,
  type MergeMethod, type PullRequestCheck,
} from "./pullRequestModel";
import {
  Avatar, CheckIcon, DecisionGlyph, GHOST_XS, ICON_XS, POPUP, Segmented, useAgo, usePopover, usePrText,
} from "./pullRequestParts";
import { ApproveAction, BaseBranch, CheckoutMenu, MoreActions, PrimaryAction, useDecision, type RunDecision } from "./PullRequestActions";
import { PullRequestArtifacts } from "./PullRequestArtifacts";
import { PullRequestComposer } from "./PullRequestComposer";
import { PullRequestSummary } from "./PullRequestSummary";
import { PullRequestTimeline } from "./PullRequestTimeline";

// The diff and the agent chat are heavy and only some readers open them: they load on first use.
const Changes = lazy(async () => ({ default: (await import("@/views/codeReview/Changes")).Changes }));
const ReviewChat = lazy(async () => ({ default: (await import("@/views/codeReview/ReviewChat")).ReviewChat }));

/** How often an open pull request is read again while the tab is on screen. */
export const POLL_MS = 30_000;
/** A pull request read before shows at once when its tab comes back. */
const KEEP_MS = 30 * 60_000;

const METHOD_KEY = "dodaios.agenticIde.pullRequest.mergeMethod.";
/** Scrolled this far past the title, the header folds to one line. */
const CONDENSE_PX = 96;

type View = "summary" | "timeline" | "code" | "artifacts";

function readMethod(repo: string): string | null {
  try {
    return localStorage.getItem(METHOD_KEY + repo.toLowerCase());
  } catch {
    return null;
  }
}

function useMergeMethod(pr: Detail): [MergeMethod, (method: MergeMethod) => void] {
  const [saved, setSaved] = useState(() => readMethod(pr.repo));
  const choose = (method: MergeMethod) => {
    setSaved(method);
    try {
      localStorage.setItem(METHOD_KEY + pr.repo.toLowerCase(), method);
    } catch {
      /* the choice holds for this window only */
    }
  };
  return [pickMergeMethod(mergeMethods(pr), saved), choose];
}

function stateTone(pr: Detail): string {
  if (pr.state === "MERGED") return PULL_REQUEST_TONE.merged;
  if (pr.state === "CLOSED") return PULL_REQUEST_TONE.closed;
  if (pr.isInMergeQueue || pr.mergeQueueEntry) return PULL_REQUEST_TONE.queued;
  return pr.isDraft ? PULL_REQUEST_TONE.draft : PULL_REQUEST_TONE.open;
}

/** Copies its own text on a click and shows that it did. */
function CopyableCode({ value, label, testId, className }: { value: string; label: string; testId: string; className?: string }) {
  const t = usePrText();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch (error) {
      console.warn("Clipboard unavailable", error);
      useEventStore.getState().pushToast("error", t("copy_failed"));
    }
  };
  return <button type="button" data-testid={testId} title={copied ? t("copied") : label} aria-label={label} onClick={() => void copy()}
    className={cn("inline-flex min-w-0 items-center gap-1 rounded px-1 font-mono hover:bg-secondary hover:text-foreground", className)}>
    <span className="truncate">{value}</span>
    {copied ? <Check className="h-3 w-3 shrink-0 text-success" /> : <Copy className="h-3 w-3 shrink-0 opacity-60" />}
  </button>;
}

function TitleEditor({ pr, run, pending }: { pr: Detail; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const [editing, setEditing] = useState<string | null>(null);
  const save = async () => { if (editing?.trim() && await run({ action: "TITLE", text: editing })) setEditing(null); };
  if (editing !== null) {
    return <form className="flex items-center gap-1" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <input autoFocus aria-label={t("edit_title")} value={editing} maxLength={256} data-testid="pr-title-input"
        onChange={(event) => setEditing(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") setEditing(null); }}
        className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-2 text-sm font-semibold outline-none focus:border-muted-foreground" />
      <button type="submit" aria-label={t("save")} disabled={pending !== null || !editing.trim()} className={ICON_XS}><Check className="h-3.5 w-3.5" /></button>
      <button type="button" aria-label={t("cancel")} className={ICON_XS} onClick={() => setEditing(null)}><X className="h-3.5 w-3.5" /></button>
    </form>;
  }
  return <div className="group flex min-w-0 items-start gap-1">
    <h2 data-testid="pr-title" className="min-w-0 flex-1 text-sm font-semibold leading-snug [overflow-wrap:anywhere]">{pr.title}</h2>
    {pr.viewerCanUpdate && pr.state === "OPEN" && <button type="button" aria-label={t("edit_title")} data-testid="pr-edit-title"
      onClick={() => setEditing(pr.title)} className={cn(ICON_XS, "opacity-0 group-hover:opacity-100 focus-visible:opacity-100")}>
      <Pencil className="h-3.5 w-3.5" />
    </button>}
  </div>;
}

/** The checks line beside the tabs; its icon opens the checks, worst first. */
function ChecksStatus({ checks }: { checks: PullRequestCheck[] }) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const summary = checksSummary(checks);
  const state = checksState(checks);
  const groups = groupChecks(checks);
  return <div ref={box} className="relative ml-auto flex min-w-0 flex-1 justify-end">
    <button type="button" data-testid="pr-checks-summary" aria-label={t("checks_label", { summary: t(summary.key, summary.vars) })}
      aria-expanded={open} disabled={checks.length === 0} onClick={() => setOpen(!open)}
      className="flex min-w-0 items-center gap-1.5 rounded px-1 text-xs text-muted-foreground hover:text-foreground disabled:hover:text-muted-foreground">
      <CheckIcon status={state === "failing" ? "failure" : state === "pending" ? "pending" : state === "none" ? "skipped" : "success"} />
      <span className="truncate">{t(summary.key, summary.vars)}</span>
    </button>
    {open && <div data-testid="pr-checks-popover" className={cn(POPUP, "absolute right-0 top-full mt-1 max-h-80 w-72 overflow-y-auto")}>
      {(["attention", "running", "done"] as const).filter((group) => groups[group].length > 0).map((group) => <div key={group}>
        <p className="px-2 pb-0.5 pt-1.5 text-[11px] font-medium text-muted-foreground">{t(`checks_group.${group}`)}</p>
        {groups[group].map((check, index) => <button key={`${check.name}:${index}`} type="button" disabled={!check.url}
          onClick={() => void openWebLink(check.url)}
          className="flex w-full min-w-0 items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary disabled:hover:bg-transparent">
          <CheckIcon status={check.status} /><span className="min-w-0 flex-1 truncate">{check.name}</span>
        </button>)}
      </div>)}
    </div>}
  </div>;
}

function Loading() {
  const t = usePrText();
  return <div role="status" aria-busy="true" className="flex items-center gap-2 px-4 py-3 text-xs text-muted-foreground">
    <LoaderCircle className="h-3.5 w-3.5 animate-spin" />{t("loading")}
  </div>;
}

/** Line comments started on the Code tab, kept per revision until they are sent. */
const drafts = new Map<string, LineNote[]>();

function PullRequestDetail({ pr, refresh, refreshing, onBack }: { pr: Detail; refresh: () => void; refreshing: boolean; onBack: () => void }) {
  const t = usePrText();
  const ago = useAgo();
  const [view, setView] = useState<View>("summary");
  const [condensed, setCondensed] = useState(false);
  const [asking, setAsking] = useState(false);
  const [order, setOrder] = useState<"newest" | "oldest">("newest");
  const [finishReview, setFinishReview] = useState(0);
  const draftKey = [pr.login, keyOf(pr), pr.baseRefOid, pr.headRefOid].join(":");
  const [notes, setNotes] = useState<LineNote[]>(() => drafts.get(draftKey) ?? []);
  const scroller = useRef<HTMLDivElement>(null);
  const updateNotes = (next: LineNote[]) => {
    setNotes(next);
    if (next.length) drafts.set(draftKey, next);
    else drafts.delete(draftKey);
  };
  const checks = checksOf(pr);
  const control = primaryControl(pr, checksState(checks));
  const [method, setMethod] = useMergeMethod(pr);
  const { pending, run } = useDecision(pr);
  const tone = stateTone(pr);
  const onScroll = (event: UIEvent<HTMLDivElement>) => {
    const top = event.currentTarget.scrollTop;
    if (!condensed && top > CONDENSE_PX) setCondensed(true);
    else if (condensed && top < 4) setCondensed(false);
  };
  const select = (next: View) => {
    setView(next);
    setCondensed(false);
    if (scroller.current) scroller.current.scrollTop = 0;
  };
  const commitCount = pr.history?.totalCount ?? 0;
  const commentCount = pr.comments.totalCount + pr.reviewThreads.nodes.reduce((sum, thread) => sum + thread.comments.totalCount, 0);
  const branches = <>
    <BaseBranch pr={pr} run={run} pending={pending} />
    <ArrowLeft aria-label={t("receives_from")} className="h-3.5 w-3.5 shrink-0 opacity-60" />
  </>;
  const size = (small: boolean) => <span data-testid={small ? undefined : "pr-size"} className={cn("ml-auto inline-flex shrink-0 items-baseline justify-end gap-2 tabular-nums", small ? "text-[11px]" : "text-xs")}>
    <button type="button" onClick={() => select("code")} className="inline-flex items-baseline gap-1 hover:text-foreground">
      <FileDiff aria-hidden className="h-3.5 w-3.5 self-center" />{small ? pr.changedFiles : t(pr.changedFiles === 1 ? "file" : "files", { count: pr.changedFiles })}
    </button>
    <span className="font-mono"><span className="text-[#1a7f37] dark:text-[#3fb950]">+{pr.additions}</span>{" "}<span className="text-[#cf222e] dark:text-[#f85149]">−{pr.deletions}</span></span>
  </span>;
  return <div data-testid="pr-detail" className="relative flex h-full min-h-0 flex-col bg-background text-foreground [container-type:inline-size]">
    <header className="grid min-w-0 shrink-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-2 border-b border-border/60">
      <div className="flex h-11 min-w-0 items-center gap-1 pl-4 text-xs text-muted-foreground">
        <button type="button" data-testid="pr-back" aria-label={t("all")} title={t("all")} onClick={onBack} className={cn(ICON_XS, "-ml-1.5")}>
          <ArrowLeft className="h-3.5 w-3.5" />
        </button>
        {condensed
          ? <span className="flex min-w-0 items-center gap-1.5">
            <button type="button" onClick={() => void openWebLink(urlOf(pr))} className={cn("shrink-0 font-medium hover:underline", tone)}>#{pr.number}</button>
            <span className="truncate font-medium text-foreground">{pr.title}</span>
          </span>
          : <>
            <button type="button" data-testid="pr-open-repo" onClick={() => void openWebLink(`https://github.com/${pr.repo}`)}
              className="min-w-0 truncate font-medium hover:text-foreground hover:underline">{pr.repo}</button>
            <button type="button" data-testid="pr-open-github" title={t("open_github")} aria-label={t("open_number", { number: pr.number })}
              onClick={() => void openWebLink(urlOf(pr))}
              className={cn("inline-flex shrink-0 items-center gap-0.5 font-medium underline-offset-2 hover:underline", tone)}>
              #{pr.number}<ExternalLink aria-hidden className="h-2.5 w-2.5" />
            </button>
          </>}
      </div>
      <div className="mr-4 flex h-11 shrink-0 items-center justify-end gap-1">
        {pr.repository.isPrivate && <span title={t("private")} className="inline-flex h-7 items-center gap-1 rounded-md border border-border px-2 text-xs text-muted-foreground">
          <Lock className="h-3.5 w-3.5" /><span className="hidden [@container_(min-width:34rem)]:inline">{t("private")}</span>
        </span>}
        <ApproveAction pr={pr} drafts={notes.length} pending={pending} run={run}
          emphasized={control !== "merge" && control !== "auto"} onFinishReview={() => setFinishReview((count) => count + 1)} />
        <PrimaryAction pr={pr} control={control} method={method} pending={pending} run={run} />
        <CheckoutMenu pr={pr} />
        <MoreActions pr={pr} control={control} methods={mergeMethods(pr)} method={method} setMethod={setMethod}
          pending={pending} run={run} refresh={refresh} refreshing={refreshing} onAsk={() => setAsking(true)} />
      </div>
      {condensed
        ? <div data-testid="pr-condensed" className="col-span-2 flex min-w-0 items-center gap-2 px-4 pb-2 text-xs text-muted-foreground">
          <span className="flex shrink-0 items-center gap-1.5"><Avatar actor={pr.author} />{ago(pr.updatedAt)}</span>
          <span aria-hidden className="h-3 w-px shrink-0 bg-border" />
          <span className="flex min-w-0 flex-1 items-center gap-1.5 font-mono text-[11px] text-muted-foreground/70">{branches}<code className="truncate">{pr.headRefName}</code></span>
          {size(true)}
        </div>
        : <div className="col-span-2 min-w-0 px-4 pb-4">
          <TitleEditor pr={pr} run={run} pending={pending} />
          <div className="mt-2 flex min-h-5 min-w-0 items-center gap-2 text-xs text-muted-foreground">
            <span className="flex min-w-0 items-center gap-1.5 whitespace-nowrap">
              <Avatar actor={pr.author} />
              <span className="font-medium text-foreground">{pr.author?.login ?? t("ghost")}</span>
              <span aria-hidden>·</span>
              <span className="truncate">{t("updated", { ago: ago(pr.updatedAt) })}</span>
            </span>
            <CopyableCode testId="pr-copy-checkout" value={`gh pr checkout ${pr.number}`} label={t("copy_checkout")} className="ml-auto text-xs" />
          </div>
          <div className="mt-4 flex min-h-5 min-w-0 items-center gap-2 text-xs text-muted-foreground">
            <span data-testid="pr-branches" className="flex min-w-0 flex-1 items-center gap-1.5 font-mono text-xs text-muted-foreground/70">
              {branches}
              <CopyableCode testId="pr-copy-branch" value={pr.headRefName} label={t("copy_branch")} className="text-xs" />
            </span>
            {size(false)}
          </div>
        </div>}
      <nav aria-label={t("sections")} className="col-span-2 flex min-w-0 flex-wrap items-center gap-2 border-t border-border/60 px-4 py-2">
        <Segmented value={view} onChange={select} label={t("sections")} testId="pr-tab"
          options={[{ value: "summary", label: t("tab.summary") }, { value: "timeline", label: t("tab.timeline") },
            { value: "code", label: t("tab.code") }, { value: "artifacts", label: t("tab.artifacts") }]} />
        {view === "summary" && <ChecksStatus checks={checks} />}
        {view === "timeline" && <div className="ml-auto flex shrink-0 items-center gap-2 text-[11px] text-muted-foreground">
          <span className="inline-flex items-center gap-1" aria-label={t("comment_count", { count: commentCount })}><MessageSquare aria-hidden className="h-3 w-3" />{commentCount}</span>
          <span className="inline-flex items-center gap-1" aria-label={t("commit_count", { count: commitCount })}><GitCommitHorizontal aria-hidden className="h-3 w-3" />{commitCount}</span>
          {pr.reviewDecision && <DecisionGlyph decision={pr.reviewDecision} />}
          <button type="button" data-testid="pr-timeline-order" className={GHOST_XS} onClick={() => setOrder(order === "newest" ? "oldest" : "newest")}>
            <ArrowDownUp aria-hidden className="h-3 w-3" />{t(order === "newest" ? "newest_first" : "oldest_first")}
          </button>
        </div>}
      </nav>
    </header>
    {/* The shared review styles indent by `--inner`, which the Code Review page sets for itself. */}
    <div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-16 [--inner:16px]">
      {pr.partial && <p className="px-4 pt-2 text-xs text-muted-foreground">{t("partial")}</p>}
      {view === "summary" && <PullRequestSummary pr={pr} checks={checks} run={run} pending={pending} />}
      {view === "timeline" && <PullRequestTimeline pr={pr} order={order} />}
      {view === "code" && <Suspense fallback={<Loading />}><Changes pr={pr} notes={notes} update={updateNotes} refresh={refresh} wrap /></Suspense>}
      {view === "artifacts" && <PullRequestArtifacts pr={pr} />}
    </div>
    {asking && <div data-testid="pr-ask" className="absolute inset-x-0 bottom-14 z-20 px-2">
      <div className="flex justify-end"><button type="button" aria-label={t("close_ask")} className={ICON_XS} onClick={() => setAsking(false)}><X className="h-3.5 w-3.5" /></button></div>
      <Suspense fallback={<Loading />}><ReviewChat pr={pr} /></Suspense>
    </div>}
    <PullRequestComposer pr={pr} notes={notes} clearNotes={() => updateNotes([])} run={run} pending={pending} openRequest={finishReview} />
  </div>;
}

function Failure({ target, error, retry, onBack }: { target: PullRequestRef; error: unknown; retry: () => void; onBack: () => void }) {
  const t = usePrText();
  const review = useT();
  const key = errorKey(error);
  return <div role="alert" data-testid="pr-error" className="space-y-3 p-4 text-xs">
    <button type="button" onClick={onBack} className={GHOST_XS}><ArrowLeft className="h-3.5 w-3.5" />{t("all")}</button>
    <p className="font-medium">{target.repo} #{target.number}</p>
    <p className="text-muted-foreground">{review("ide_review." + key)}</p>
    <div className="flex flex-wrap gap-2">
      {key === "not_connected" && <button type="button" className="h-7 rounded-md bg-accent px-2.5 font-medium text-accent-foreground"
        onClick={() => useEventStore.getState().setActiveSection("plugins")}>{t("connect")}</button>}
      <button type="button" className="h-7 rounded-md bg-secondary px-2.5 font-medium" onClick={retry}>{t("retry")}</button>
      <button type="button" className="h-7 rounded-md px-2.5 hover:bg-secondary" onClick={() => void openWebLink(urlOf(target))}>{t("open_github")}</button>
    </div>
  </div>;
}

function PullRequestView({ target, onBack }: { target: PullRequestRef; onBack: () => void }) {
  const onScreen = useContext(SidePanelOnScreen);
  const detail = useQuery({
    queryKey: panelKey(target),
    queryFn: () => takePrefetched(target) ?? getDetail(target, true),
    retry: false, staleTime: 10_000, gcTime: KEEP_MS, refetchOnWindowFocus: false,
    refetchInterval: (query) => (onScreen && query.state.data?.state === "OPEN" ? POLL_MS : false),
  });
  const refresh = () => void detail.refetch();
  if (detail.data) return <PullRequestDetail pr={detail.data} refresh={refresh} refreshing={detail.isFetching} onBack={onBack} />;
  if (detail.error) return <Failure target={target} error={detail.error} retry={refresh} onBack={onBack} />;
  return <div role="status" aria-busy="true" className="flex items-center gap-2 px-4 py-3 text-xs text-muted-foreground">
    <LoaderCircle className="h-4 w-4 animate-spin" />{target.repo} #{target.number}
  </div>;
}

/** No pull request chosen yet: paste one, or pick one opened before. */
function PullRequestPicker() {
  const t = usePrText();
  const recent = usePullRequestPanelStore((state) => state.recent);
  const show = usePullRequestPanelStore((state) => state.show);
  const [text, setText] = useState("");
  const [invalid, setInvalid] = useState(false);
  const open = (event: FormEvent) => {
    event.preventDefault();
    const ref = pullRequestOfUrl(text);
    if (ref) show(ref);
    else setInvalid(true);
  };
  return <div data-testid="pr-picker" className="space-y-4 p-4">
    <div className="flex items-center gap-2 text-sm font-medium"><GitPullRequest className="h-4 w-4 text-muted-foreground" />{t("pick_title")}</div>
    <form onSubmit={open} className="space-y-1.5">
      <input aria-label={t("pick_placeholder")} placeholder={t("pick_placeholder")} value={text} data-testid="pr-picker-input"
        onChange={(event) => { setText(event.target.value); setInvalid(false); }}
        className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-xs outline-none focus:border-muted-foreground" />
      {invalid && <p role="alert" className="text-xs text-destructive">{t("pick_invalid")}</p>}
    </form>
    {recent.length > 0 && <div>
      <p className="pb-1 text-[11px] font-medium text-muted-foreground">{t("recent")}</p>
      {recent.map((ref) => <button key={keyOf(ref)} type="button" data-testid="pr-recent" onClick={() => show(ref)}
        className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-xs hover:bg-secondary">
        <GitPullRequest className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="truncate">{ref.repo}</span><span className="text-accent">#{ref.number}</span>
      </button>)}
    </div>}
  </div>;
}

/** The side panel's Pull request tab: one GitHub pull request, from review to merge. */
export function PullRequestTab() {
  const current = usePullRequestPanelStore((state) => state.current);
  const clear = usePullRequestPanelStore((state) => state.clear);
  if (!current) return <PullRequestPicker />;
  return <PullRequestView key={keyOf(current)} target={current} onBack={clear} />;
}
