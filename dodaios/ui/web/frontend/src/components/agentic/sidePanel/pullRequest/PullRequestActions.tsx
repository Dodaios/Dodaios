import { useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight, Bot, Check, ChevronDown, CircleDot, Copy, FolderGit2, GitBranch, GitMerge, GitPullRequest,
  GitPullRequestClosed, GitPullRequestDraft, Link2, MessageCircleQuestion, MessageSquare, MoreHorizontal,
  RefreshCw, RotateCcw, Trash2, TriangleAlert, X,
} from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useEventStore } from "@/store/events";
import { fetchLinkedFolders, fetchRemotes, prepareGit } from "@/lib/gitApi";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { openWebLink, showPullRequest } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { errorKey, submit, urlOf, type Decision, type Detail } from "@/views/codeReview/api";
import {
  canWrite, mergeBlocked, panelKey, settle, shownState, viewerApproved, type MergeMethod, type PrimaryControl, type ShownState,
} from "./pullRequestModel";
import { GitHubIcon, type GitHubIconName } from "@/components/agentic/GitHubIcon";
import { PULL_REQUEST_TONE } from "@/components/agentic/pullRequestTone";
import { refreshPullRequest } from "@/components/agentic/useSessionGitHub";
import { POPUP, usePopover, usePrText } from "./pullRequestParts";
import { useInlineConfirm } from "./useInlineConfirm";

/** Lifecycle decisions that say so in a toast once GitHub took them. */
const ANNOUNCED = new Set(["MERGE", "ENABLE", "DISABLE", "DEQUEUE", "READY", "DRAFT", "CLOSE", "REOPEN",
  "UPDATE_BRANCH", "DELETE_BRANCH", "REVERT", "APPROVE", "REQUEST_CHANGES", "COMMENT"]);

export type RunDecision = (decision: Decision) => Promise<boolean>;

/** Sends one decision about the revision on screen, then reads the pull request again. */
export function useDecision(pr: Detail) {
  const client = useQueryClient();
  const t = usePrText();
  const review = useT();
  const [pending, setPending] = useState<string | null>(null);
  const busy = useRef(false);
  const run: RunDecision = async (decision) => {
    if (busy.current) return false;
    busy.current = true;
    setPending(decision.action);
    const toast = useEventStore.getState().pushToast;
    try {
      const answer = await submit(pr, decision);
      client.setQueryData<Detail>(panelKey(pr), (shown) => (shown ? settle(shown, decision) : shown));
      refreshPullRequest(pr.repo, pr.number);
      if (ANNOUNCED.has(decision.action)) {
        const queued = decision.action === "MERGE" && pr.isMergeQueueEnabled;
        toast("success", t(queued ? "done.ENQUEUE" : `done.${decision.action}`));
      }
      if (answer.opened) showPullRequest({ repo: pr.repo, number: answer.opened });
      return true;
    } catch (error) {
      toast("error", review("ide_review." + errorKey(error)));
      return false;
    } finally {
      busy.current = false;
      setPending(null);
      // Only this pull request is read again; the Code Review page reads its own when it opens.
      void client.invalidateQueries({ queryKey: panelKey(pr) });
    }
  };
  return { pending, run };
}

export const CONTROL =
  "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs font-medium transition-colors " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60";
const BLUE = "bg-accent text-accent-foreground hover:bg-accent/90";
const OUTLINE = "border border-border bg-transparent text-foreground hover:bg-secondary";
/** A button waiting for its second click stands out, so the wait is not missed. */
const ARMED = "ring-2 ring-accent/50 ring-offset-2 ring-offset-background";

function Badge({ tone, icon, children, testId }: { tone: string; icon: ReactNode; children: ReactNode; testId: string }) {
  return <span data-testid={testId} className={cn("inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs font-medium", tone)}>
    {icon}{children}
  </span>;
}

export const MERGE_LABEL: Record<MergeMethod, string> = { MERGE: "merge", SQUASH: "squash", REBASE: "rebase" };

const STATE_ICON: Record<ShownState, GitHubIconName> = {
  open: "git-pull-request", draft: "git-pull-request-draft", queued: "git-merge-queue",
  merged: "git-merge", closed: "git-pull-request-closed",
};

/**
 * GitHub's own symbol for where the pull request stands right now, never for
 * what a button would do: an open pull request keeps the open symbol on Merge.
 */
