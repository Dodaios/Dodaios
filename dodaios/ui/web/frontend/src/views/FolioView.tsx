/**
 * Folio: the page the person steers the build loop from. The assistant reads
 * their local coding projects, proposes work, starts a coding agent in the
 * project, looks after it until the work is done, and ends with a pull request
 * or a merge. The person is not a programmer; they decide by reading this page.
 *
 * The page fills its view and is built from the app's own parts (header,
 * cards, buttons, switches, badges) and tokens, so it reads like every other
 * page in both themes. On the first visit it asks which projects to look
 * after. After that it holds one tab per project that is switched on. A
 * project's page has the work on the left (what waits for review, the
 * proposals, what is in work, the goals the assistant set itself, the
 * history, what it knows about its own work, the checks and lessons) and the
 * project's own panel on the right (how far the assistant may go, and the
 * level). In a narrow view the panel stands above the work.
 *
 * The layout answers to the width of the view, not of the window (container
 * queries), because the page can be one tile among several.
 *
 * Data: `GET /api/folio`. Live through `FolioChanged` (hooks/useWebSocket.ts)
 * and a 30-second read while the page is on screen. It never interrupts: an
 * action answers beside its own control, never in a toast.
 */
import { useState } from "react";
import { Pause, Play } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { FolioIcon } from "@/components/icons/sectionIcons";
import { PageHeader } from "@/components/layout/PageHeader";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { useFolio, useFolioActions, type FolioActions } from "@/hooks/useFolio";
import { FolioApiError, folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { GoalsSection, KnowledgeSection } from "./folio/Learning";
import { ProjectChoice, ReadingProjects } from "./folio/ProjectChoice";
import { ProjectHead } from "./folio/ProjectHead";
import { ProposalsSection } from "./folio/Proposals";
import { ChecksAndLessons, Chronicle } from "./folio/Records";
import { RunForReview, RunInWork } from "./folio/Runs";
import { CARD, Count, Empty, ErrorLine, Section } from "./folio/parts";
import { projectPage, waitingFor } from "./folio/words";

export function FolioView() {
  const ready = useLocaleChunk("folio");
  const t = useT();
  const query = useFolio();
  const actions = useFolioActions();
  const [picked, setPicked] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);

  const data = query.data;
  const missing = query.error instanceof FolioApiError && (query.error.status === 404 || query.error.status === 503);

  return (
    <div className="h-full min-h-0 overflow-y-auto [container-type:inline-size]" data-testid="folio-view">
      <div className="flex min-h-full w-full flex-col px-8 pb-12">
        {!ready || query.isPending ? (
          <PageSkeleton label={ready ? t("folio.loading") : undefined} />
        ) : missing ? (
          <Notice text={t("folio.error.unavailable")} />
        ) : query.error || !data ? (
          <Notice
            text={fill(t("folio.error.load"), { detail: query.error?.message ?? "" })}
            retry={{ label: t("folio.error.retry"), busy: query.isFetching, onClick: () => void query.refetch() }}
          />
        ) : data.first_visit ? (
          <>
            <Masthead data={data} actions={actions} bare />
            <ProjectChoice data={data} actions={actions} first />
          </>
        ) : choosing ? (
          <>
            <Masthead data={data} actions={actions} bare />
            <ProjectChoice data={data} actions={actions} first={false} onDone={() => setChoosing(false)} />
          </>
        ) : (
          <>
            <Masthead data={data} actions={actions} onProjects={() => setChoosing(true)} />
            <Projects data={data} actions={actions} picked={picked} onPick={setPicked} onProjects={() => setChoosing(true)} />
          </>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ masthead

function Masthead({
  data,
  actions,
  bare = false,
  onProjects,
}: {
  data: FolioOverview;
  actions: FolioActions;
  /** The project list is on the page: only the title, no controls. */
  bare?: boolean;
  onProjects?: () => void;
}) {
  const t = useT();
  const locale = useRunLocale();
  const pauseError = actions.error("pause");
  const { status } = data;
  return (
    <div className="flex shrink-0 flex-col gap-3 pb-5">
      <PageHeader
        className="pb-0"
        icon={<FolioIcon />}
        title={t("folio.title")}
        description={t("folio.subtitle")}
        actions={
          bare ? undefined : (
            <>
              <Button type="button" variant="outline" data-testid="folio-projects-open" onClick={onProjects}>
                {t("folio.projects.open")}
              </Button>
              <Button
                type="button"
                variant={data.paused ? "default" : "outline"}
                disabled={actions.busy("pause")}
                aria-pressed={data.paused}
                data-testid={data.paused ? "folio-resume" : "folio-pause"}
                onClick={() => void actions.run("pause", () => folioApi.pause(!data.paused))}
              >
                {data.paused ? <Play aria-hidden="true" /> : <Pause aria-hidden="true" />}
                {t(data.paused ? "folio.pause.resume" : "folio.pause.stop")}
              </Button>
            </>
          )
        }
      />
      {!bare && pauseError && <ErrorLine className="text-right">{pauseError}</ErrorLine>}
      {!bare && (
        <p
          className="flex items-start gap-2 text-sm text-muted-foreground"
          data-testid="folio-status"
          data-paused={data.paused ? "true" : "false"}
        >
          <span
            aria-hidden="true"
            className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", data.paused ? "bg-warning" : "bg-success")}
          />
          <span>
            {data.paused ? (
              <strong className="font-medium text-foreground">{t("folio.pause.banner")}</strong>
            ) : status.at_ms ? (
              fill(t("folio.status.last"), { when: relativeTime(status.at_ms, locale) })
            ) : (
              t("folio.status.never")
            )}
            {status.note && <> {status.note}</>}
            {status.running && <> {fill(t("folio.status.running"), { what: status.running })}</>}
            {status.seat && <> {fill(t("folio.status.seat"), { seat: status.seat })}</>}
          </span>
        </p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ projects

function Projects({
  data,
  actions,
  picked,
  onPick,
  onProjects,
}: {
  data: FolioOverview;
  actions: FolioActions;
  picked: string | null;
  onPick: (key: string) => void;
  onProjects: () => void;
}) {
  const t = useT();
  const enabled = data.projects.filter((project) => project.enabled);
  if (enabled.length === 0 && data.syncing && data.projects.length === 0) return <ReadingProjects />;
  if (enabled.length === 0) {
    return (
      <section className={cn(CARD, "flex flex-col items-start gap-3 p-5")} data-testid="folio-none">
        <div>
          <h2 className="text-lg font-semibold text-foreground-strong">{t("folio.none.title")}</h2>
          <p className="mt-1 text-base text-muted-foreground">{t("folio.none.body")}</p>
        </div>
        <Button type="button" onClick={onProjects}>
          {t("folio.projects.open")}
        </Button>
      </section>
    );
  }
  // The project the person picked; before that, the one where the most waits for them.
  const current =
    enabled.find((project) => project.key === picked) ??
    [...enabled].sort((a, b) => waitingFor(data, b.key) - waitingFor(data, a.key))[0];

  return (
    <>
      <nav aria-label={t("folio.spine.label")}>
        <div role="tablist" className="flex flex-wrap items-center gap-x-6 border-b border-border">
          {enabled.map((project) => {
            const waiting = waitingFor(data, project.key);
            const on = project.key === current.key;
            return (
              <button
                key={project.key}
                type="button"
                role="tab"
                aria-selected={on}
                data-testid="folio-tab"
                data-project={project.key}
                onClick={() => onPick(project.key)}
                className={cn(
                  "relative -mb-px flex h-10 items-center gap-2 border-b-2 text-base font-medium transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                  on ? "border-accent text-foreground-strong" : "border-transparent text-muted-foreground hover:text-foreground",
                )}
              >
                <span>{project.name}</span>
                {waiting > 0 && (
                  <Count
                    n={waiting}
                    strong
                    data-testid="folio-tab-waiting"
                    title={fill(t("folio.spine.waiting"), { n: waiting })}
                    aria-label={fill(t("folio.spine.waiting"), { n: waiting })}
                  />
                )}
              </button>
            );
          })}
        </div>
      </nav>
      <ProjectPage key={current.key} data={data} project={current} actions={actions} />
    </>
  );
}

/** Where the page scrolls when a tile of the overview is pressed. */
function showSection(id: string) {
  document.getElementById(id)?.scrollIntoView?.({ behavior: "smooth", block: "start" });
}

/** The project at a glance: how much stands in each part of the page. A tile leads to its part. */
function Overview({ tiles }: { tiles: { id: string; label: string; n: number; calls?: boolean }[] }) {
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border [@container_(min-width:640px)]:grid-cols-4">
      {tiles.map((tile) => (
        <button
          key={tile.id}
          type="button"
          onClick={() => showSection(tile.id)}
          className={cn(
            "flex flex-col gap-0.5 bg-card px-5 py-4 text-left transition-colors hover:bg-secondary",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          )}
        >
          <span
            className={cn(
              "text-xl font-semibold tabular-nums",
              tile.n === 0 ? "text-foreground-faint" : tile.calls ? "text-accent" : "text-foreground-strong",
            )}
          >
            {tile.n}
          </span>
          <span className="text-sm text-muted-foreground">{tile.label}</span>
        </button>
      ))}
    </div>
  );
}

function ProjectPage({ data, project, actions }: { data: FolioOverview; project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const locale = useRunLocale();
  const page = projectPage(data, project);
  const titleOf = (id: string) => page.titles.get(id) ?? "";
  return (
    <div
      role="tabpanel"
      className="grid gap-6 pt-6 [@container_(min-width:1080px)]:grid-cols-[minmax(0,1fr)_340px] [@container_(min-width:1080px)]:items-start"
      data-testid="folio-project"
      data-project={project.key}
    >
      <aside className="[@container_(min-width:1080px)]:sticky [@container_(min-width:1080px)]:top-6 [@container_(min-width:1080px)]:order-2">
        <ProjectHead project={project} actions={actions} />
      </aside>

      <div className="flex min-w-0 flex-col gap-8">
        <Overview
          tiles={[
            { id: "folio-review-title", label: t("folio.review.title"), n: page.review.length, calls: true },
            { id: "folio-proposals-title", label: t("folio.proposals.title"), n: page.proposals.length },
            { id: "folio-building-title", label: t("folio.building.title"), n: page.building.length },
            { id: "folio-chronicle-title", label: t("folio.chronicle.title"), n: page.settled.length + page.dropped.length },
          ]}
        />

        <Section id="folio-review-title" testid="folio-review" title={t("folio.review.title")} count={page.review.length}>
          {page.review.length === 0 ? (
            <Empty data-testid="folio-review-empty">
              {t(project.mode === 1 ? "folio.review.empty_mode1" : project.mode === 3 ? "folio.review.empty_mode3" : "folio.review.empty")}
            </Empty>
          ) : (
            <ul className="flex flex-col gap-3">
              {page.review.map((run) => (
                <RunForReview key={run.id} run={run} title={titleOf(run.proposal)} actions={actions} locale={locale} />
              ))}
            </ul>
          )}
        </Section>

        <ProposalsSection project={project} proposals={page.proposals} actions={actions} locale={locale} />

        <Section id="folio-building-title" testid="folio-building" title={t("folio.building.title")} count={page.building.length}>
          {page.building.length === 0 ? (
            <Empty data-testid="folio-building-empty">
              {t(data.paused ? "folio.building.empty_paused" : "folio.building.empty")}
            </Empty>
          ) : (
            <ul className="flex flex-col gap-3">
              {page.building.map((run) => (
                <RunInWork key={run.id} run={run} title={titleOf(run.proposal)} actions={actions} locale={locale} />
              ))}
            </ul>
          )}
        </Section>

        <GoalsSection goals={page.goals} locale={locale} />

        <Chronicle runs={page.settled} dropped={page.dropped} titles={page.titles} locale={locale} />

        <KnowledgeSection record={page.record} locale={locale} />

        <ChecksAndLessons
          checks={data.checks.filter((check) => check.project === project.key)}
          lessons={data.lessons.filter((lesson) => lesson.project === project.key)}
          locale={locale}
        />
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ states

function Notice({ text, retry }: { text: string; retry?: { label: string; busy: boolean; onClick: () => void } }) {
  return (
    <div role="alert" className={cn(CARD, "mt-6 flex flex-col items-start gap-3 p-5")} data-testid="folio-error">
      <p className="text-base text-foreground">{text}</p>
      {retry && (
        <Button type="button" variant="outline" disabled={retry.busy} onClick={retry.onClick}>
          {retry.label}
        </Button>
      )}
    </div>
  );
}

/** The page before its words arrive: quiet blocks where the header and the cards will be. */
function PageSkeleton({ label }: { label?: string }) {
  const block = "rounded-md bg-secondary motion-safe:animate-pulse";
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-4 pt-6" data-testid="folio-skeleton">
      <span className={cn(block, "h-7 w-40")} />
      <span className={cn(block, "h-4 w-[min(32rem,80%)]")} />
      <span className={cn(block, "mt-4 h-20 w-full")} />
      <span className={cn(block, "h-40 w-full")} />
      <span className={cn(block, "h-40 w-full")} />
    </div>
  );
}

export default FolioView;
