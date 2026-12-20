import { useContext, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowUpRight, Copy, GitPullRequest, LoaderCircle, Pencil, TriangleAlert } from "lucide-react";
import { cn } from "@/lib/utils";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useEventStore } from "@/store/events";
import { pullRequestOfUrl, usePullRequestPanelStore, type PullRequestRef } from "@/store/idePullRequest";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { GitHubIcon, type GitHubIconName } from "@/components/agentic/GitHubIcon";
import { PULL_REQUEST_TONE } from "@/components/agentic/pullRequestTone";
import { useT } from "@/i18n";
import { Changes } from "@/views/codeReview/Changes";
import { DecisionDialog } from "@/views/codeReview/DecisionDialog";
import { ReviewChat } from "@/views/codeReview/ReviewChat";
import { errorKey, getDetail, keyOf, urlOf, type Detail, type LineNote } from "@/views/codeReview/api";
import "@/views/codeReview/review.css";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import {
  checkoutCommand, checksOf, checksState, checksSummary, mergeMethods, pickMergeMethod, primaryControl, type MergeMethod,
} from "./pullRequestModel";
import { ApproveAction, MoreActions, PrimaryAction, useDecision, usePrText } from "./PullRequestActions";
import { CheckIcon, PullRequestSummary, useAgo } from "./PullRequestSummary";
import { PullRequestTimeline } from "./PullRequestTimeline";

/** How often an open pull request is read again while the tab is on screen. */
export const POLL_MS = 30_000;
const METHOD_KEY = "dodaios.agenticIde.pullRequest.mergeMethod.";

type View = "summary" | "timeline" | "code" | "ask";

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

function stateIcon(pr: Detail): { icon: GitHubIconName; tone: string; label: string } {
  if (pr.state === "MERGED") return { icon: "git-merge", tone: PULL_REQUEST_TONE.merged, label: "state.merged" };
  if (pr.state === "CLOSED") return { icon: "git-pull-request-closed", tone: PULL_REQUEST_TONE.closed, label: "state.closed" };
  if (pr.isInMergeQueue || pr.mergeQueueEntry) return { icon: "git-merge-queue", tone: PULL_REQUEST_TONE.queued, label: "queued" };
  if (pr.isDraft) return { icon: "git-pull-request-draft", tone: PULL_REQUEST_TONE.draft, label: "state.draft" };
  return { icon: "git-pull-request", tone: PULL_REQUEST_TONE.open, label: "state.open" };
}

/** Line comments started on the Code tab, kept per revision until they are sent. */
const drafts = new Map<string, LineNote[]>();