export function StateIcon({ pr }: { pr: Detail }) {
  const state = shownState(pr);
  return <GitHubIcon name={STATE_ICON[state]} width={14} height={14} data-state={state} data-testid="pr-state-icon" className="shrink-0" />;
}

/** The header's one prominent control, which depends on where the pull request stands. */
export function PrimaryAction({ pr, control, method, pending, run }: {
  pr: Detail; control: PrimaryControl; method: MergeMethod; pending: string | null; run: RunDecision;
}) {
  const t = usePrText();
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number);
  const busy = pending !== null;
  if (control === "merged") {
    return <Badge testId="pr-state-merged" tone={cn("border-border", PULL_REQUEST_TONE.merged)} icon={<StateIcon pr={pr} />}>{t("state.merged")}</Badge>;
  }
  if (control === "closed") {
    return <Badge testId="pr-state-closed" tone={cn("border-border", PULL_REQUEST_TONE.closed)} icon={<StateIcon pr={pr} />}>{t("state.closed")}</Badge>;
  }
  if (control === "queued") {
    const position = pr.mergeQueueEntry?.position;
    return <QuickTooltip side="bottom" content={t("queued_hint")}>
      <Badge testId="pr-state-queued" tone={cn("border-border", PULL_REQUEST_TONE.queued)} icon={<StateIcon pr={pr} />}>
        {position ? t("queued_at", { position }) : t("queued")}
      </Badge>
    </QuickTooltip>;
  }
  if (control === "armed") {
    return <QuickTooltip side="bottom" content={t("armed_hint")}>
      <Badge testId="pr-state-armed" tone={cn("border-border", PULL_REQUEST_TONE.open)} icon={<StateIcon pr={pr} />}>{t("armed")}</Badge>
    </QuickTooltip>;
  }
  if (control === "resolve") {
    const agent = pr.agents?.[0];
    return <QuickTooltip side="bottom" content={t(agent ? "resolve_hint_agent" : "resolve_hint")}>
      <button type="button" data-testid="pr-primary" className={cn(CONTROL, "border border-destructive/50 text-destructive hover:bg-destructive/10")}
        onClick={() => void (agent ? openCodingThread(agent.thread) : openWebLink(urlOf(pr) + "/conflicts"))}>
        <StateIcon pr={pr} />{t("resolve")}
      </button>
    </QuickTooltip>;
  }
  if (control === "ready") {
    return <button type="button" data-testid="pr-primary" disabled={busy} className={cn(CONTROL, BLUE)}
      onClick={() => void run({ action: "READY" })}>
      <StateIcon pr={pr} />{pending === "READY" ? t("working") : t("ready")}
    </button>;
  }
  if (control === "auto") {
    const armed = confirm.isArmed("ENABLE");
    return <QuickTooltip side="bottom" content={armed ? t("confirm_auto") : t("auto_hint")}>
      <button type="button" data-testid="pr-primary" disabled={busy} className={cn(CONTROL, BLUE, armed && ARMED)}
        {...confirm.props("ENABLE", () => void run({ action: "ENABLE", method }))}>
        <StateIcon pr={pr} />
        {pending === "ENABLE" ? t("enabling") : armed ? t("confirm_auto") : t("auto")}
      </button>
    </QuickTooltip>;
  }
  if (control === "merge") {
    const blocked = mergeBlocked(pr);
    const armed = confirm.isArmed("MERGE");
    // With a queue the button still says what it does; where it goes is the tooltip's.
    const label = pr.isMergeQueueEnabled ? t("method.merge") : t(`method.${MERGE_LABEL[method]}`);
    const hint = blocked ? t(`blocked.${blocked}`) : armed ? t("confirm_hint") : pr.isMergeQueueEnabled ? t("merge_queue_hint") : label;
    return <QuickTooltip side="bottom" content={hint}>
      <button type="button" data-testid="pr-primary" disabled={busy} aria-disabled={blocked ? true : undefined}
        className={cn(CONTROL, BLUE, blocked && "cursor-not-allowed opacity-60 hover:bg-accent", armed && ARMED)}
        {...(blocked ? {} : confirm.props("MERGE", () => void run({ action: "MERGE", method })))}>
        <StateIcon pr={pr} />
        {pending === "MERGE" ? t("merging") : armed ? t("confirm_merge") : label}
      </button>
    </QuickTooltip>;
  }
  return null;
}

