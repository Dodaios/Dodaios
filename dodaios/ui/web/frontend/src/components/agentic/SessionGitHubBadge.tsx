import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openLinkInIdeBrowser } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { GitHubIcon, type GitHubIconName } from "./GitHubIcon";
import { PANE_BRAND, themeFor, type TerminalAppearance } from "./terminalThemes";
import { useSessionGitHubPane, type SessionGitHubStatus } from "./useSessionGitHub";
import {
  CLOSE_DELAY_MS,
  PULL_REQUEST_LOOK,
  PullRequestCard,
  cardPosition,
  pullRequestsOf,
  type CardPosition,
} from "./threads/ThreadPullRequests";

/**
 * The spinner a check that is still running wears: a quiet track and a turning
 * arc in the pending hue, drawn round the symbol without taking room of its own.
 */
function PendingRing({ appearance }: { appearance: TerminalAppearance }) {
  return <span aria-hidden="true" data-testid="session-github-pending"
    className="pointer-events-none absolute -inset-0.5" style={{ color: themeFor(appearance).yellow }}>
    <svg viewBox="0 0 20 20" className="block h-full w-full animate-spin motion-reduce:animate-none">
      <circle cx="10" cy="10" r="8.5" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="1.5" />
      <path d="M10 1.5a8.5 8.5 0 0 1 8.5 8.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  </span>;
}

/** The header's symbol; while its status is being confirmed it sits inside the spinner. */
function Glyph({ icon, pending, appearance, tone = "" }: {
  icon: GitHubIconName | null;
  pending: boolean;
  appearance: TerminalAppearance;
  /** GitHub's colour for the pull request's state. */
  tone?: string;
}) {
  const size = pending ? 10 : 16;
  return <span className="relative inline-flex h-4 w-4 shrink-0 items-center justify-center">
    {icon && <GitHubIcon name={icon} width={size} height={size} className={`block shrink-0 ${tone}`} />}
    {pending && <PendingRing appearance={appearance} />}
  </span>;
}

