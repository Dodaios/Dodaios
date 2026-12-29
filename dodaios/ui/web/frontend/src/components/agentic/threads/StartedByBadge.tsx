import { Cloud } from "lucide-react";
import { JARVIS_LOGO_PATH } from "@/components/brand/dodaiosLogoPath";
import { fill, useT } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";

/** The lead's agent id (``dodaios.society.roster.LEAD_AGENT_ID``): Dodaios itself. */
export const LEAD_AGENT_ID = "jarvis";
/** What `started_by` opens with when another coding thread opened this one (``chat_threads.THREAD_PREFIX``). */
const OPENED_BY_THREAD = "thread:";

/**
 * The small Dodaios mark on the lower right of a coding agent's logo: this
 * thread was opened by Dodaios (or one of its agents), not by the person. A
 * thread another coding agent opened is an ordinary one and carries no mark.
 * Its parent must be `relative`.
 */
export function StartedByBadge({ startedBy, testId }: { startedBy: string; testId?: string }) {
  const t = useT();
  if (startedBy.startsWith(OPENED_BY_THREAD)) return null;
  const label = startedBy === LEAD_AGENT_ID ? t("ide_threads.started_by_lead") : t("ide_threads.started_by_agent");
  return <span role="img" aria-label={label} title={label} data-testid={testId}
    className="absolute -bottom-1 -right-1 flex h-[11px] w-[11px] items-center justify-center rounded-full bg-foreground-strong ring-1 ring-black/40">
    <svg aria-hidden viewBox="0 0 256 256" className="h-[8px] w-[8px] text-background">
      <path d={JARVIS_LOGO_PATH} fillRule="evenodd" fill="currentColor" />
    </svg>
  </span>;
}

/**
 * The small fork mark on the lower right of a coding agent's logo: this
 * thread was forked from another conversation. Mirrors `StartedByBadge`;
 * when both sit on the same logo, this one moves to the upper right so
 * neither hides the other. Its parent must be `relative`.
 */
export function ForkedBadge({ sourceTitle, secondary = false, testId }: {
  sourceTitle?: string;
  secondary?: boolean;
  testId?: string;
}) {
  const t = useT();
  const label = sourceTitle
    ? fill(t("ide_threads.forked_from"), { thread: sourceTitle })
    : t("ide_threads.forked_thread");
  return <span role="img" aria-label={label} title={label} data-testid={testId}
    className={cn(
      "absolute -right-1 flex h-[11px] w-[11px] items-center justify-center rounded-full bg-foreground-strong ring-1 ring-black/40",
      secondary ? "-top-1" : "-bottom-1",
    )}>
    <svg aria-hidden viewBox="0 0 16 16" className="h-[8px] w-[8px] text-background">
      <circle cx="4.5" cy="3.5" r="2" fill="currentColor" />
      <circle cx="11.5" cy="3.5" r="2" fill="currentColor" />
      <circle cx="8" cy="12.5" r="2" fill="currentColor" />
      <path d="M4.5 5.2v1.6a2 2 0 0 0 2 2h3a2 2 0 0 0 2-2V5.2M8 8.8v2"
        fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  </span>;
}

/**
 * The cloud mark at the right end of a thread row: this thread does not run on
 * this computer. Either in its provider's cloud (Claude Cloud, Codex Cloud,
 * Devin Cloud) or, with `computer`, on another computer the person connected.
 * A plain outline in the row's muted colour. With `href` it is a link: a click
 * opens the session in the cloud's own web app, in the person's real browser
 * (the desktop WebView drops `target="_blank"`).
 */
export function CloudMark({ testId, href, cloudLabel, computer }: {
  testId?: string; href?: string; cloudLabel?: string; computer?: string;
}) {
  const t = useT();
  const runs = computer ? fill(t("ide_threads.runs_on_computer"), { computer }) : t("ide_threads.runs_in_cloud");
  const icon = <Cloud aria-hidden className="h-3.5 w-3.5" strokeWidth={1.75} />;
  if (!href) {
    return <span role="img" aria-label={runs} title={runs} data-testid={testId}
      className="flex shrink-0 items-center p-1 text-muted-foreground">
      {icon}
    </span>;
  }
  const open = fill(t("ide_threads.open_cloud_session"), { cloud: cloudLabel || runs });
  return <a href={href} target="_blank" rel="noreferrer" aria-label={open} title={open} data-testid={testId}
    draggable={false}
    onClick={(event) => {
      event.preventDefault();
      event.stopPropagation();
      void openExternalUrl(href);
    }}
    className="flex shrink-0 items-center rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
    {icon}
  </a>;
}