/** Approve in two clicks; a started line-comment review is finished in the composer instead. */
export function ApproveAction({ pr, drafts, pending, run, emphasized, onFinishReview }: {
  pr: Detail; drafts: number; pending: string | null; run: RunDecision; emphasized: boolean; onFinishReview: () => void;
}) {
  const t = usePrText();
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number);
  if (pr.state !== "OPEN") return null;
  const look = emphasized ? BLUE : OUTLINE;
  if (drafts > 0) {
    return <button type="button" data-testid="pr-finish-review" className={cn(CONTROL, look)} onClick={onFinishReview}>
      <MessageSquare className="h-3.5 w-3.5" />{t("finish_review")}
    </button>;
  }
  if (pr.viewerDidAuthor || pr.isDraft) return null;
  if (viewerApproved(pr)) {
    return <Badge testId="pr-approved" tone="border-border text-foreground" icon={<Check className="h-3.5 w-3.5" />}>{t("you_approved")}</Badge>;
  }
  const armed = confirm.isArmed("APPROVE");
  return <button type="button" data-testid="pr-approve" disabled={pending !== null} className={cn(CONTROL, look)}
    {...confirm.props("APPROVE", () => void run({ action: "APPROVE" }))}>
    <Check className="h-3.5 w-3.5" />{pending === "APPROVE" ? t("approving") : armed ? t("confirm_approve") : t("approve")}
  </button>;
}

function MenuItem({ icon, children, hint, onClick, onBlur, danger, testId, disabled }: {
  icon: ReactNode; children: ReactNode; hint?: string; onClick: () => void; onBlur?: () => void; danger?: boolean; testId: string; disabled?: boolean;
}) {
  return <button type="button" role="menuitem" data-testid={testId} disabled={disabled} onClick={onClick} onBlur={onBlur}
    className={cn("flex w-full gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none disabled:opacity-40",
      hint ? "items-start" : "items-center", danger ? "text-destructive" : "text-foreground")}>
    <span className={cn("flex h-3.5 w-3.5 shrink-0 items-center justify-center text-muted-foreground [&>svg]:h-3.5 [&>svg]:w-3.5", hint && "mt-0.5")}>{icon}</span>
    <span className="flex min-w-0 flex-1 flex-col">
      <span className="truncate">{children}</span>
      {hint && <span className="text-[11px] text-muted-foreground">{hint}</span>}
    </span>
  </button>;
}

const Separator = () => <div role="separator" className="my-1 h-px bg-border" />;

async function copy(text: string, done: string, failed: string) {
  const toast = useEventStore.getState().pushToast;
  try {
    await navigator.clipboard.writeText(text);
    toast("success", done);
  } catch (error) {
    console.warn("Clipboard unavailable", error);
    toast("error", failed);
  }
}

/**
 * Check the pull request's branch out in the connected folder of its
 * repository: in a worktree of its own, or in place of the current branch.
 * A pull request from a fork is read, never run, so it is not offered.
 */
