import { memo, useMemo } from "react";
import { fill, useT } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { SiteIcon } from "./WebLink";
import { extractActionLinks, type ActionLink } from "./actionLinks";
import type { TurnItem } from "./reduce";

/**
 * Compact actionable link cards shown at the foot of an assistant turn when
 * the agent started, created, or linked an actionable external resource (such
 * as a GitHub Actions workflow run, pull request, release, deployment, or
 * shared document).
 */

/** GitHub Octocat mark (16px, currentColor so it stays crisp in light and dark themes). */
function GitHubMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 16 16"
      width={16}
      height={16}
      fill="currentColor"
      aria-hidden="true"
      data-testid="action-link-github-icon"
      className={cn("shrink-0 text-foreground", className)}
    >
      <path d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z" />
    </svg>
  );
}

function linkTitle(link: ActionLink, t: (key: string) => string): string {
  if (link.label) return link.label;
  const ref = link.ref ?? "";
  switch (link.kind) {
    case "github_workflow_run":
      return ref ? fill(t("action_links.title_github_workflow_run"), { ref }) : t("action_links.subtitle_github_workflow_run");
    case "github_workflow":
      return ref || t("action_links.subtitle_github_workflow");
    case "github_pr":
      return ref ? fill(t("action_links.title_github_pr"), { ref }) : t("action_links.subtitle_github_pr");
    case "github_pr_new":
      return t("action_links.title_github_pr_new");
    case "github_release":
      return ref ? fill(t("action_links.title_github_release"), { ref }) : t("action_links.subtitle_github_release");
    case "github_issue":
      return ref ? fill(t("action_links.title_github_issue"), { ref }) : t("action_links.subtitle_github_issue");
    case "gitlab_mr":
      return ref ? fill(t("action_links.title_gitlab_mr"), { ref }) : t("action_links.subtitle_gitlab_mr");
    case "gitlab_pipeline":
      return ref ? fill(t("action_links.title_gitlab_pipeline"), { ref }) : t("action_links.subtitle_gitlab_pipeline");
    case "deployment":
      return link.context;
    case "document":
      return ref ? `${link.site} ${ref}` : link.site;
  }
}

function linkSubtitle(link: ActionLink, t: (key: string) => string): string {
  const kindLabel = t(`action_links.subtitle_${link.kind}`);
  if (link.kind === "document") {
    return link.ref ? `${link.site} · ${link.ref}` : `${kindLabel} · ${link.site}`;
  }
  if (link.context && link.context !== kindLabel) {
    return `${kindLabel} · ${link.context}`;
  }
  return kindLabel;
}

export function ActionLinkCard({ link }: { link: ActionLink }) {
  const t = useT();
  const title = linkTitle(link, t);
  const subtitle = linkSubtitle(link, t);
  const openAria = fill(t("action_links.open_aria"), { title });

  if (link.kind === "github_pr" || link.kind === "github_pr_new" || link.kind === "gitlab_mr") {
    return <span data-testid="action-link-card" data-kind={link.kind} className="min-w-0 max-w-full">
      <button type="button" data-testid="action-link-open" title={link.url} aria-label={openAria}
        onClick={() => void openExternalUrl(link.url)}
        className="inline-flex max-w-full items-center gap-1.5 rounded-md px-1 py-0.5 align-middle text-xs text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        {link.host === "github.com" ? <GitHubMark className="h-3.5 w-3.5" /> : <SiteIcon host={link.host} className="h-3.5 w-3.5" />}
        <span className="truncate">{link.context}</span>
        <span className="max-w-48 truncate font-medium text-foreground">{link.ref ? `#${link.ref}` : title}</span>
      </button>
    </span>;
  }

  return (
    <article
      data-testid="action-link-card"
      data-kind={link.kind}
      className="w-full max-w-[460px] rounded-xl border border-border bg-card px-4 py-3.5 shadow-rim"
    >
      <div className="flex min-w-0 items-center gap-2">
        {link.host === "github.com" ? (
          <GitHubMark className="h-4 w-4" />
        ) : (
          <SiteIcon host={link.host} className="h-4 w-4 shrink-0" />
        )}
        <p className="m-0 min-w-0 flex-1 truncate text-sm font-semibold leading-5 text-foreground" title={title}>
          {title}
        </p>
      </div>
      <p className="m-0 mt-1 truncate text-[13px] leading-5 text-muted-foreground" title={subtitle}>
        {subtitle}
      </p>
      <div className="mt-2.5 flex items-center">
        <button
          type="button"
          data-testid="action-link-open"
          aria-label={openAria}
          title={link.url}
          onClick={() => void openExternalUrl(link.url)}
          className="inline-flex items-center rounded-full border border-border bg-secondary/75 px-3.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t("action_links.open")}
        </button>
      </div>
    </article>
  );
}

export const ActionLinkCards = memo(function ActionLinkCards({
  turn,
  className,
}: {
  turn: TurnItem;
  className?: string;
}) {
  // GitHub pull requests render natively inline inside assistant responses with
  // live state icons and open the Pull Request side panel directly, so omit them
  // from the turn-footer action cards to keep the footer focused on changes.
  const links = useMemo(
    () => extractActionLinks(turn).filter((link) => link.kind !== "github_pr"),
    [turn],
  );
  if (links.length === 0) return null;
  return (
    <div
      data-testid="action-link-cards"
      className={cn("flex min-w-0 flex-col gap-2", className)}
    >
      {links.map((link) => (
        <ActionLinkCard key={link.url} link={link} />
      ))}
    </div>
  );
});
