import { CheckCircle2, CircleDot, GitCommitHorizontal, GitMerge, GitPullRequest, GitPullRequestClosed, MessageSquare, XCircle } from "lucide-react";
import { cn } from "@/lib/utils";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { urlOf, type Detail } from "@/views/codeReview/api";
import { timeline, type TimelineEntry } from "./pullRequestModel";
import { useAgo, usePrText } from "./pullRequestParts";

function look(entry: TimelineEntry) {
  if (entry.kind === "commit") return { icon: GitCommitHorizontal, tone: "text-muted-foreground" };
  if (entry.kind === "merged") return { icon: GitMerge, tone: "text-[#8250df] dark:text-[#a371f7]" };
  if (entry.kind === "closed") return { icon: GitPullRequestClosed, tone: "text-destructive" };
  if (entry.kind === "opened") return { icon: GitPullRequest, tone: "text-success" };
  if (entry.state === "APPROVED") return { icon: CheckCircle2, tone: "text-success" };
  if (entry.state === "CHANGES_REQUESTED") return { icon: XCircle, tone: "text-destructive" };
  if (entry.kind === "review") return { icon: CircleDot, tone: "text-muted-foreground" };
  return { icon: MessageSquare, tone: "text-muted-foreground" };
}

/** Commits, reviews, comments and the merge, in the order they happened. */
export function PullRequestTimeline({ pr, order }: { pr: Detail; order: "newest" | "oldest" }) {
  const t = usePrText();
  const ago = useAgo();
  const entries = order === "newest" ? timeline(pr).reverse() : timeline(pr);
  const more = (pr.history?.totalCount ?? 0) > (pr.history?.nodes.length ?? 0);
  return <ol data-testid="pr-timeline" className="relative px-4 py-3 text-xs">
    {entries.map((entry) => {
      const { icon: Icon, tone } = look(entry);
      const summary = entry.kind === "commit" ? entry.text
        : entry.kind === "review" ? t(`review_state.${entry.state ?? "COMMENTED"}`)
          : entry.kind === "comment" ? (entry.path ? t("commented_on", { path: entry.path }) : t("commented"))
            : t(`event.${entry.kind}`);
      return <li key={entry.key} data-testid="pr-timeline-entry" data-kind={entry.kind} className="group relative flex gap-3 pb-3 last:pb-0">
        <span aria-hidden className="absolute bottom-0 left-[9px] top-5 w-px bg-border group-last:hidden" />
        <span className={cn("relative z-[1] mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-card", tone)}>
          <Icon className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-baseline gap-1.5 text-xs">
            {entry.actor && <strong className="shrink-0 font-medium">{entry.actor}</strong>}
            <span className={cn("min-w-0 truncate", entry.kind === "commit" ? "text-foreground" : "text-muted-foreground")}>{summary}</span>
            {entry.sha && <code className="shrink-0 font-mono text-[11px] text-muted-foreground">{entry.sha.slice(0, 7)}</code>}
            <button type="button" disabled={!entry.url} onClick={() => void openWebLink(entry.url)}
              className="ml-auto shrink-0 text-[11px] text-muted-foreground hover:text-foreground hover:underline disabled:hover:no-underline">{ago(entry.at)}</button>
          </div>
          {(entry.kind === "comment" || entry.kind === "review") && entry.text.trim() &&
            <p className="mt-0.5 line-clamp-2 text-[12px] text-muted-foreground">{entry.text}</p>}
        </div>
      </li>;
    })}
    {more && <li className="pt-2"><button type="button" className="text-[12px] text-accent hover:underline"
      onClick={() => void openWebLink(`${urlOf(pr)}/commits`)}>{t("more_on_github")}</button></li>}
  </ol>;
}
