import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight, Bot, Check, CircleDot, Copy, GitBranch, GitMerge, GitPullRequest, GitPullRequestClosed,
  GitPullRequestDraft, ListOrdered, MessageSquare, MoreHorizontal, RefreshCw, RotateCcw, Trash2, TriangleAlert, X,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useEventStore } from "@/store/events";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { openWebLink, showPullRequest } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { errorKey, submit, urlOf, type Decision, type Detail } from "@/views/codeReview/api";
import {
  canWrite, checkoutCommand, mergeBlocked, viewerApproved,
  type MergeMethod, type PrimaryControl,
} from "./pullRequestModel";
import { useInlineConfirm } from "./useInlineConfirm";

export function usePrText() {
  const t = useT();
  return (key: string, vars?: Record<string, string | number>) => {
    const text = t("ide_pr." + key);
    return vars ? fill(text, vars) : text;
  };
}

/** Lifecycle decisions that say so in a toast once GitHub took them. */
const ANNOUNCED = new Set(["MERGE", "ENABLE", "DISABLE", "DEQUEUE", "READY", "DRAFT", "CLOSE", "REOPEN",
  "UPDATE_BRANCH", "DELETE_BRANCH", "REVERT", "APPROVE"]);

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
      void client.invalidateQueries({ queryKey: ["code-review"] });
    }
  };
  return { pending, run };
}

const PRIMARY_BUTTON =
  "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-[12.5px] font-medium transition-colors " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60";
const BLUE = "bg-accent text-accent-foreground hover:bg-accent/90";
const OUTLINE = "border border-border bg-transparent text-foreground hover:bg-secondary";

function Badge({ tone, icon, children, testId }: { tone: string; icon: ReactNode; children: ReactNode; testId: string }) {
  return <span data-testid={testId} className={cn("inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border px-2.5 text-[12.5px] font-medium", tone)}>
    {icon}{children}
  </span>;
}

export const MERGE_LABEL: Record<MergeMethod, string> = { MERGE: "merge", SQUASH: "squash", REBASE: "rebase" };

/** The header's one prominent control, which depends on where the pull request stands. */
export function PrimaryAction({ pr, control, method, pending, run }: {
  pr: Detail; control: PrimaryControl; method: MergeMethod; pending: string | null; run: RunDecision;
}) {
  const t = usePrText();
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number);
  const busy = pending !== null;
  if (control === "merged") {
    return <Badge testId="pr-state-merged" tone="border-[#8250df]/40 text-[#8250df] dark:text-[#a371f7]" icon={<GitMerge className="h-3.5 w-3.5" />}>{t("state.merged")}</Badge>;
  }
  if (control === "closed") {
    return <Badge testId="pr-state-closed" tone="border-destructive/40 text-destructive" icon={<GitPullRequestClosed className="h-3.5 w-3.5" />}>{t("state.closed")}</Badge>;
  }
  if (control === "queued") {
    const position = pr.mergeQueueEntry?.position;
    return <QuickTooltip side="bottom" content={t("queued_hint")}>
      <Badge testId="pr-state-queued" tone="border-accent/40 text-accent" icon={<ListOrdered className="h-3.5 w-3.5" />}>
        {position ? t("queued_at", { position }) : t("queued")}
      </Badge>
    </QuickTooltip>;
  }
  if (control === "armed") {
    return <QuickTooltip side="bottom" content={t("armed_hint")}>
      <Badge testId="pr-state-armed" tone="border-accent/40 text-accent" icon={<GitMerge className="h-3.5 w-3.5" />}>{t("armed")}</Badge>
    </QuickTooltip>;
  }
  if (control === "resolve") {
    const agent = pr.agents?.[0];
    return <QuickTooltip side="bottom" content={t(agent ? "resolve_hint_agent" : "resolve_hint")}>
      <button type="button" data-testid="pr-primary" className={cn(PRIMARY_BUTTON, "border border-destructive/50 text-destructive hover:bg-destructive/10")}
        onClick={() => void (agent ? openCodingThread(agent.thread) : openWebLink(urlOf(pr) + "/conflicts"))}>
        <TriangleAlert className="h-3.5 w-3.5" />{t("resolve")}
      </button>
    </QuickTooltip>;
  }
  if (control === "ready") {
    return <button type="button" data-testid="pr-primary" disabled={busy} className={cn(PRIMARY_BUTTON, BLUE)}
      onClick={() => void run({ action: "READY" })}>
      <GitPullRequest className="h-3.5 w-3.5" />{pending === "READY" ? t("working") : t("ready")}
    </button>;
  }
  if (control === "auto") {
    const armed = confirm.isArmed("ENABLE");
    return <QuickTooltip side="bottom" content={t("auto_hint")}>
      <button type="button" data-testid="pr-primary" disabled={busy} className={cn(PRIMARY_BUTTON, BLUE)}
        {...confirm.props("ENABLE", () => void run({ action: "ENABLE", method }))}>
        {armed ? <Check className="h-3.5 w-3.5" /> : <GitMerge className="h-3.5 w-3.5" />}
        {pending === "ENABLE" ? t("enabling") : armed ? t("confirm_auto") : t("auto")}
      </button>
    </QuickTooltip>;
  }
  if (control === "merge") {
    const blocked = mergeBlocked(pr);
    const armed = confirm.isArmed("MERGE");
    const label = pr.isMergeQueueEnabled ? t("merge_when_ready") : t(`method.${MERGE_LABEL[method]}`);
    return <QuickTooltip side="bottom" content={blocked ? t(`blocked.${blocked}`) : armed ? t("confirm_hint") : label}>
      <button type="button" data-testid="pr-primary" disabled={busy} aria-disabled={blocked ? true : undefined}
        className={cn(PRIMARY_BUTTON, BLUE, blocked && "cursor-not-allowed opacity-60 hover:bg-accent")}
        {...(blocked ? {} : confirm.props("MERGE", () => void run({ action: "MERGE", method })))}>
        {armed ? <Check className="h-3.5 w-3.5" /> : <GitMerge className="h-3.5 w-3.5" />}
        {pending === "MERGE" ? t("merging") : armed ? t("confirm_merge") : label}
      </button>
    </QuickTooltip>;
  }
  return null;
}

