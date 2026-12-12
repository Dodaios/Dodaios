import { memo, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDownCircle, ArrowUpCircle, CheckCircle2, CircleHelp, FilePenLine, GitBranch, GitMerge, GitPullRequestClosed, GitPullRequestCreate, GitPullRequestDraft, GitPullRequest, ListOrdered, ArrowLeftRight } from "lucide-react";
import { createPortal } from "react-dom";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openLinkInIdeBrowser } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { GitHubIcon, type GitHubIconName } from "../GitHubIcon";
import { useThreadGitHub, type Publication, type SessionGitHubStatus } from "../useSessionGitHub";
import { PULL_REQUEST_TONE } from "../pullRequestTone";

type PullRequestState = Exclude<SessionGitHubStatus["state"], "branch">;

/** GitHub's own symbol and colour for each pull request state. */
export const PULL_REQUEST_LOOK: Record<PullRequestState, { icon: GitHubIconName; tone: string; label: string }> = {
  open: { icon: "git-pull-request", tone: PULL_REQUEST_TONE.open, label: "ide_threads.pr_state_open" },
  draft: { icon: "git-pull-request-draft", tone: PULL_REQUEST_TONE.draft, label: "ide_threads.pr_state_draft" },
  queued: { icon: "git-merge-queue", tone: PULL_REQUEST_TONE.queued, label: "ide_threads.pr_state_queued" },
  merged: { icon: "git-merge", tone: PULL_REQUEST_TONE.merged, label: "ide_threads.pr_state_merged" },
  closed: { icon: "git-pull-request-closed", tone: PULL_REQUEST_TONE.closed, label: "ide_threads.pr_state_closed" },
};

/** Which pull request a row's symbol stands for: work still open before finished work. */
const RANK: Record<PullRequestState, number> = { queued: 0, open: 1, draft: 2, merged: 3, closed: 4 };

/** Only a GitHub pull request link is opened from the card. */
const PULL_URL = /^https:\/\/github\.com\/[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+\/pull\/[1-9]\d*$/;

/** How long the card stays while the pointer travels from the symbol to it. */
const CLOSE_DELAY_MS = 150;
const CARD_WIDTH = 360;
/** Space between the symbol and the card, and between the card and the window's edge. */
const CARD_GAP = 6;
const EDGE = 8;
/** What one pull request takes in the card, and the card's own padding and border. */
const CARD_ROW_PX = 48;
const CARD_FRAME_PX = 10;

/** Where the card sits: hung under its symbol, or standing on it near the window's lower edge. */
export type CardPosition = { left: number; maxHeight: number } & ({ top: number } | { bottom: number });

/**
 * The card hangs under the symbol with its right edge on the symbol's, so it
 * lies over the list and not over the row's own actions, the pointer or the
 * conversation beside the list. Where it would run out of the window below,
 * it stands on the symbol instead, if there is more room above. It never
 * grows past the window's edge: a longer list scrolls.
 */
export function cardPosition(
  mark: { left: number; right: number; top: number; bottom: number }, count: number, windowWidth: number, windowHeight: number,
): CardPosition {
  const left = Math.max(EDGE, Math.min(mark.right - CARD_WIDTH, windowWidth - CARD_WIDTH - EDGE));
  const top = mark.bottom + CARD_GAP;
  const height = count * CARD_ROW_PX + CARD_FRAME_PX;
  const below = windowHeight - EDGE - top;
  const above = mark.top - CARD_GAP - EDGE;
  if (height <= below || above <= below) return { left, top, maxHeight: below };
  return { left, bottom: windowHeight - mark.top + CARD_GAP, maxHeight: above };
}

export interface ThreadPullRequest {
  number: number;
  state: PullRequestState;
  repo: string;
  url: string;
  title: string;
  additions: number;
  deletions: number;
}

/** The pull requests a thread's coding agent opened, most pressing first. */
export function pullRequestsOf(status: SessionGitHubStatus | null): ThreadPullRequest[] {
  if (!status) return [];
  const seen = new Set<string>();
  const out: ThreadPullRequest[] = [];
  for (const row of [status, ...(status.others ?? [])]) {
    if (!row.owned || !row.published || row.number === null || row.state === "branch" || !(row.state in PULL_REQUEST_LOOK)) continue;
    // A thread may open pull requests in several repositories, with the same number in each.
    const key = `${row.repo}#${row.number}`.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      number: row.number, state: row.state, repo: row.repo,
      url: PULL_URL.test(row.url) ? row.url : "",
      title: row.title ?? "", additions: row.additions ?? 0, deletions: row.deletions ?? 0,
    });
  }
  return out.sort((a, b) => RANK[a.state] - RANK[b.state] || b.number - a.number);
}