export function GitHubStatusBadge({ status, appearance, pending = false }: {
  status: SessionGitHubStatus | null;
  appearance: TerminalAppearance;
  /** The status is still being read, or confirmed after it went old: it spins meanwhile. */
  pending?: boolean;
}) {
  const t = useT();
  const [position, setPosition] = useState<CardPosition | null>(null);
  const [openMode, setOpenMode] = useState<"hover" | "click" | null>(null);
  const anchorRef = useRef<HTMLElement | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const menuId = useId();

  // Only valid GitHub pull requests earn a place in the header.
  const requests = pullRequestsOf(status).filter((request) => request.url !== "");
  const more = (status?.more ?? 0) > 0;
  const hasMultiple = requests.length > 1 || more;
  const open = position !== null;

  useEffect(() => () => clearTimeout(timerRef.current), []);

  useEffect(() => {
    if (!open) return;
    const dismiss = () => {
      clearTimeout(timerRef.current);
      setPosition(null);
      setOpenMode(null);
    };
    const away = (event: PointerEvent) => {
      if (event.target instanceof Node && !cardRef.current?.contains(event.target)
        && !anchorRef.current?.contains(event.target)) dismiss();
    };
    const scrolled = (event: Event) => {
      if (!(event.target instanceof Node && cardRef.current?.contains(event.target))) dismiss();
    };
    document.addEventListener("pointerdown", away, true);
    window.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", dismiss);
    window.addEventListener("blur", dismiss);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      window.removeEventListener("scroll", scrolled, true);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("blur", dismiss);
    };
  }, [open]);

  if (requests.length === 0) return null;

  const lead = PULL_REQUEST_LOOK[requests[0].state];
  const ariaLabel = requests
    .map((request) => `#${request.number} · ${t(PULL_REQUEST_LOOK[request.state].label)}`)
    .join(", ") + (pending ? ` · ${t("ide_panes.github.refreshing")}` : "");

  const computePosition = () => {
    const rect = anchorRef.current?.getBoundingClientRect();
    return rect ? cardPosition(rect, requests.length, window.innerWidth, window.innerHeight) : null;
  };

  const showHover = () => {
    clearTimeout(timerRef.current);
    if (openMode === "click") return;
    const next = computePosition();
    if (!next) return;
    setPosition(next);
    setOpenMode("hover");
  };

  const hideHover = () => {
    clearTimeout(timerRef.current);
    if (openMode === "click") return;
    timerRef.current = setTimeout(() => {
      setPosition(null);
      setOpenMode(null);
    }, CLOSE_DELAY_MS);
  };

  const toggleClick = () => {
    clearTimeout(timerRef.current);
    if (openMode === "click") {
      setPosition(null);
      setOpenMode(null);
      return;
    }
    const next = computePosition();
    if (!next) return;
    setPosition(next);
    setOpenMode("click");
  };

  const closeAndFocus = () => {
    clearTimeout(timerRef.current);
    setPosition(null);
    setOpenMode(null);
    anchorRef.current?.focus();
  };

  const openPr = (url: string) => {
    clearTimeout(timerRef.current);
    setPosition(null);
    setOpenMode(null);
    // WebView2 drops target=_blank: open it in the IDE's Browser tab.
    void openLinkInIdeBrowser(url);
  };

  const handleCardKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape" || event.key === "Tab") {
      event.preventDefault();
      event.stopPropagation();
      closeAndFocus();
      return;
    }
    if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const items = Array.from(cardRef.current?.querySelectorAll<HTMLElement>("button[role=menuitem]") ?? []);
    if (items.length === 0) return;
    const at = items.indexOf(document.activeElement as HTMLElement);
    const index = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
      : (at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[index]?.focus();
  };

  const card = position && <PullRequestCard
    cardRef={cardRef}
    id={menuId}
    testId="session-github-branches"
    requests={requests}
    position={position}
    onOpen={openPr}
    onMouseEnter={() => clearTimeout(timerRef.current)}
    onMouseLeave={hideHover}
    onKeyDown={handleCardKeyDown}
  />;

  if (hasMultiple) {
    return <>
      <button
        ref={(node) => { anchorRef.current = node; }}
        type="button"
        data-header-control="true"
        data-testid="session-github-status"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={ariaLabel}
        className="inline-flex h-6 shrink-0 items-center justify-center gap-1 rounded px-1 opacity-75 transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-current"
        style={{ color: PANE_BRAND[appearance].inkMuted }}
        onMouseEnter={showHover}
        onMouseLeave={hideHover}
        onPointerDown={(event) => event.stopPropagation()}
        onKeyDown={(event) => { if (event.key === "ArrowDown" && !open) { event.preventDefault(); toggleClick(); } }}
        onClick={(event) => { event.stopPropagation(); toggleClick(); }}
      >
        <Glyph icon={lead.icon} pending={pending} appearance={appearance} tone={lead.tone} />
        <span className={cn("text-xs font-medium leading-none tabular-nums", lead.tone)} aria-hidden="true">
          {requests.length}{more ? "+" : ""}
        </span>
      </button>
      {card}
    </>;
  }

  const singleUrl = requests[0].url;
  return <>
    <a
      ref={(node) => { anchorRef.current = node; }}
      data-header-control="true"
      data-testid="session-github-status"
      href={singleUrl}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={ariaLabel}
      className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded opacity-75 transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-current"
      style={{ color: PANE_BRAND[appearance].inkMuted }}
      onMouseEnter={showHover}
      onMouseLeave={hideHover}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        openPr(singleUrl);
      }}
    >
      <Glyph icon={lead.icon} pending={pending} appearance={appearance} tone={lead.tone} />
    </a>
    {card}
  </>;
}

export function SessionGitHubBadge({ workspaceId, name, appearance }: {
  workspaceId?: string;
  name: string;
  appearance: TerminalAppearance;
}) {
  const { status, pending } = useSessionGitHubPane(workspaceId, name);
  return <GitHubStatusBadge status={status} pending={pending} appearance={appearance} />;
}
