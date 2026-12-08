/**
 * The list on the left of a project's page, read like an inbox: one row per
 * thing, a title and one quiet line under it, grouped by what the person does
 * with it. Work to review and proposals to approve come first. Every detail of
 * a row is in the reading pane, so a row never grows into a box.
 */
import { useState, type ReactNode } from "react";
import {
  BookOpen,
  CircleCheck,
  CircleDashed,
  CircleSlash,
  CircleX,
  GitMerge,
  GitPullRequest,
  Lightbulb,
  Loader2,
  Plus,
  Search,
  Target,
  ChartNoAxesColumn,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type FolioRun, type FolioCheck, type FolioGoal, type FolioLesson, type FolioProject, type FolioRecord } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { Count, ErrorLine, TextLink, joinFacts } from "./parts";
import { AgentBadge, PrBadge } from "./visual";
import { inkDay, word, type Inbox, type InboxGroup, type InboxItem } from "./words";

/** What the learned rows count: goals, the record, checks and lessons of the project. */
export interface Learned {
  checks: FolioCheck[];
  lessons: FolioLesson[];
  goals: FolioGoal[];
  record: FolioRecord | undefined;
}

/** History rows shown before the person asks for the older ones. */
const PAST_HEAD = 8;

interface RowLook {
  icon: ReactNode;
  title: string;
  meta: string;
  /** Who built it and where it went: the coding agent's mark and the pull request. */
  who?: ReactNode;
  /** A row whose work ended without a merge reads quieter. */
  quiet?: boolean;
}

function useRowLook(locale: string, titles: ReadonlyMap<string, string>, learned: Learned) {
  const t = useT();
  const icon = (node: ReactNode, tone: string) => <span className={cn("mt-0.5 shrink-0 [&>svg]:h-4 [&>svg]:w-4", tone)}>{node}</span>;
  return (item: InboxItem): RowLook => {
    switch (item.type) {
      case "research":
        return { icon: icon(<Search aria-hidden="true" />, "text-accent"), title: item.investigation.question,
          meta: t(`folio.research.${item.investigation.state}`) };
      case "review": {
        const { run } = item;
        const where = run.pr
          ? joinFacts([fill(t("folio.pr.link"), { number: run.pr.number }), t(run.pr.draft ? "folio.pr.draft" : "folio.pr.ready")])
          : t("folio.inbox.local_branch");
        return {
          icon: icon(<GitPullRequest aria-hidden="true" />, "text-accent"),
          title: titles.get(run.proposal) || run.branch,
          meta: joinFacts([t("folio.inbox.review_meta"), !run.provider && where]),
          who: run.provider ? <Who run={run} /> : undefined,
        };
      }
      case "proposal": {
        const { proposal } = item;
        const queued = proposal.state === "queued";
        return {
          icon: queued
            ? icon(<CircleCheck aria-hidden="true" />, "text-success")
            : icon(<Lightbulb aria-hidden="true" />, "text-muted-foreground"),
          title: proposal.title,
          meta: joinFacts([
            word(t, "kind", proposal.kind),
            word(t, "size", proposal.size),
            queued ? t("folio.inbox.queued_meta") : proposal.created_ms > 0 && relativeTime(proposal.created_ms, locale),
          ]),
        };
      }
      case "work": {
        const { run } = item;
        return {
          icon: icon(<Loader2 aria-hidden="true" className="motion-safe:animate-spin" />, "text-success"),
          title: titles.get(run.proposal) || run.branch,
          meta: joinFacts([word(t, "stage", run.stage), run.started_ms > 0 && relativeTime(run.started_ms, locale)]),
          who: run.provider || run.pr ? <Who run={run} /> : undefined,
        };
      }
      case "past": {
        const outcome = item.run?.state ?? item.proposal?.state ?? "";
        const ts = item.run?.updated_ms ?? item.proposal?.updated_ms ?? 0;
        const shape =
          outcome === "merged" ? (
            icon(<GitMerge aria-hidden="true" />, "text-[hsl(var(--gh-merged))]")
          ) : outcome === "failed" ? (
            icon(<CircleX aria-hidden="true" />, "text-destructive")
          ) : outcome === "stopped" ? (
            icon(<CircleDashed aria-hidden="true" />, "text-muted-foreground")
          ) : (
            icon(<CircleSlash aria-hidden="true" />, "text-muted-foreground")
          );
        return {
          icon: shape,
          title: item.run ? titles.get(item.run.proposal) || item.run.branch : (item.proposal?.title ?? ""),
          meta: joinFacts([word(t, "outcome", outcome), inkDay(ts, locale)]),
          who: item.run && (item.run.provider || item.run.pr) ? <Who run={item.run} /> : undefined,
          quiet: outcome !== "merged" && outcome !== "declined",
        };
      }
      case "goals": {
        const open = learned.goals.filter((goal) => goal.state === "open").length;
        return {
          icon: icon(<Target aria-hidden="true" />, open > 0 ? "text-accent" : "text-muted-foreground"),
          title: t("folio.goals.title"),
          meta: fill(t("folio.inbox.goals_meta"), { open, done: learned.goals.length - open }),
        };
      }
      case "record":
        return {
          icon: icon(<ChartNoAxesColumn aria-hidden="true" />, "text-muted-foreground"),
          title: t("folio.record.title"),
          meta: fill(t("folio.inbox.record_meta"), {
            n: (learned.record?.cells ?? []).reduce((sum, cell) => sum + cell.settled, 0),
          }),
        };
      case "learned":
        return {
          icon: icon(<BookOpen aria-hidden="true" />, "text-muted-foreground"),
          title: t("folio.inbox.learned_row"),
          meta: fill(t("folio.inbox.learned_meta"), {
            checks: learned.checks.filter((c) => c.state !== "archived").length,
            lessons: learned.lessons.length,
          }),
        };
    }
  };
}

