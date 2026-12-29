/**
 * Folio: the page the person steers the build loop from. The assistant reads
 * their local coding projects, proposes work, starts a coding agent in the
 * project, looks after it until the work is done, and ends with a pull request
 * or a merge. The person is not a programmer; they decide by reading this page.
 *
 * It reads like a plain list. On the first visit the page asks which projects
 * to look after. After that it holds one tab per project that is switched on,
 * a line with the project's mode and level, and below it one calm column: a
 * field for an idea, a row of small buttons to pick a kind of work, and the
 * sections of the list (needs you, pull requests in work, ideas, history,
 * learned), every piece of work one row. A click on a row opens that row's own
 * detail over the list, with a way back, and its decision (approve, stop, ...)
 * and the link to the thread right under the title.
 *
 * Data: `GET /api/folio`. Live through `FolioChanged` (hooks/useWebSocket.ts)
 * and a 30-second read while the page is on screen. It never interrupts: an
 * action answers beside its own control, never in a toast.
 */
import { useRef, useState } from "react";
import { ArrowLeft, Pause, Play } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { FolioIcon } from "@/components/icons/sectionIcons";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { useFolio, useFolioActions, type FolioActions } from "@/hooks/useFolio";
import { FolioApiError, folioApi, type FolioOverview, type FolioProject, type FolioProposal } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { IdeaField, InboxList, KindPills } from "./folio/Inbox";
import { CharterPage, useCharter } from "./folio/Charter";
import { BetDetail, RefusedDetail, betItem, betRows, useBets, withBets } from "./folio/Bets";
import { CellDetail } from "./folio/CellRecord";
import { ResearchDetail } from "./folio/Research";
import { GoalDetail, SourceDetail } from "./folio/Learning";
import { ProjectChoice, ReadingProjects } from "./folio/ProjectChoice";
import { Blocked, ProjectHead } from "./folio/ProjectHead";
import { ProposalDetail } from "./folio/Proposals";
import { CheckDetail, LessonDetail, PastDetail } from "./folio/Records";
import { ReviewDetail, WorkDetail, openRunPr } from "./folio/Runs";
import { COLUMN, Count, ErrorLine, TextLink } from "./folio/parts";
import { inbox, itemOf, projectKinds, projectPage, waitingFor, type InboxItem } from "./folio/words";
import { useNavState } from "@/store/viewHistory";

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
              "inline-flex items-center gap-2 text-body",
              data.paused ? "text-foreground" : "text-muted-foreground",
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
        <ProjectPage key={current.key} data={data} project={current} actions={actions} onCharter={() => setCharter(current.key)} />
      )}
    </>
  );
}