function PullRequestDetail({ pr, refresh, refreshing }: { pr: Detail; refresh: () => void; refreshing: boolean }) {
  const t = usePrText();
  const ago = useAgo();
  const [view, setView] = useState<View>("summary");
  const [dialog, setDialog] = useState<{ action: string; label: string } | null>(null);
  const draftKey = [pr.login, keyOf(pr), pr.baseRefOid, pr.headRefOid].join(":");
  const [notes, setNotes] = useState<LineNote[]>(() => drafts.get(draftKey) ?? []);
  const updateNotes = (next: LineNote[]) => {
    setNotes(next);
    if (next.length) drafts.set(draftKey, next);
    else drafts.delete(draftKey);
  };
  const checks = checksOf(pr);
  const control = primaryControl(pr, checksState(checks));
  const [method, setMethod] = useMergeMethod(pr);
  const { pending, run } = useDecision(pr);
  const summary = checksSummary(checks);
  const summaryStatus = checksState(checks) === "failing" ? "failure" : checksState(checks) === "pending" ? "pending" : "success";
  const look = stateIcon(pr);
  const behind = pr.state === "OPEN" && pr.mergeStateStatus === "BEHIND";
  const copyCheckout = async () => {
    try {
      await navigator.clipboard.writeText(checkoutCommand(pr));
      useEventStore.getState().pushToast("success", t("copied"));
    } catch (error) {
      console.warn("Clipboard unavailable", error);
      useEventStore.getState().pushToast("error", t("copy_failed"));
    }
  };
  const tabs: { id: View; label: string; count?: number }[] = [
    { id: "summary", label: t("tab.summary") },
    { id: "timeline", label: t("tab.timeline") },
    { id: "code", label: t("tab.code"), count: pr.changedFiles },
    { id: "ask", label: t("tab.ask") },
  ];
  return <div data-testid="pr-detail" className="flex h-full min-h-0 flex-col text-foreground">
    <header className="shrink-0 space-y-1.5 border-b border-border/60 px-4 pb-0 pt-3">
      {/* Narrow, the actions wrap under the repository instead of squeezing it. */}
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
        <div className="flex min-w-[9rem] flex-1 items-center gap-2">
          <QuickTooltip side="bottom" content={t(look.label)} className="inline-flex shrink-0">
            <GitHubIcon name={look.icon} width={15} height={15} className={look.tone} />
          </QuickTooltip>
          <button type="button" data-testid="pr-open-github" onClick={() => void openWebLink(urlOf(pr))}
            className="flex min-w-0 items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground">
            <span className="truncate">{pr.repo}</span><span className="shrink-0 text-accent">#{pr.number}</span>
            <ArrowUpRight className="h-3 w-3 shrink-0" />
          </button>
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          <ApproveAction pr={pr} drafts={notes.length} pending={pending} run={run}
            onFinishReview={() => setDialog({ action: "COMMENT", label: "" })} />
          <PrimaryAction pr={pr} control={control} method={method} pending={pending} run={run} />
          <MoreActions pr={pr} control={control} methods={mergeMethods(pr)} method={method} setMethod={setMethod}
            pending={pending} run={run} refresh={refresh} refreshing={refreshing}
            onReview={() => setDialog({ action: "COMMENT", label: "" })} />
        </div>
      </div>
      <div className="flex min-w-0 items-start gap-1">
        <h2 data-testid="pr-title" className="min-w-0 flex-1 text-[15px] font-semibold leading-snug [overflow-wrap:anywhere]">{pr.title}</h2>
        {pr.viewerCanUpdate && pr.state === "OPEN" && <button type="button" aria-label={t("edit_title")} data-testid="pr-edit-title"
          onClick={() => setDialog({ action: "TITLE", label: "" })}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground">
          <Pencil className="h-3.5 w-3.5" />
        </button>}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-muted-foreground">
        <span className="min-w-0 truncate"><strong className="font-medium text-foreground">{pr.author?.login ?? t("ghost")}</strong> · {t("updated", { ago: ago(pr.updatedAt) })}</span>
        <QuickTooltip side="bottom" content={t("copy_checkout")} className="ml-auto inline-flex min-w-0">
          <button type="button" data-testid="pr-copy-checkout" onClick={() => void copyCheckout()}
            className="flex min-w-0 items-center gap-1 rounded px-1 font-mono text-[11px] hover:bg-secondary hover:text-foreground">
            <span className="truncate">gh pr checkout {pr.number}</span><Copy className="h-3 w-3 shrink-0" />
          </button>
        </QuickTooltip>
      </div>
      <div className="flex min-w-0 items-center gap-2 text-[12px] text-muted-foreground">
        <span data-testid="pr-branches" className="flex min-w-0 items-center gap-1 font-mono text-[11.5px]">
          <span className="shrink-0 text-foreground">{pr.baseRefName}</span>
          {behind && <QuickTooltip side="bottom" content={t("behind", { base: pr.baseRefName })} className="inline-flex shrink-0">
            <TriangleAlert data-testid="pr-behind" className="h-3.5 w-3.5 text-warning" aria-label={t("behind", { base: pr.baseRefName })} />
          </QuickTooltip>}
          <span aria-hidden>←</span>
          <span className="truncate">{pr.headRefName}</span>
        </span>
        <button type="button" onClick={() => setView("code")} data-testid="pr-size"
          className="ml-auto flex shrink-0 items-center gap-1.5 rounded px-1 tabular-nums hover:bg-secondary hover:text-foreground">
          <span>{t("files", { count: pr.changedFiles })}</span>
          <span className="text-[#1a7f37] dark:text-[#3fb950]">+{pr.additions}</span>
          <span className="text-[#cf222e] dark:text-[#f85149]">−{pr.deletions}</span>
        </button>
      </div>
      <div className="flex min-w-0 items-center gap-1 pt-1">
        <div role="tablist" aria-label={t("sections")} className="flex shrink-0 items-center gap-0.5">
          {tabs.map((tab) => <button key={tab.id} type="button" role="tab" aria-selected={view === tab.id} data-testid={`pr-tab-${tab.id}`}
            onClick={() => setView(tab.id)}
            className={cn("relative h-8 shrink-0 rounded-t-md px-2.5 text-[12.5px] font-medium transition-colors",
              view === tab.id ? "text-foreground after:absolute after:inset-x-1.5 after:-bottom-px after:h-0.5 after:rounded-full after:bg-foreground"
                : "text-muted-foreground hover:text-foreground")}>
            {tab.label}{tab.count !== undefined && <span className="ml-1 text-muted-foreground">{tab.count}</span>}
          </button>)}
        </div>
        <button type="button" data-testid="pr-checks-summary" onClick={() => setView("summary")}
          className="ml-auto flex min-w-0 items-center gap-1 rounded px-1 text-[11.5px] text-muted-foreground hover:text-foreground">
          <CheckIcon status={checks.length ? summaryStatus : "skipped"} />
          <span className="truncate">{t(summary.key, summary.vars)}</span>
        </button>
      </div>
    </header>
    {/* The shared review styles indent by `--inner`, which the Code Review page sets for itself. */}
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [--inner:16px]" key={view}>
      {pr.partial && <p className="px-4 pt-2 text-[12px] text-muted-foreground">{t("partial")}</p>}
      {view === "summary" && <PullRequestSummary pr={pr} checks={checks} run={run} pending={pending}
        onEdit={(action, label) => setDialog({ action, label: label ?? "" })} />}
      {view === "timeline" && <PullRequestTimeline pr={pr} />}
      {view === "code" && <Changes pr={pr} notes={notes} update={updateNotes} refresh={refresh} />}
      {view === "ask" && <div className="flex h-full flex-col justify-end py-2"><ReviewChat pr={pr} /></div>}
    </div>
    {dialog && <DecisionDialog pr={pr} initial={dialog.action} label={dialog.label} notes={notes} close={() => setDialog(null)}
      completed={(review) => { if (review) updateNotes([]); setDialog(null); refresh(); }} />}
  </div>;
}