/** Approve in two clicks; a started line-comment review is finished in the dialog instead. */
export function ApproveAction({ pr, drafts, pending, run, onFinishReview }: {
  pr: Detail; drafts: number; pending: string | null; run: RunDecision; onFinishReview: () => void;
}) {
  const t = usePrText();
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number);
  if (pr.state !== "OPEN") return null;
  if (drafts > 0) {
    return <button type="button" data-testid="pr-finish-review" className={cn(PRIMARY_BUTTON, OUTLINE)} onClick={onFinishReview}>
      <MessageSquare className="h-3.5 w-3.5" />{t("finish_review", { count: drafts })}
    </button>;
  }
  if (pr.viewerDidAuthor || pr.isDraft) return null;
  if (viewerApproved(pr)) {
    return <Badge testId="pr-approved" tone="border-success/40 text-success" icon={<Check className="h-3.5 w-3.5" />}>{t("you_approved")}</Badge>;
  }
  const armed = confirm.isArmed("APPROVE");
  return <button type="button" data-testid="pr-approve" disabled={pending !== null} className={cn(PRIMARY_BUTTON, OUTLINE)}
    {...confirm.props("APPROVE", () => void run({ action: "APPROVE" }))}>
    <Check className="h-3.5 w-3.5" />{pending === "APPROVE" ? t("approving") : armed ? t("confirm_approve") : t("approve")}
  </button>;
}