export function CheckoutMenu({ pr }: { pr: Detail }) {
  const t = usePrText();
  const client = useQueryClient();
  const { open, setOpen, box } = usePopover();
  const [busy, setBusy] = useState(false);
  const fork = !!pr.headRepository && pr.headRepository.nameWithOwner.toLowerCase() !== pr.repo.toLowerCase();
  if (pr.state !== "OPEN" || fork || !pr.headRef) return null;
  const checkout = async (worktree: boolean) => {
    setOpen(false);
    setBusy(true);
    const toast = useEventStore.getState().pushToast;
    try {
      // Which folder holds the repository costs a git call per project: asked on use, not on every open.
      const folders = await client.fetchQuery({ queryKey: ["git", "linked-folders"], queryFn: ({ signal }) => fetchLinkedFolders(signal), staleTime: 300_000 });
      const folder = folders?.[pr.repo.toLowerCase()];
      if (!folder) {
        toast("info", t("checkout_no_folder", { repo: pr.repo }));
        return;
      }
      await fetchRemotes(folder);
      const done = await prepareGit(folder, worktree
        ? { mode: "new_worktree", branch: pr.headRefName, base: `origin/${pr.headRefName}` }
        : { mode: "switch_branch", branch: pr.headRefName, base: "" });
      toast("success", done.message || t("checked_out", { branch: done.branch }));
    } catch (error) {
      toast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-checkout" disabled={busy} aria-haspopup="menu" aria-expanded={open}
      aria-label={t("checkout")} title={t("checkout_hint")} onClick={() => setOpen(!open)} className={cn(CONTROL, OUTLINE)}>
      <GitBranch className="h-3.5 w-3.5" /><span className="hidden [@container_(min-width:34rem)]:inline">{busy ? t("checking_out") : t("checkout")}</span>
      <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
    </button>
    {open && <div role="menu" className={cn(POPUP, "absolute right-0 top-full mt-1 w-64")}>
      <MenuItem testId="pr-checkout-worktree" icon={<GitBranch />} hint={t("checkout_worktree_hint")} onClick={() => void checkout(true)}>{t("checkout_worktree")}</MenuItem>
      <MenuItem testId="pr-checkout-here" icon={<FolderGit2 />} hint={t("checkout_here_hint")} onClick={() => void checkout(false)}>{t("checkout_here")}</MenuItem>
    </div>}
  </div>;
}

/** Everything else a pull request can do, behind "…". */
export function MoreActions({ pr, control, methods, method, setMethod, pending, run, refresh, refreshing, onAsk }: {
  pr: Detail; control: PrimaryControl; methods: MergeMethod[]; method: MergeMethod; setMethod: (method: MergeMethod) => void;
  pending: string | null; run: RunDecision; refresh: () => void; refreshing: boolean; onAsk: () => void;
}) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number + ":menu");
  const busy = pending !== null;
  const isOpen = pr.state === "OPEN";
  const writer = canWrite(pr);
  const sameRepo = !pr.headRepository || pr.headRepository.nameWithOwner.toLowerCase() === pr.repo.toLowerCase();
  const act = (decision: Decision) => { setOpen(false); void run(decision); };
  const ask = (action: string, label: string, confirmLabel: string, decision: Decision, icon: ReactNode, danger = false) => {
    const armed = confirm.isArmed(action);
    return <MenuItem testId={`pr-menu-${action.toLowerCase()}`} icon={armed ? <Check /> : icon} danger={danger} disabled={busy}
      {...confirm.props(action, () => act(decision))}>{armed ? confirmLabel : label}</MenuItem>;
  };
  const lifecycle = isOpen && (pr.viewerCanUpdate || writer);
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-more" aria-label={t("more")} title={t("more")} aria-haspopup="menu" aria-expanded={open}
      onClick={() => setOpen(!open)}
      className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {refreshing ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <MoreHorizontal className="h-4 w-4" />}
    </button>
    {open && <div role="menu" aria-label={t("more")} data-testid="pr-menu"
      className={cn(POPUP, "absolute right-0 top-full mt-1 max-h-[70vh] w-60 overflow-y-auto")}>
      {pr.agents?.map((agent) => <MenuItem key={agent.thread} testId="pr-menu-thread" icon={<Bot />}
        onClick={() => { setOpen(false); openCodingThread(agent.thread); }}>{t("open_thread", { thread: agent.title || agent.name })}</MenuItem>)}
      <MenuItem testId="pr-menu-refresh" icon={<RefreshCw className={cn(refreshing && "animate-spin")} />} onClick={() => { refresh(); setOpen(false); }}>{t("refresh")}</MenuItem>
      <MenuItem testId="pr-menu-ask" icon={<MessageCircleQuestion />} hint={t("ask_hint")} onClick={() => { setOpen(false); onAsk(); }}>{t("ask")}</MenuItem>
      {lifecycle && <>
        <Separator />
        {pr.viewerCanUpdate && (pr.isDraft
          ? <MenuItem testId="pr-menu-ready" icon={<GitPullRequest />} disabled={busy} onClick={() => act({ action: "READY" })}>{t("ready")}</MenuItem>
          : <MenuItem testId="pr-menu-draft" icon={<GitPullRequestDraft />} disabled={busy} onClick={() => act({ action: "DRAFT" })}>{t("to_draft")}</MenuItem>)}
        {control === "auto" && writer && ask("MERGE", t("merge_now"), t("confirm_merge"), { action: "MERGE", method }, <GitMerge />)}
        {control === "queued" && writer
          ? <MenuItem testId="pr-menu-dequeue" icon={<X />} disabled={busy} onClick={() => act({ action: "DEQUEUE" })}>{t("dequeue")}</MenuItem>
          : pr.autoMergeRequest && pr.viewerCanDisableAutoMerge
            ? <MenuItem testId="pr-menu-disable" icon={<X />} disabled={busy} onClick={() => act({ action: "DISABLE" })}>{t("disable_auto")}</MenuItem>
            : !pr.isDraft && control !== "auto" && pr.viewerCanEnableAutoMerge
              && ask("ENABLE", t("enable_auto"), t("confirm_auto"), { action: "ENABLE", method }, <GitMerge />)}
        {writer && !pr.isMergeQueueEnabled && methods.length > 1 && <>
          <Separator />
          <div role="group" aria-label={t("merge_method")}>
            {methods.map((option) => <button key={option} type="button" role="menuitemradio" aria-checked={option === method}
              data-testid={`pr-method-${option.toLowerCase()}`} onClick={() => { setMethod(option); setOpen(false); }}
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground hover:bg-secondary">
              <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center text-accent">{option === method && <CircleDot className="h-3.5 w-3.5" />}</span>
              {t(`method.${MERGE_LABEL[option]}`)}
            </button>)}
          </div>
        </>}
      </>}
      <Separator />
      <MenuItem testId="pr-menu-github" icon={<ArrowUpRight />} onClick={() => { setOpen(false); void openWebLink(urlOf(pr)); }}>{t("open_github")}</MenuItem>
      <MenuItem testId="pr-menu-copy-link" icon={<Link2 />} onClick={() => { setOpen(false); void copy(urlOf(pr), t("copied"), t("copy_failed")); }}>{t("copy_link")}</MenuItem>
      <MenuItem testId="pr-menu-copy-number" icon={<Copy />} onClick={() => { setOpen(false); void copy(`#${pr.number}`, t("copied"), t("copy_failed")); }}>{t("copy_number")}</MenuItem>
      {(pr.viewerCanUpdate && pr.state !== "MERGED") || (pr.state === "MERGED" && writer) || (pr.state !== "OPEN" && writer && sameRepo && pr.headRef) ? <Separator /> : null}
      {pr.viewerCanUpdate && isOpen && ask("CLOSE", t("close"), t("confirm_close"), { action: "CLOSE" }, <GitPullRequestClosed />, true)}
      {pr.viewerCanUpdate && pr.state === "CLOSED"
        && <MenuItem testId="pr-menu-reopen" icon={<GitPullRequest />} disabled={busy} onClick={() => act({ action: "REOPEN" })}>{t("reopen")}</MenuItem>}
      {pr.state === "MERGED" && writer && ask("REVERT", t("revert"), t("confirm_revert"), { action: "REVERT" }, <RotateCcw />)}
      {pr.state !== "OPEN" && writer && sameRepo && pr.headRef
        && ask("DELETE_BRANCH", t("delete_branch", { branch: pr.headRefName }), t("confirm_delete_branch"), { action: "DELETE_BRANCH" }, <Trash2 />, true)}
    </div>}
  </div>;
}

