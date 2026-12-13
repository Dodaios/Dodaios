import { memo, useEffect, useMemo, useRef, useState, type DragEvent, type KeyboardEvent, type Ref } from "react";
import { createPortal } from "react-dom";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openLinkInIdeBrowser } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { GitHubIcon, type GitHubIconName } from "../GitHubIcon";
import { useThreadGitHub, type SessionGitHubStatus } from "../useSessionGitHub";
import { PULL_REQUEST_TONE } from "../pullRequestTone";
import { loadPullRequestDrag, setDraggedPullRequest, type PullRequestDragPayload } from "./prMentions";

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
const REPO_NAME = /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/;

/** How long the card stays while the pointer travels from the symbol to it. */
export const CLOSE_DELAY_MS = 150;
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
    if (!REPO_NAME.test(row.repo)) continue;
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

function toDragPayload(request: ThreadPullRequest): PullRequestDragPayload {
  return {
    number: request.number,
    state: request.state,
    repo: request.repo,
    url: request.url,
    title: request.title,
  };
}

/** One pull request in the card: its title, then state, repository and size. */
function PullRequestRow({
  request,
  onOpen,
  onDragStart,
  onDragEnd,
}: {
  request: ThreadPullRequest;
  onOpen: (url: string) => void;
  onDragStart: (event: DragEvent<HTMLButtonElement>, request: ThreadPullRequest) => void;
  onDragEnd: () => void;
}) {
  const t = useT();
  const look = PULL_REQUEST_LOOK[request.state];
  const sized = request.additions > 0 || request.deletions > 0;
  return <button type="button" role="menuitem" aria-disabled={!request.url || undefined}
    draggable
    data-testid={`thread-pr-card-row-${request.number}`}
    onClick={(event) => { event.stopPropagation(); if (request.url) onOpen(request.url); }}
    onDragStart={(event) => onDragStart(event, request)}
    onDragEnd={onDragEnd}
    className={cn(
      "flex w-full min-w-0 cursor-grab flex-col gap-0.5 rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-muted focus-visible:bg-muted focus-visible:outline-none active:cursor-grabbing",
      !request.url && "cursor-grab",
    )}>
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

/** The popover card shared by the sidebar row mark and header PR badges. */
export function PullRequestCard({
  requests,
  position,
  onOpen,
  onDragStart,
  onDragEnd,
  onMouseEnter,
  onMouseLeave,
  onKeyDown,
  cardRef,
  id,
  testId,
}: {
  requests: ThreadPullRequest[];
  position: CardPosition;
  onOpen: (url: string) => void;
  onDragStart?: (event: DragEvent<HTMLButtonElement>, request: ThreadPullRequest) => void;
  onDragEnd?: () => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  cardRef?: Ref<HTMLDivElement>;
  id?: string;
  testId: string;
}) {
  const t = useT();
  const handleDragStart = (event: DragEvent<HTMLButtonElement>, request: ThreadPullRequest) => {
    if (onDragStart) { onDragStart(event, request); return; }
    event.stopPropagation();
    const payload = toDragPayload(request);
    loadPullRequestDrag(event.dataTransfer, payload);
    setDraggedPullRequest(payload);
  };
  const handleDragEnd = () => {
    if (onDragEnd) { onDragEnd(); return; }
    setDraggedPullRequest(null);
  };
  return createPortal(
    <div
      ref={cardRef}
      id={id}
      role="menu"
      aria-label={t("ide_threads.pull_requests")}
      data-testid={testId}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onClick={(event) => event.stopPropagation()}
      onKeyDown={onKeyDown}
      style={{ ...position, width: CARD_WIDTH }}
      className="fixed z-[90] max-w-[calc(100vw-16px)] overflow-y-auto overscroll-contain rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg"
    >
      {requests.map((request) => (
        <PullRequestRow
          key={`${request.repo}#${request.number}`}
          request={request}
          onOpen={onOpen}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
        />
      ))}
    </div>,
    document.body,
  );
}

/**
 * The pull request mark at the end of a thread row: GitHub's symbol in
 * GitHub's colour for the thread's most pressing pull request, and how many
 * it has when there are several. Hovering it opens a card listing each pull
 * request; a click on one opens it. Nothing while the thread has none.
 */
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
  const { status } = useThreadGitHub(
    sessionId,
    updatedMs !== undefined ? { running, waiting, updatedMs } : undefined,
  );
  const requests = useMemo(() => pullRequestsOf(status), [status]);
  const more = (status?.more ?? 0) > 0;
  const anchor = useRef<HTMLSpanElement>(null);
  const card = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const dragging = useRef(false);
  const [position, setPosition] = useState<CardPosition | null>(null);

  useEffect(() => () => {
    clearTimeout(timer.current);
    if (dragging.current) {
      dragging.current = false;
      setDraggedPullRequest(null);
    }
  }, []);
  useEffect(() => {
    if (!position) return;
    const close = () => {
      if (dragging.current) return;
      setPosition(null);
    };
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

  if (requests.length === 0) return null;
  const lead = PULL_REQUEST_LOOK[requests[0].state];

  const show = () => {
    clearTimeout(timer.current);
    const rect = anchor.current?.getBoundingClientRect();
    if (!rect) return;
    setPosition(cardPosition(rect, requests.length, window.innerWidth, window.innerHeight));
  };
  const hide = () => {
    if (dragging.current) return;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setPosition(null), CLOSE_DELAY_MS);
  };
  const startDrag = (event: DragEvent<HTMLElement>, request: ThreadPullRequest) => {
    event.stopPropagation();
    dragging.current = true;
    clearTimeout(timer.current);
    const payload = toDragPayload(request);
    loadPullRequestDrag(event.dataTransfer, payload);
    setDraggedPullRequest(payload);
  };
  const endDrag = () => {
    dragging.current = false;
    setDraggedPullRequest(null);
    setPosition(null);
  };
  const open = (url: string) => {
    setPosition(null);
    // WebView2 drops target=_blank: the IDE's Browser tab opens it.
    void openLinkInIdeBrowser(url);
  };

  return <>
    <span ref={anchor} role="img" aria-label={requests.map((request) => `#${request.number} · ${t(PULL_REQUEST_LOOK[request.state].label)}`).join(", ")}
      draggable
      data-testid={`thread-prs-${sessionId}`} onMouseEnter={show} onMouseLeave={hide}
      onDragStart={(event) => startDrag(event, requests[0])}
      onDragEnd={endDrag}
      className={cn("flex shrink-0 cursor-grab items-center gap-1 text-sm font-medium tabular-nums active:cursor-grabbing", lead.tone)}>
      <GitHubIcon name={lead.icon} width={16} height={16} className="shrink-0" />
      {(requests.length > 1 || more) && <span>{requests.length}{more ? "+" : ""}</span>}
    </span>
    {position && <PullRequestCard
      cardRef={card}
      testId={`thread-pr-card-${sessionId}`}
      requests={requests}
      position={position}
      onOpen={open}
      onDragStart={startDrag}
      onDragEnd={endDrag}
      onMouseEnter={() => clearTimeout(timer.current)}
      onMouseLeave={hide}
    />}
  </>;
});