function Failure({ target, error, retry }: { target: PullRequestRef; error: unknown; retry: () => void }) {
  const t = usePrText();
  const review = useT();
  const key = errorKey(error);
  return <div role="alert" data-testid="pr-error" className="space-y-3 p-4 text-[13px]">
    <p className="font-medium">{target.repo} #{target.number}</p>
    <p className="text-muted-foreground">{review("ide_review." + key)}</p>
    <div className="flex flex-wrap gap-2">
      {key === "not_connected" && <button type="button" className="h-7 rounded-md bg-accent px-2.5 text-[12px] font-medium text-accent-foreground"
        onClick={() => useEventStore.getState().setActiveSection("plugins")}>{t("connect")}</button>}
      <button type="button" className="h-7 rounded-md bg-secondary px-2.5 text-[12px] font-medium" onClick={retry}>{t("retry")}</button>
      <button type="button" className="h-7 rounded-md px-2.5 text-[12px] hover:bg-secondary" onClick={() => void openWebLink(urlOf(target))}>{t("open_github")}</button>
    </div>
  </div>;
}

function PullRequestView({ target }: { target: PullRequestRef }) {
  const onScreen = useContext(SidePanelOnScreen);
  const detail = useQuery({
    queryKey: ["code-review", "panel", keyOf(target)],
    queryFn: () => getDetail(target),
    retry: false, staleTime: 10_000, refetchOnWindowFocus: false,
    refetchInterval: (query) => (onScreen && query.state.data?.state === "OPEN" ? POLL_MS : false),
  });
  const refresh = () => void detail.refetch();
  if (detail.data) return <PullRequestDetail pr={detail.data} refresh={refresh} refreshing={detail.isFetching} />;
  if (detail.error) return <Failure target={target} error={detail.error} retry={refresh} />;
  return <div role="status" aria-busy="true" className="flex items-center gap-2 px-4 py-3 text-[13px] text-muted-foreground">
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
    <div className="flex items-center gap-2 text-[13px] font-medium"><GitPullRequest className="h-4 w-4 text-muted-foreground" />{t("pick_title")}</div>
    <form onSubmit={open} className="space-y-1.5">
      <input aria-label={t("pick_placeholder")} placeholder={t("pick_placeholder")} value={text} data-testid="pr-picker-input"
        onChange={(event) => { setText(event.target.value); setInvalid(false); }}
        className="h-8 w-full rounded-md border border-border bg-background px-2.5 text-[12.5px] outline-none focus:border-muted-foreground" />
      {invalid && <p role="alert" className="text-[12px] text-destructive">{t("pick_invalid")}</p>}
    </form>
    {recent.length > 0 && <div>
      <p className="pb-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{t("recent")}</p>
      {recent.map((ref) => <button key={keyOf(ref)} type="button" data-testid="pr-recent" onClick={() => show(ref)}
        className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-[12.5px] hover:bg-secondary">
        <GitPullRequest className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="truncate">{ref.repo}</span><span className="text-accent">#{ref.number}</span>
      </button>)}
    </div>}
  </div>;
}

/** The side panel's Pull request tab: one GitHub pull request, from review to merge. */
export function PullRequestTab() {
  const t = usePrText();
  const current = usePullRequestPanelStore((state) => state.current);
  const clear = usePullRequestPanelStore((state) => state.clear);
  if (!current) return <PullRequestPicker />;
  return <div className="flex h-full min-h-0 flex-col">
    <button type="button" data-testid="pr-back" onClick={clear}
      className="flex h-7 shrink-0 items-center gap-1 px-3 text-[11.5px] text-muted-foreground hover:text-foreground">
      <ArrowLeft className="h-3 w-3" />{t("all")}
    </button>
    <div className="min-h-0 flex-1"><PullRequestView key={keyOf(current)} target={current} /></div>
  </div>;
}
