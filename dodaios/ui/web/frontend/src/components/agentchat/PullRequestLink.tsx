import { Children, type MouseEvent, type ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { HoverCard } from "@/components/ui/hover-card";
import { GitHubIcon } from "@/components/agentic/GitHubIcon";
import { PULL_REQUEST_LOOK } from "@/components/agentic/threads/ThreadPullRequests";
import { usePullRequestState } from "@/components/agentic/pullRequestStates";
import { showPullRequest } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import type { PullRequestRef } from "@/store/idePullRequest";
import { looksLikeAddress } from "./webLinks";

/**
 * Native inline GitHub pull request link for chat answers.
 *
 * Draws GitHub's live pull request icon in its state colour (green open,
 * grey draft, amber merge queue, purple merged, red closed) right beside the
 * reference text, updates retroactively whenever the pull request's state
 * changes, and opens the IDE's Pull request side panel on click.
 */
export function PullRequestLink({
  pr,
  href,
  defaultRepo,
  children,
}: {
  pr: PullRequestRef;
  href: string;
  /** The current thread's repository, used to shorten bare PR URLs to `#123`. */
  defaultRepo?: string | null;
  children?: ReactNode;
}) {
  const t = useT();
  const live = usePullRequestState(pr);
  const look = live ? PULL_REQUEST_LOOK[live.state] : null;
  const iconName = look?.icon ?? "git-pull-request";
  const iconTone = look?.tone ?? "text-muted-foreground";
  const stateLabel = look ? t(look.label) : null;

  const childArray = Children.toArray(children);
  const allStrings = childArray.length > 0 && childArray.every((child) => typeof child === "string");
  const written = allStrings ? childArray.join("") : null;
  const sameRepo = Boolean(defaultRepo && defaultRepo.toLowerCase() === pr.repo.toLowerCase());
  const shortFallback = sameRepo ? `#${pr.number}` : `${pr.repo} #${pr.number}`;
  const displayText = written !== null
    ? (looksLikeAddress(written) ? shortFallback : written)
    : childArray.length === 0
      ? shortFallback
      : null;

  const openPr = (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    showPullRequest(pr);
  };

  const sized = Boolean(live && (live.additions > 0 || live.deletions > 0));
  const card = (
    <a
      href={href}
      onClick={openPr}
      data-testid="pr-link-card"
      className="group/card flex min-w-0 flex-col gap-1 rounded-md py-0.5 no-underline outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <span className="line-clamp-2 text-[13px] font-semibold leading-snug text-popover-foreground">
        {live?.title || `${pr.repo} #${pr.number}`}
      </span>
      <span className="flex min-w-0 items-center gap-1.5 text-[12px] text-muted-foreground">
        <GitHubIcon name={iconName} width={13} height={13} className={cn("shrink-0", iconTone)} />
        {stateLabel && <span className={cn("shrink-0 font-medium", iconTone)}>{stateLabel}</span>}
        {stateLabel && <span aria-hidden>·</span>}
        <span className="min-w-0 flex-1 truncate">{pr.repo} #{pr.number}</span>
        {sized && live && (
          <span className="shrink-0 tabular-nums">
            <span className="text-[#1a7f37] dark:text-[#3fb950]">+{live.additions}</span>{" "}
            <span className="text-[#cf222e] dark:text-[#f85149]">−{live.deletions}</span>
          </span>
        )}
        <ArrowUpRight aria-hidden className="h-3.5 w-3.5 shrink-0 transition-colors group-hover/card:text-popover-foreground" />
      </span>
    </a>
  );

  // Keep the status icon attached to the first word so it never wraps alone.
  const space = displayText ? displayText.search(/\s/) : -1;
  const first = displayText === null ? null : space === -1 ? displayText : displayText.slice(0, space);
  const rest = displayText === null || space === -1 ? "" : displayText.slice(space);
  const underline = "underline decoration-foreground/40 decoration-1 underline-offset-4 group-hover/prlink:decoration-foreground";
  const icon = (
    <GitHubIcon
      name={iconName}
      width={14}
      height={14}
      data-testid="pr-link-icon"
      data-icon={iconName}
      className={cn("mr-[0.28em] inline-block h-[1em] w-[1em] -translate-y-[0.08em] align-middle", iconTone)}
    />
  );

  const ariaLabel = stateLabel
    ? `${pr.repo} #${pr.number} · ${stateLabel}`
    : `${pr.repo} #${pr.number}`;

  return (
    <HoverCard
      content={card}
      label={ariaLabel}
      side="above"
      className="inline"
      cardClassName="w-[320px] px-3 py-2"
    >
      <a
        href={href}
        onClick={openPr}
        aria-label={ariaLabel}
        data-testid="pr-link"
        data-pr-repo={pr.repo}
        data-pr-number={pr.number}
        data-pr-state={live?.state ?? "unknown"}
        className="not-prose group/prlink text-foreground no-underline"
      >
        {first === null ? (
          <>{icon}<span className={underline}>{children}</span></>
        ) : (
          <>
            <span className="whitespace-nowrap">
              {icon}
              <span className={underline}>{first}</span>
            </span>
            {rest && <span className={underline}>{rest}</span>}
          </>
        )}
      </a>
    </HoverCard>
  );
}