/** One pull request in the card: its title, then state, repository and size. */
function PullRequestRow({ request, onOpen }: { request: ThreadPullRequest; onOpen: (url: string) => void }) {
  const t = useT();
  const look = PULL_REQUEST_LOOK[request.state];
  const sized = request.additions > 0 || request.deletions > 0;
  return <button type="button" disabled={!request.url}
    data-testid={`thread-pr-card-row-${request.number}`}
    onClick={(event) => { event.stopPropagation(); if (request.url) onOpen(request.url); }}
    className="flex w-full min-w-0 flex-col gap-0.5 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted focus-visible:bg-muted focus-visible:outline-none disabled:cursor-default">
    <span className="w-full truncate text-sm text-foreground">{request.title || `#${request.number}`}</span>
    <span className="flex w-full min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
      <GitHubIcon name={look.icon} width={12} height={12} className={cn("shrink-0", look.tone)} />
      <span className={cn("shrink-0", look.tone)}>{t(look.label)}</span>
      <span aria-hidden>·</span>
      <span className="min-w-0 truncate">{request.repo} #{request.number}</span>
      {sized && <span className="ml-auto shrink-0 tabular-nums">
        <span className="text-[#1a7f37] dark:text-[#3fb950]">+{request.additions}</span>{" "}
        <span className="text-[#cf222e] dark:text-[#f85149]">−{request.deletions}</span>
      </span>}
    </span>
  </button>;
}

const marks = {
  dirty: FilePenLine, local: GitBranch, push: ArrowUpCircle, diverged: ArrowLeftRight,
  no_pr: GitPullRequestCreate, closed: GitPullRequestClosed, draft: GitPullRequestDraft,
  open: GitPullRequest, queued: ListOrdered, unknown: CircleHelp, main: GitMerge,
};
const priority = Object.keys(marks) as Publication[];

/** A historical PR never certifies new work or another branch of the same agent. */
function publicationOf(status: SessionGitHubStatus | null, pending: boolean) {
  if (!status) return null;
  const rows = [status, ...(status.others ?? [])].filter((row) => row.owned);
  const items = rows.map((row) => {
    const age = Date.now() - row.fetched_at * 1000;
    const stale = pending || (row.available && (!Number.isFinite(age) || age < -5000 || age > 120_000));
    const state: Publication = stale || (!row.available && row.publication !== "dirty")
      ? "unknown" : row.publication || (row.state === "merged" || row.state === "branch" ? "unknown" : row.state);
    return { row, state, sync: stale || !row.available ? "unknown" : row.main_sync ?? "unknown" };
  });
  const first = items.sort((a, b) => priority.indexOf(a.state) - priority.indexOf(b.state)
    || Number(a.sync === "current") - Number(b.sync === "current"))[0];
  if (!first || (!first.row.publication && !first.row.number)) return null;
  if (first.state === "main" && (status.more || items.some(({ row }) => row.shared_checkout))) {
    return { ...first, state: "unknown" as const };
  }
  return first;
}