function ProjectPage({
  data,
  project,
  actions,
  onCharter,
}: {
  data: FolioOverview;
  project: FolioProject;
  actions: FolioActions;
  /** Open the project's charter in place of its list. */
  onCharter: () => void;
}) {
  const t = useT();
  const locale = useRunLocale();
  const page = projectPage(data, project);
  // The kind of work the list is cut down to; "" shows all of it.
  const [kind, setKind] = useState("");
  const kinds = projectKinds(page);
  // Feature bets come from their own route; a backend without them leaves the list as it was.
  const bets = useBets(project.key);
  const rounds = data.opportunities ?? [];
  const betList = betRows(bets.data, useCharter(project.key).data, rounds, project.key);
  const list = withBets(inbox(page, kinds.includes(kind) ? kind : ""), betList, kinds.includes(kind) ? kind : "");
  // The row whose detail is open over the list, and the row the person last came back from.
  const [opened, setOpened] = useNavState<string | null>("folio", "folio-open", null);
  const [left, setLeft] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  // A detail whose row left the list (approved, merged, discarded) gives way to the list.
  const current = opened ? (betItem(betList, opened) ?? itemOf(page, opened)) : null;

  const show = (key: string | null) => {
    setLeft(key === null ? opened : null);
    setOpened(key);
    scroller.current?.scrollTo?.({ top: 0 });
  };
  // The settled runs the page holds, in the list or named apart from it: a cell's last runs link to them.
  const pastOnes = [...page.settled, ...page.named];
  /** A settled run by its id (one of a kind of work's last runs): its GitHub PR when it has one, else its history entry. */
  const openRun = (id: string) => {
    const run = pastOnes.find((known) => known.id === id);
    if (!run) return;
    if (openRunPr(run)) return;
    show(`past:run:${id}`);
  };
  /**
   * What a click on a row does: a run that already has a GitHub pull request
   * opens that PR directly in the IDE's Pull request tab. Proposals, local
   * branches, and runs without a PR open
   * their own detail over the list.
   */
  const open = (item: InboxItem) => {
    if (item.type === "charter") {
      onCharter();
      return;
    }
    const run = item.type === "review" || item.type === "work" || item.type === "past" ? item.run : undefined;
    if (run && openRunPr(run)) return;
    show(item.key);
  };
  /** Any run the page holds (a bet's prototype): its GitHub PR when it has one, else its own detail. */
  const openAnyRun = (id: string) => {
    const run = data.runs.find((known) => known.id === id);
    if (!run || openRunPr(run)) return;
    show(run.state === "review" ? `review:${id}` : run.state === "building" ? `work:${id}` : `past:run:${id}`);
  };
  const pastRuns = new Map(pastOnes.map((run) => [run.id, page.titles.get(run.proposal) || run.branch]));
  const proposalsById = new Map(data.proposals.map((p) => [p.id, p]));
  const wideLocalPr = current?.type === "review" && current.run.host === "local";

  return (
    <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto" role="tabpanel" data-testid="folio-project" data-project={project.key}>
      {current ? (
        <div data-testid="folio-pane">
          <div className={cn(wideLocalPr ? "mx-auto w-full max-w-[1180px] px-6" : COLUMN, "pt-5")}>
            <TextLink onClick={() => show(null)} data-testid="folio-back">
              <ArrowLeft aria-hidden="true" />
              {t("folio.inbox.back")}
            </TextLink>
          </div>
          {current.type === "bet" ? (
            <BetDetail
              key={current.key}
              bet={current.bet}
              page={bets.data}
              project={project}
              actions={actions}
              locale={locale}
              rounds={rounds}
              map={(data.capabilities ?? []).find((known) => known.project === project.key)}
              runs={data.runs}
              onOpenRun={openAnyRun}
            />
          ) : current.type === "refused" ? (
            <RefusedDetail key={current.key} candidate={current.candidate} locale={locale} />
          ) : (
            <Detail
              item={current}
              project={project}
              actions={actions}
              locale={locale}
              titles={page.titles}
              proposalsById={proposalsById}
              seat={data.status.seat}
              pastRuns={pastRuns}
              onOpenRun={openRun}
            />
          )}
        </div>
      ) : (
        <div className={cn(COLUMN, "flex flex-col gap-5 pb-12 pt-6 [container-type:inline-size]")}>
          <IdeaField project={project} actions={actions} />
          <KindPills kinds={kinds} kind={kinds.includes(kind) ? kind : ""} onKind={setKind} />
          <InboxList list={list} page={page} kind={kinds.includes(kind) ? kind : ""} locale={locale} onOpen={open} focusKey={left} />
          {/* Why research is not moving, when it is not: rare, so it stands after the list. */}
          {data.research_wait && !data.paused && <p className="px-1 text-meta text-muted-foreground">{t(`folio.research.${data.research_wait}`)}</p>}
        </div>
      )}
    </div>
  );
}

function Detail({
  item,
  project,
  actions,
  locale,
  titles,
  proposalsById,
  seat,
  pastRuns,
  onOpenRun,
}: {
  item: InboxItem;
  project: FolioProject;
  actions: FolioActions;
  locale: string;
  titles: ReadonlyMap<string, string>;
  proposalsById: ReadonlyMap<string, FolioProposal>;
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
      return (
        <ReviewDetail
          key={item.key}
          run={item.run}
          title={titles.get(item.run.proposal) ?? ""}
          proposal={proposalsById.get(item.run.proposal)}
          actions={actions}
          locale={locale}
        />
      );
    case "work":
      return <WorkDetail key={item.key} run={item.run} title={titles.get(item.run.proposal) ?? ""} actions={actions} locale={locale} />;
    case "proposal":
      return <ProposalDetail key={item.key} proposal={item.proposal} project={project} actions={actions} locale={locale} agent={seat} />;
    case "past":
      return <PastDetail key={item.key} run={item.run} proposal={item.proposal} titles={titles} locale={locale} />;
    case "goal":
      return <GoalDetail key={item.key} goal={item.goal} locale={locale} />;
    case "cell":
      return <CellDetail key={item.key} cell={item.cell} shared={item.shared} locale={locale} runs={pastRuns} onOpenRun={onOpenRun} />;
    case "source":
      return <SourceDetail key={item.key} source={item.source} locale={locale} />;
    case "check":
      return <CheckDetail key={item.key} check={item.check} />;
    case "lesson":
      return <LessonDetail key={item.key} lesson={item.lesson} locale={locale} />;
    case "bet":
    case "refused":
    case "charter":
      // A bet and a refused candidate open in their own pane (Bets.tsx); the charter's row opens the charter.
      return null;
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

/** The page before its words arrive: quiet bars where the header, the field and the rows will be. */
function PageSkeleton({ label }: { label?: string }) {
  const bar = "rounded-md bg-secondary motion-safe:animate-pulse";
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-4 px-8 pt-6" data-testid="folio-skeleton">
      <span className={cn(bar, "h-7 w-40")} />
      <div className={cn(COLUMN, "mt-6 flex flex-col gap-3")}>
        <span className={cn(bar, "h-20")} />
        {[0, 1, 2, 3].map((row) => (
          <span key={row} className={cn(bar, "h-14")} />
        ))}
      </div>
    </div>
  );
}

export default FolioView;