/** The agent and the pull request of a run, small, on the row's last line. */
function Who({ run }: { run: FolioRun }) {
  return (
    <span className="mt-0.5 flex min-w-0 items-center gap-3">
      <AgentBadge run={run} size="sm" />
      <PrBadge run={run} compact />
    </span>
  );
}

function Row({ item, look, selected, onSelect }: { item: InboxItem; look: RowLook; selected: boolean; onSelect: () => void }) {
  return (
    <li>
      <button
        type="button"
        aria-current={selected ? "true" : undefined}
        data-testid="folio-row"
        data-key={item.key}
        data-type={item.type}
        onClick={onSelect}
        className={cn(
          "flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-left transition-colors",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          selected ? "bg-secondary" : "hover:bg-card",
        )}
      >
        {look.icon}
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span
            className={cn(
              "line-clamp-2 text-body font-medium",
              selected ? "text-foreground-strong" : look.quiet ? "text-foreground-secondary" : "text-foreground",
            )}
          >
            {look.title}
          </span>
          {look.meta && <span className="truncate text-meta text-muted-foreground">{look.meta}</span>}
          {look.who}
        </span>
      </button>
    </li>
  );
}

const GROUP_LABEL: Record<InboxGroup, string> = {
  research: "folio.research.title",
  needs: "folio.inbox.needs",
  next: "folio.inbox.next",
  work: "folio.building.title",
  past: "folio.chronicle.title",
  learned: "folio.inbox.learned",
};

export function InboxList({
  list,
  project,
  selected,
  onSelect,
  onIdea,
  actions,
  locale,
  titles,
  learned,
}: {
  list: Inbox;
  project: FolioProject;
  selected: string | null;
  onSelect: (key: string) => void;
  onIdea: () => void;
  actions: FolioActions;
  locale: string;
  titles: ReadonlyMap<string, string>;
  learned: Learned;
}) {
  const t = useT();
  const look = useRowLook(locale, titles, learned);
  const [allPast, setAllPast] = useState(false);
  const [asked, setAsked] = useState(false);
  const scoutKey = `scout:${project.key}`;
  const scoutError = actions.error(scoutKey);
  // Nothing at all in the project yet (only what was learned): say when the first proposals come.
  const fresh = list.groups.every((group) => group.id === "learned" || group.items.length === 0);

  return (
    <nav aria-label={fill(t("folio.inbox.label"), { project: project.name })} className="flex flex-col gap-5 py-4" data-testid="folio-inbox">
      <div className="flex flex-col gap-2 px-1">
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="secondary" data-testid="folio-idea-open" onClick={onIdea}>
            <Plus aria-hidden="true" />
            {t("folio.idea.open")}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={actions.busy(scoutKey)}
            data-testid="folio-scout"
            onClick={() => void actions.run(scoutKey, () => folioApi.scout(project.key)).then((done) => setAsked(done))}
          >
            <Search aria-hidden="true" />
            {t("folio.scout.button")}
          </Button>
        </div>
        {scoutError ? (
          <ErrorLine>{scoutError}</ErrorLine>
        ) : (
          asked && (
            <p role="status" className="text-meta text-muted-foreground" data-testid="folio-scout-sent">
              {t("folio.scout.sent")}
            </p>
          )
        )}
      </div>

      {list.groups.map((group) => {
        if (group.items.length === 0 && group.id !== "needs") return null;
        const items = group.id === "past" && !allPast ? group.items.slice(0, PAST_HEAD) : group.items;
        return (
          <section key={group.id} aria-labelledby={`folio-group-${group.id}`} data-testid={`folio-group-${group.id}`}>
            <h3 id={`folio-group-${group.id}`} className="flex items-center gap-1 px-3 pb-1 text-meta font-semibold text-muted-foreground">
              {t(GROUP_LABEL[group.id])}
              {group.id !== "learned" && group.items.length > 0 && <Count n={group.items.length} strong={group.id === "needs"} />}
            </h3>
            {group.items.length === 0 ? (
              fresh ? (
                <p className="px-3 py-1 text-body text-muted-foreground" data-testid="folio-proposals-empty">
                  {t(project.blocked ? "folio.proposals.empty_blocked" : "folio.proposals.empty")}
                </p>
              ) : (
                <p className="px-3 py-1 text-body text-muted-foreground" data-testid="folio-needs-empty">
                  {t("folio.inbox.needs_empty")}
                </p>
              )
            ) : (
              <ul className="flex flex-col gap-0.5">
                {items.map((item) => (
                  <Row key={item.key} item={item} look={look(item)} selected={item.key === selected} onSelect={() => onSelect(item.key)} />
                ))}
              </ul>
            )}
            {group.id === "past" && !allPast && group.items.length > PAST_HEAD && (
              <TextLink onClick={() => setAllPast(true)} data-testid="folio-past-more" className="mx-3 mt-1">
                {fill(t("folio.chronicle.more"), { n: group.items.length - PAST_HEAD })}
              </TextLink>
            )}
          </section>
        );
      })}
    </nav>
  );
}
