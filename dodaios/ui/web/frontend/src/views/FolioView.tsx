/**
 * Folio: the page the person steers the build loop from. The assistant reads
 * their local coding projects, proposes work, starts a coding agent in the
 * project, looks after it until the work is done, and ends with a pull request
 * or a merge. The person is not a programmer; they decide by reading this page.
 *
 * It reads like an inbox. On the first visit the page asks which projects to
 * look after. After that it holds one tab per project that is switched on, a
 * line with the project's mode and level, and below it a list and a reading
 * pane: the list on the left names every piece of work in one line each,
 * grouped by what the person does with it (needs you, up next, in work,
 * history, learned: the goals it set itself, what it knows about its own work,
 * its checks and lessons); the pane on the right shows the one that is picked, at
 * reading size, with its decision right under the title. In a narrow view the
 * list fills the view and the pane opens over it with a way back.
 *
 * Data: `GET /api/folio`. Live through `FolioChanged` (hooks/useWebSocket.ts)
 * and a 30-second read while the page is on screen. It never interrupts: an
 * action answers beside its own control, never in a toast.
 */
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Pause, Play } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { FolioIcon } from "@/components/icons/sectionIcons";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { useFolio, useFolioActions, type FolioActions } from "@/hooks/useFolio";
import { FolioApiError, folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { InboxList, type Learned } from "./folio/Inbox";
import { CharterPage } from "./folio/Charter";
import { ResearchDetail } from "./folio/Research";
import { GoalsDetail, KnowledgeDetail } from "./folio/Learning";
import { ProjectChoice, ReadingProjects } from "./folio/ProjectChoice";
import { Blocked, ProjectHead } from "./folio/ProjectHead";
import { OwnIdea, ProposalDetail } from "./folio/Proposals";
import { LearnedDetail, PastDetail } from "./folio/Records";
import { ReviewDetail, WorkDetail } from "./folio/Runs";
import { Count, ErrorLine, TextLink } from "./folio/parts";
import { inbox, projectPage, waitingFor, type InboxItem } from "./folio/words";

/** Below this width the list and the pane take turns instead of standing side by side. */
const SPLIT_MIN = 860;

export function FolioView() {
  const ready = useLocaleChunk("folio");
  const t = useT();
  const query = useFolio();
  const actions = useFolioActions();
  const [picked, setPicked] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);

  const data = query.data;
  const missing = query.error instanceof FolioApiError && (query.error.status === 404 || query.error.status === 503);
  const choice = data && (data.first_visit || choosing);

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="folio-view">
      {!ready || query.isPending ? (
        <PageSkeleton label={ready ? t("folio.loading") : undefined} />
      ) : missing ? (
        <Notice text={t("folio.error.unavailable")} />
      ) : query.error || !data ? (
        <Notice
          text={fill(t("folio.error.load"), { detail: query.error?.message ?? "" })}
          retry={{ label: t("folio.error.retry"), busy: query.isFetching, onClick: () => void query.refetch() }}
        />
      ) : choice ? (
        <div className="min-h-0 flex-1 overflow-y-auto px-8 pb-12">
          <Masthead data={data} actions={actions} bare />
          <ProjectChoice data={data} actions={actions} first={data.first_visit} onDone={() => setChoosing(false)} />
        </div>
      ) : (
        <>
          <div className="shrink-0 px-8">
            <Masthead data={data} actions={actions} onProjects={() => setChoosing(true)} />
          </div>
          <Projects data={data} actions={actions} picked={picked} onPick={setPicked} onProjects={() => setChoosing(true)} />
        </>
      )}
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
  // What Folio did last, in full: the tooltip of the status, and read out to screen readers.
  const detail = [
    data.paused
      ? t("folio.pause.banner")
      : status.at_ms
        ? fill(t("folio.status.last"), { when: relativeTime(status.at_ms, locale) })
        : t("folio.status.never"),
    status.note,
    status.running && fill(t("folio.status.running"), { what: status.running }),
    status.seat && fill(t("folio.status.seat"), { seat: status.seat }),
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <header className="flex flex-col gap-2 pb-5 pt-6" data-testid="section-header">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <span aria-hidden="true" className="flex h-9 w-9 items-center justify-center rounded-lg bg-secondary text-foreground [&>svg]:h-5 [&>svg]:w-5">
          <FolioIcon />
        </span>
        <h1 className="text-page font-semibold text-foreground-strong">{t("folio.title")}</h1>
        {!bare && (
          <p
            className={cn(
              "inline-flex items-center gap-2 rounded-full px-3 py-1 text-body font-medium",
              data.paused ? "bg-warning/[0.12] text-warning" : "bg-success/[0.12] text-success",
            )}
            title={detail}
            data-testid="folio-status"
            data-paused={data.paused ? "true" : "false"}
          >
            <span aria-hidden="true" className={cn("h-2 w-2 rounded-full", data.paused ? "bg-warning" : "bg-success motion-safe:animate-pulse")} />
            {t(data.paused ? "folio.visual.paused" : "folio.visual.watching")}
            <span className="sr-only">{detail}</span>
          </p>
        )}
        {!bare && (
          <div className="ml-auto flex items-center gap-2">
            <Button type="button" variant="ghost" data-testid="folio-projects-open" onClick={onProjects}>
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
          </div>
        )}
      </div>
      {bare && <p className="text-reading text-muted-foreground">{t("folio.subtitle")}</p>}
      {!bare && pauseError && <ErrorLine className="text-right">{pauseError}</ErrorLine>}
    </header>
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
  // The project whose charter is open in place of its list and reading pane.
  const [charter, setCharter] = useState<string | null>(null);
  const enabled = data.projects.filter((project) => project.enabled);
  if (enabled.length === 0 && data.syncing && data.projects.length === 0) {
    return (
      <div className="px-8">
        <ReadingProjects />
      </div>
    );
  }
  if (enabled.length === 0) {
    return (
      <section className="flex flex-col items-start gap-3 px-8 py-6" data-testid="folio-none">
        <h2 className="text-title font-semibold text-foreground-strong">{t("folio.none.title")}</h2>
        <p className="text-reading text-muted-foreground">{t("folio.none.body")}</p>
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
      <nav aria-label={t("folio.spine.label")} className="flex shrink-0 flex-wrap items-end justify-between gap-x-6 gap-y-2 border-b border-border px-8 pb-2">
        <div role="tablist" className="-mb-2 flex flex-wrap items-center gap-x-6">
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
                  "relative -mb-px flex h-10 items-center gap-2 border-b-2 text-body font-medium transition-colors",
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
        <ProjectHead
          project={current}
          actions={actions}
          charterOpen={charter === current.key}
          onCharter={() => setCharter(charter === current.key ? null : current.key)}
        />
      </nav>
      {current.blocked && (
        <div className="shrink-0 px-8 pt-3">
          <Blocked data-testid="folio-blocked" title={t("folio.blocked.title")} reason={current.blocked} />
        </div>
      )}
      {charter === current.key ? (
        <CharterPage key={current.key} project={current} actions={actions} onBack={() => setCharter(null)} />
      ) : (
        <ProjectPage key={current.key} data={data} project={current} actions={actions} />
      )}
    </>
  );
}

/** The width of an element, followed as it changes; 0 until it is measured (and in tests). */
function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function ProjectPage({ data, project, actions }: { data: FolioOverview; project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const locale = useRunLocale();
  const page = projectPage(data, project);
  const list = inbox(page);
  const learned: Learned = {
    checks: data.checks.filter((check) => check.project === project.key),
    lessons: data.lessons.filter((lesson) => lesson.project === project.key),
    goals: page.goals,
    record: page.record,
  };
  const [ref, width] = useWidth();
  // An unmeasured view counts as wide, so the first entry is open from the start.
  const narrow = width > 0 && width < SPLIT_MIN;
  const [selected, setSelected] = useState<string | null>(null);
  // In a narrow view the pane only opens when the person picks something.
  const [open, setOpen] = useState(false);
  const paneRef = useRef<HTMLDivElement>(null);

  // A picked entry that left the list (approved, merged, discarded) gives way to the first one.
  const current: InboxItem | "idea" | null =
    selected === "idea" ? "idea" : (list.all.find((item) => item.key === selected) ?? list.all[0] ?? null);
  const currentKey = current === "idea" ? "idea" : (current?.key ?? null);

  const pick = (key: string) => {
    setSelected(key);
    setOpen(true);
    paneRef.current?.scrollTo?.({ top: 0 });
  };

  // The settled runs the page holds: a mark on the competence map opens one of them.
  const pastRuns = new Map(page.settled.map((run) => [run.id, page.titles.get(run.proposal) || run.branch]));
  const openRun = (id: string) => pick(`past:run:${id}`);

  const showList = !narrow || !open;
  const showPane = !narrow || open;

  return (
    <div className="flex min-h-0 flex-1 flex-col" role="tabpanel" data-testid="folio-project" data-project={project.key}>
      <div
        ref={ref}
        className={cn("grid min-h-0 flex-1", narrow ? "grid-cols-1" : "grid-cols-[minmax(300px,380px)_minmax(0,1fr)]")}
        data-layout={narrow ? "narrow" : "split"}
      >
        {showList && (
          <div className={cn("min-h-0 overflow-y-auto px-5", !narrow && "border-r border-border")}>
            {data.research_wait && !data.paused && (
              <p className="px-3 pt-3 text-meta text-muted-foreground">{t(`folio.research.${data.research_wait}`)}</p>
            )}
            <InboxList
              list={list}
              project={project}
              selected={narrow ? null : currentKey}
              onSelect={pick}
              onIdea={() => pick("idea")}
              actions={actions}
              locale={locale}
              titles={page.titles}
              learned={learned}
            />
          </div>
        )}
        {showPane && (
          <div ref={paneRef} className="min-h-0 overflow-y-auto" data-testid="folio-pane">
            {narrow && (
              <div className="px-8 pt-4">
                <TextLink onClick={() => setOpen(false)} data-testid="folio-back">
                  <ArrowLeft aria-hidden="true" />
                  {t("folio.inbox.back")}
                </TextLink>
              </div>
            )}
            {current === "idea" ? (
              <OwnIdea
                project={project}
                actions={actions}
                onClose={() => {
                  setSelected(null);
                  setOpen(false);
                }}
              />
            ) : current ? (
              <Detail item={current} project={project} actions={actions} locale={locale} titles={page.titles} learned={learned} seat={data.status.seat} pastRuns={pastRuns} onOpenRun={openRun} />
            ) : (
              <p className="px-8 py-6 text-reading text-muted-foreground">{t("folio.inbox.select")}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Detail({
  item,
  project,
  actions,
  locale,
  titles,
  learned,
  seat,
  pastRuns,
  onOpenRun,
}: {
  item: InboxItem;
  project: FolioProject;
  actions: FolioActions;
  locale: string;
  titles: ReadonlyMap<string, string>;
  learned: Learned;
  /** The coding agent Folio would start now, as the status names it. */
  seat: string;
  /** The settled runs the list holds, by id, with the title of their work. */
  pastRuns: ReadonlyMap<string, string>;
  onOpenRun: (id: string) => void;
}) {
  switch (item.type) {
    case "research":
      return <ResearchDetail item={item.investigation} repo={project.repo} />;
    case "review":
      return <ReviewDetail key={item.key} run={item.run} title={titles.get(item.run.proposal) ?? ""} actions={actions} locale={locale} />;
    case "work":
      return <WorkDetail key={item.key} run={item.run} title={titles.get(item.run.proposal) ?? ""} actions={actions} locale={locale} />;
    case "proposal":
      return <ProposalDetail key={item.key} proposal={item.proposal} project={project} actions={actions} locale={locale} agent={seat} />;
    case "past":
      return <PastDetail key={item.key} run={item.run} proposal={item.proposal} titles={titles} locale={locale} />;
    case "goals":
      return <GoalsDetail goals={learned.goals} locale={locale} />;
    case "record":
      return <KnowledgeDetail record={learned.record} locale={locale} runs={pastRuns} onOpenRun={onOpenRun} />;
    case "learned":
      return <LearnedDetail checks={learned.checks} lessons={learned.lessons} locale={locale} />;
  }
}

// ------------------------------------------------------------------ states

function Notice({ text, retry }: { text: string; retry?: { label: string; busy: boolean; onClick: () => void } }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-3 px-8 py-8" data-testid="folio-error">
      <p className="text-reading text-foreground">{text}</p>
      {retry && (
        <Button type="button" variant="outline" disabled={retry.busy} onClick={retry.onClick}>
          {retry.label}
        </Button>
      )}
    </div>
  );
}

/** The page before its words arrive: quiet bars where the header, the list and the pane will be. */
function PageSkeleton({ label }: { label?: string }) {
  const bar = "rounded-md bg-secondary motion-safe:animate-pulse";
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-4 px-8 pt-6" data-testid="folio-skeleton">
      <span className={cn(bar, "h-7 w-40")} />
      <span className={cn(bar, "h-4 w-[min(32rem,80%)]")} />
      <div className="mt-6 grid grid-cols-[340px_1fr] gap-8">
        <div className="flex flex-col gap-3">
          {[0, 1, 2, 3, 4].map((row) => (
            <span key={row} className={cn(bar, "h-10")} />
          ))}
        </div>
        <div className="flex flex-col gap-3">
          <span className={cn(bar, "h-7 w-2/3")} />
          <span className={cn(bar, "h-24")} />
          <span className={cn(bar, "h-24")} />
        </div>
      </div>
    </div>
  );
}

export default FolioView;
