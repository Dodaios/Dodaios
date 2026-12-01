/**
 * Folio: the page the person steers the build loop from. The assistant reads
 * their local coding projects, proposes work, starts a coding agent in the
 * project, looks after it until the work is done, and ends with a pull request
 * or a merge. The person is not a programmer; they decide by reading this page.
 *
 * One sheet of parchment on the app's dark desk (`folio/folio.css`, everything
 * scoped under `.folio`). On the first visit the sheet asks which projects to
 * look after. After that it holds one folio per project that is switched on:
 * the mode as three wax-seal ribbons, the level with the counts behind it,
 * then what waits for review, the proposals, what is in work, the chronicle,
 * and the checks and lessons.
 *
 * Data: `GET /api/folio`. Live through `FolioChanged` (hooks/useWebSocket.ts)
 * and a 30-second read while the page is on screen. It never interrupts: an
 * action answers beside its own control, never in a toast.
 */
import { useState } from "react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { useFolio, useFolioActions, type FolioActions } from "@/hooks/useFolio";
import { FolioApiError, folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";
import { relativeTime } from "@/views/selfBuild/shared";
import { QuillMark } from "./folio/ink";
import { ProjectChoice, ReadingProjects } from "./folio/ProjectChoice";
import { ProjectHead } from "./folio/ProjectHead";
import { ProposalsSection } from "./folio/Proposals";
import { ChecksAndLessons, Chronicle } from "./folio/Records";
import { RunForReview, RunInWork } from "./folio/Runs";
import { projectPage, waitingFor } from "./folio/words";
import "./folio/folio.css";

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
    <div className="folio" data-testid="folio-view">
      <div className="folio-sheet">
        {!ready || query.isPending ? (
          <SheetSkeleton label={ready ? t("folio.loading") : undefined} />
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
            <Folios data={data} actions={actions} picked={picked} onPick={setPicked} onProjects={() => setChoosing(true)} />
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
  /** The project list is on the sheet: only the title, no controls. */
  bare?: boolean;
  onProjects?: () => void;
}) {
  const t = useT();
  const locale = useRunLocale();
  const pauseError = actions.error("pause");
  const { status } = data;
  return (
    <header className="folio-masthead">
      <div className="folio-masthead__title">
        <QuillMark />
        <div>
          <h1 className="folio-script folio-title">{t("folio.title")}</h1>
          <p className="folio-lead">{t("folio.subtitle")}</p>
        </div>
      </div>
      {!bare && (
        <div className="folio-masthead__side">
          <div className="folio-row folio-row--end">
            <button type="button" data-testid="folio-projects-open" onClick={onProjects} className="folio-ink-button">
              {t("folio.projects.open")}
            </button>
            <button
              type="button"
              disabled={actions.busy("pause")}
              aria-pressed={data.paused}
              data-testid={data.paused ? "folio-resume" : "folio-pause"}
              onClick={() => void actions.run("pause", () => folioApi.pause(!data.paused))}
              className={data.paused ? "folio-wax-button" : "folio-ink-button"}
            >
              {t(data.paused ? "folio.pause.resume" : "folio.pause.stop")}
            </button>
          </div>
          {pauseError && (
            <p role="alert" className="folio-error folio-error--right">
              {pauseError}
            </p>
          )}
        </div>
      )}
      {!bare && (
        <p className="folio-status" data-testid="folio-status" data-paused={data.paused ? "true" : "false"}>
          <span className="folio-status__dot" aria-hidden="true" />
          <span>
            {data.paused ? (
              <strong>{t("folio.pause.banner")}</strong>
            ) : status.at_ms ? (
              fill(t("folio.status.last"), { when: relativeTime(status.at_ms, locale) })
            ) : (
              t("folio.status.never")
            )}
            {status.note && <> {status.note}</>}
            {status.running && <> {fill(t("folio.status.running"), { what: status.running })}</>}
            {status.seat && <span className="folio-quiet"> {fill(t("folio.status.seat"), { seat: status.seat })}</span>}
          </span>
        </p>
      )}
    </header>
  );
}

// ------------------------------------------------------------------ folios

function Folios({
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
      <section className="folio-none" data-testid="folio-none">
        <h2 className="folio-script folio-section__title">{t("folio.none.title")}</h2>
        <p className="folio-lead">{t("folio.none.body")}</p>
        <button type="button" onClick={onProjects} className="folio-wax-button">
          {t("folio.projects.open")}
        </button>
      </section>
    );
  }
  // The folio the person picked; before that, the one where the most waits for them.
  const current =
    enabled.find((project) => project.key === picked) ??
    [...enabled].sort((a, b) => waitingFor(data, b.key) - waitingFor(data, a.key))[0];

  return (
    <>
      <nav className="folio-spine" aria-label={t("folio.spine.label")}>
        <div role="tablist" className="folio-spine__tabs">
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
                className="folio-spine__tab"
              >
                <span className="folio-spine__name">{project.name}</span>
                {waiting > 0 && (
                  <span
                    className="folio-spine__count"
                    data-testid="folio-tab-waiting"
                    title={fill(t("folio.spine.waiting"), { n: waiting })}
                    aria-label={fill(t("folio.spine.waiting"), { n: waiting })}
                  >
                    {waiting}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </nav>
      <ProjectFolio key={current.key} data={data} project={current} actions={actions} />
    </>
  );
}

function ProjectFolio({ data, project, actions }: { data: FolioOverview; project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const locale = useRunLocale();
  const page = projectPage(data, project);
  const titleOf = (id: string) => page.titles.get(id) ?? "";
  return (
    <div role="tabpanel" className="folio-project" data-testid="folio-project" data-project={project.key}>
      <ProjectHead project={project} actions={actions} />

      <section className="folio-section" data-testid="folio-review" aria-labelledby="folio-review-title">
        <div className="folio-section__head">
          <h3 id="folio-review-title" className="folio-script folio-section__title">
            {t("folio.review.title")}
            {page.review.length > 0 && <span className="folio-section__count">{page.review.length}</span>}
          </h3>
        </div>
        {page.review.length === 0 ? (
          <p className="folio-empty" data-testid="folio-review-empty">
            {t(project.mode === 1 ? "folio.review.empty_mode1" : project.mode === 3 ? "folio.review.empty_mode3" : "folio.review.empty")}
          </p>
        ) : (
          <ul className="folio-runs">
            {page.review.map((run) => (
              <RunForReview key={run.id} run={run} title={titleOf(run.proposal)} actions={actions} locale={locale} />
            ))}
          </ul>
        )}
      </section>

      <ProposalsSection project={project} proposals={page.proposals} actions={actions} locale={locale} />

      <section className="folio-section" data-testid="folio-building" aria-labelledby="folio-building-title">
        <div className="folio-section__head">
          <h3 id="folio-building-title" className="folio-script folio-section__title">
            {t("folio.building.title")}
            {page.building.length > 0 && <span className="folio-section__count">{page.building.length}</span>}
          </h3>
        </div>
        {page.building.length === 0 ? (
          <p className="folio-empty" data-testid="folio-building-empty">
            {t(data.paused ? "folio.building.empty_paused" : "folio.building.empty")}
          </p>
        ) : (
          <ul className="folio-runs">
            {page.building.map((run) => (
              <RunInWork key={run.id} run={run} title={titleOf(run.proposal)} actions={actions} locale={locale} />
            ))}
          </ul>
        )}
      </section>

      <Chronicle runs={page.settled} dropped={page.dropped} titles={page.titles} locale={locale} />

      <ChecksAndLessons
        checks={data.checks.filter((check) => check.project === project.key)}
        lessons={data.lessons.filter((lesson) => lesson.project === project.key)}
        locale={locale}
      />
    </div>
  );
}

// ------------------------------------------------------------------ states

function Notice({ text, retry }: { text: string; retry?: { label: string; busy: boolean; onClick: () => void } }) {
  return (
    <div role="alert" className="folio-notice" data-testid="folio-error">
      <p>{text}</p>
      {retry && (
        <button type="button" disabled={retry.busy} onClick={retry.onClick} className="folio-ink-button">
          {retry.label}
        </button>
      )}
    </div>
  );
}

/** The sheet before its words arrive: ruled lines where the writing will be. */
function SheetSkeleton({ label }: { label?: string }) {
  return (
    <div role="status" aria-label={label} className="folio-skeleton" data-testid="folio-skeleton">
      <span style={{ width: "34%" }} className="folio-skeleton__head" />
      <span style={{ width: "62%" }} />
      <span style={{ width: "88%" }} />
      <span style={{ width: "74%" }} />
      <span style={{ width: "81%" }} />
      <span style={{ width: "46%" }} />
    </div>
  );
}

export default FolioView;