/** The base branch, with a warning that offers to update the pull request when it has fallen behind. */
export function BaseBranch({ pr, run, pending }: { pr: Detail; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const behind = pr.state === "OPEN" && pr.mergeStateStatus === "BEHIND";
  if (!behind) return <span className="shrink-0">{pr.baseRefName}</span>;
  const update = (method: "MERGE" | "REBASE") => { setOpen(false); void run({ action: "UPDATE_BRANCH", method }); };
  return <span ref={box} className="relative inline-flex shrink-0 items-center gap-1">
    {pr.baseRefName}
    <button type="button" data-testid="pr-behind" disabled={pending !== null} aria-label={t("behind", { base: pr.baseRefName })}
      title={t("behind", { base: pr.baseRefName })} onClick={() => setOpen(!open)}
      className="inline-flex items-center rounded text-warning hover:bg-secondary">
      {pending === "UPDATE_BRANCH" ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <TriangleAlert className="h-3.5 w-3.5" />}
    </button>
    {open && <span role="menu" className={cn(POPUP, "absolute left-0 top-full mt-1 w-56 font-sans")}>
      <MenuItem testId="pr-update-merge" icon={<GitMerge />} onClick={() => update("MERGE")}>{t("update_merge")}</MenuItem>
      <MenuItem testId="pr-update-rebase" icon={<GitBranch />} onClick={() => update("REBASE")}>{t("update_rebase")}</MenuItem>
    </span>}
  </span>;
}