function MenuItem({ icon, children, onClick, onBlur, danger, testId, disabled }: {
  icon: ReactNode; children: ReactNode; onClick: () => void; onBlur?: () => void; danger?: boolean; testId: string; disabled?: boolean;
}) {
  return <button type="button" role="menuitem" data-testid={testId} disabled={disabled}
    onClick={onClick} onBlur={onBlur}
    className={cn("flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none disabled:opacity-40",
      danger ? "text-destructive" : "text-foreground")}>
    <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center text-muted-foreground [&>svg]:h-3.5 [&>svg]:w-3.5">{icon}</span>
    <span className="min-w-0 flex-1 truncate">{children}</span>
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

/** Everything else a pull request can do, behind "…". */
export function MoreActions({ pr, control, methods, method, setMethod, pending, run, refresh, refreshing, onReview }: {
  pr: Detail; control: PrimaryControl; methods: MergeMethod[]; method: MergeMethod; setMethod: (method: MergeMethod) => void;
  pending: string | null; run: RunDecision; refresh: () => void; refreshing: boolean; onReview: () => void;
}) {
  const t = usePrText();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const confirm = useInlineConfirm(pr.repo + "#" + pr.number + ":menu");
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away, true);
    window.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      window.removeEventListener("keydown", key);
    };
  }, [open]);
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
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-more" aria-label={t("more")} aria-haspopup="menu" aria-expanded={open}
      onClick={() => setOpen((value) => !value)}
      className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <MoreHorizontal className="h-4 w-4" />
    </button>
    {open && <div role="menu" aria-label={t("more")} data-testid="pr-menu"
      className="absolute right-0 top-full z-30 mt-1 max-h-[70vh] w-64 overflow-y-auto rounded-lg border border-border bg-popover p-1 shadow-float">
      <MenuItem testId="pr-menu-refresh" icon={<RefreshCw className={cn(refreshing && "animate-spin")} />} onClick={() => { refresh(); setOpen(false); }}>{t("refresh")}</MenuItem>
      {pr.agents?.map((agent) => <MenuItem key={agent.thread} testId="pr-menu-thread" icon={<Bot />}
        onClick={() => { setOpen(false); openCodingThread(agent.thread); }}>{t("open_thread", { thread: agent.title || agent.name })}</MenuItem>)}
      {isOpen && <MenuItem testId="pr-menu-review" icon={<MessageSquare />} onClick={() => { setOpen(false); onReview(); }}>{t("write_review")}</MenuItem>}
      {isOpen && pr.viewerCanUpdate && <>
        <Separator />
        {pr.isDraft
          ? <MenuItem testId="pr-menu-ready" icon={<GitPullRequest />} disabled={busy} onClick={() => act({ action: "READY" })}>{t("ready")}</MenuItem>
          : <MenuItem testId="pr-menu-draft" icon={<GitPullRequestDraft />} disabled={busy} onClick={() => act({ action: "DRAFT" })}>{t("to_draft")}</MenuItem>}
      </>}
      {isOpen && control === "auto" && writer && ask("MERGE", t("merge_now"), t("confirm_merge"), { action: "MERGE", method }, <GitMerge />)}
      {isOpen && !pr.isDraft && !pr.autoMergeRequest && control !== "auto" && control !== "queued" && pr.viewerCanEnableAutoMerge
        && ask("ENABLE", t("enable_auto"), t("confirm_auto"), { action: "ENABLE", method }, <GitMerge />)}
      {isOpen && pr.autoMergeRequest && pr.viewerCanDisableAutoMerge && !pr.isInMergeQueue
        && <MenuItem testId="pr-menu-disable" icon={<X />} disabled={busy} onClick={() => act({ action: "DISABLE" })}>{t("disable_auto")}</MenuItem>}
      {isOpen && control === "queued" && writer
        && <MenuItem testId="pr-menu-dequeue" icon={<X />} disabled={busy} onClick={() => act({ action: "DEQUEUE" })}>{t("dequeue")}</MenuItem>}
      {isOpen && pr.mergeStateStatus === "BEHIND" && <>
        <MenuItem testId="pr-menu-update-merge" icon={<GitBranch />} disabled={busy} onClick={() => act({ action: "UPDATE_BRANCH", method: "MERGE" })}>{t("update_merge")}</MenuItem>
        <MenuItem testId="pr-menu-update-rebase" icon={<GitBranch />} disabled={busy} onClick={() => act({ action: "UPDATE_BRANCH", method: "REBASE" })}>{t("update_rebase")}</MenuItem>
      </>}
      {isOpen && writer && !pr.isMergeQueueEnabled && methods.length > 1 && <>
        <Separator />
        <div role="group" aria-label={t("merge_method")}>
          {methods.map((option) => <button key={option} type="button" role="menuitemradio" aria-checked={option === method}
            data-testid={`pr-method-${option.toLowerCase()}`} onClick={() => { setMethod(option); setOpen(false); }}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] text-foreground hover:bg-secondary">
            <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center text-accent">{option === method && <CircleDot className="h-3.5 w-3.5" />}</span>
            {t(`method.${MERGE_LABEL[option]}`)}
          </button>)}
        </div>
      </>}
      <Separator />
      <MenuItem testId="pr-menu-github" icon={<ArrowUpRight />} onClick={() => { setOpen(false); void openWebLink(urlOf(pr)); }}>{t("open_github")}</MenuItem>
      <MenuItem testId="pr-menu-copy-link" icon={<Copy />} onClick={() => { setOpen(false); void copy(urlOf(pr), t("copied"), t("copy_failed")); }}>{t("copy_link")}</MenuItem>
      <MenuItem testId="pr-menu-copy-checkout" icon={<Copy />} onClick={() => { setOpen(false); void copy(checkoutCommand(pr), t("copied"), t("copy_failed")); }}>{t("copy_checkout")}</MenuItem>
      {pr.viewerCanUpdate && isOpen && <>
        <Separator />
        {ask("CLOSE", t("close"), t("confirm_close"), { action: "CLOSE" }, <GitPullRequestClosed />, true)}
      </>}
      {pr.viewerCanUpdate && pr.state === "CLOSED" && <>
        <Separator />
        <MenuItem testId="pr-menu-reopen" icon={<GitPullRequest />} disabled={busy} onClick={() => act({ action: "REOPEN" })}>{t("reopen")}</MenuItem>
      </>}
      {pr.state === "MERGED" && writer && <>
        <Separator />
        {ask("REVERT", t("revert"), t("confirm_revert"), { action: "REVERT" }, <RotateCcw />)}
      </>}
      {pr.state !== "OPEN" && writer && sameRepo && pr.headRef
        && ask("DELETE_BRANCH", t("delete_branch", { branch: pr.headRefName }), t("confirm_delete_branch"), { action: "DELETE_BRANCH" }, <Trash2 />, true)}
    </div>}
  </div>;
}