/** One focusable mark beside the thread button, with the next step and PR links. */
export const ThreadPullRequests = memo(function ThreadPullRequests({
  sessionId,
  running,
  waiting,
  updatedMs,
}: {
  sessionId: string;
  running?: boolean;
  waiting?: boolean;
  updatedMs?: number;
}) {
  const t = useT();
  const { status, pending } = useThreadGitHub(
    sessionId,
    updatedMs !== undefined ? { running, waiting, updatedMs } : undefined,
  );
  const requests = useMemo(() => pullRequestsOf(status), [status]);
  const more = (status?.more ?? 0) > 0;
  const anchor = useRef<HTMLButtonElement>(null);
  const card = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [position, setPosition] = useState<CardPosition | null>(null);

  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (!position) return;
    const close = () => setPosition(null);
    // The card hangs on a row that scrolls away; its own list may scroll.
    const scrolled = (event: Event) => {
      if (!(event.target instanceof Node && card.current?.contains(event.target))) close();
    };
    window.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", close);
    window.addEventListener("blur", close);
    return () => {
      window.removeEventListener("scroll", scrolled, true);
      window.removeEventListener("resize", close);
      window.removeEventListener("blur", close);
    };
  }, [position]);

  const lead = publicationOf(status, pending);
  if (!lead) return null;
  const { row, state, sync } = lead;
  const integrated = state === "main";
  const Icon = integrated && sync === "current" ? CheckCircle2
    : integrated && sync === "behind" ? ArrowDownCircle : marks[state] ?? CircleHelp;
  const tone = integrated ? (sync === "current" ? "text-success" : PULL_REQUEST_TONE.merged)
    : state === "closed" ? "text-destructive" : state === "unknown" || state === "draft" ? "text-muted-foreground"
    : state === "open" || state === "queued" ? "text-primary" : "text-warning";
  const label = t(`ide_threads.publish_${state}`);
  const detail = t(`ide_threads.sync_${sync}`);
  const scope = [row.shared_checkout && t("ide_threads.shared_checkout"), row.repo, row.branch].filter(Boolean).join(" · ");

  const show = () => {
    clearTimeout(timer.current);
    const rect = anchor.current?.getBoundingClientRect();
    if (!rect) return;
    setPosition(cardPosition(rect, requests.length + 2, window.innerWidth, window.innerHeight));
  };
  const hide = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setPosition(null), CLOSE_DELAY_MS);
  };
  const open = (url: string) => {
    setPosition(null);
    // WebView2 drops target=_blank: the IDE's Browser tab opens it.
    void openLinkInIdeBrowser(url);
  };

  return <>
    <button ref={anchor} type="button" aria-label={[scope, label, detail, ...requests.map((pr) => `#${pr.number}`)].join(", ")}
      aria-expanded={!!position} data-testid={`thread-prs-${sessionId}`} data-publication={state}
      onFocus={show} onBlur={hide} onMouseEnter={show} onMouseLeave={hide}
      onClick={(event) => { event.stopPropagation(); show(); }}
      onKeyDown={(event) => {
        if (event.key === "Escape") setPosition(null);
        if (event.key === "ArrowDown" || (event.key === "Tab" && !event.shiftKey && position)) {
          const link = card.current?.querySelector<HTMLButtonElement>("button:enabled");
          if (link) { event.preventDefault(); link.focus(); }
        }
      }}
      className={cn("flex h-5 min-w-5 shrink-0 items-center justify-center gap-1 rounded-md text-xs font-medium tabular-nums hover:bg-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", tone)}>
      <Icon aria-hidden size={16} strokeWidth={1.85} />
      {(requests.length > 1 || more) && <span>{requests.length || ""}{more ? "+" : ""}</span>}
    </button>
    {position && createPortal(<div ref={card} role="group" aria-label={label}
      onFocus={() => clearTimeout(timer.current)} onBlur={hide}
      onKeyDown={(event) => {
        if (event.key === "Escape") { anchor.current?.focus(); setPosition(null); }
      }}
      data-testid={`thread-pr-card-${sessionId}`}
      onMouseEnter={() => clearTimeout(timer.current)} onMouseLeave={hide}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
      style={{ ...position, width: CARD_WIDTH }}
      className="fixed z-[90] max-w-[calc(100vw-16px)] overflow-y-auto overscroll-contain rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg">
      <div className={cn("px-2.5 py-2", requests.length && "mb-1 border-b border-border")}>
        <div className="flex items-center gap-2 text-sm font-medium">
          <Icon aria-hidden size={16} className={cn("shrink-0", tone)} />{label}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">{detail}</div>
        <div className="mt-1 break-all font-mono text-xs text-muted-foreground">{scope}</div>
      </div>
      {requests.map((request) => <PullRequestRow key={`${request.repo}#${request.number}`} request={request} onOpen={open} />)}
    </div>, document.body)}
  </>;
});
