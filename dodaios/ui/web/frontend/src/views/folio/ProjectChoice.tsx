/**
 * "Which projects shall I look after?": every project with a switch.
 *
 * On the first visit this is the whole sheet. Projects the assistant found
 * active are switched on already and say so, with the numbers it went by; the
 * person confirms once. Later the same list is behind the page's "Projects"
 * control, so a project can be switched on or off at any time. A project the
 * person has switched by hand offers the way back to the assistant's choice.
 *
 * The backend answers before it has read the project library (`syncing`). With
 * no project to show yet, the sheet says calmly that the projects are being
 * read; with projects on it, a small note says the list is being refreshed.
 */
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";
import { ModeRibbons, hostLine } from "./ProjectHead";

function activityLine(t: (key: string) => string, project: FolioProject): string {
  const { commits_14d, threads_14d, opened_days_ago } = project.activity;
  const numbers = fill(t("folio.project.activity"), { commits: commits_14d, threads: threads_14d });
  const opened =
    opened_days_ago === null
      ? t("folio.project.never_opened")
      : opened_days_ago === 0
        ? t("folio.project.opened_today")
        : fill(t("folio.project.opened"), { days: opened_days_ago });
  return `${numbers} · ${opened}`;
}

function ProjectRow({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const key = `project:${project.key}`;
  const busy = actions.busy(key);
  const error = actions.error(key);
  const byHand = project.choice !== "auto";
  const reason = byHand
    ? t(project.choice === "on" ? "folio.project.yours_on" : "folio.project.yours_off")
    : t(project.active ? "folio.project.chosen_active" : "folio.project.chosen_quiet");
  return (
    <li
      className="folio-choice__row"
      data-testid="folio-choice-row"
      data-project={project.key}
      data-enabled={project.enabled ? "true" : "false"}
    >
      <button
        type="button"
        role="switch"
        aria-checked={project.enabled}
        aria-label={fill(t("folio.project.switch"), { project: project.name })}
        disabled={busy}
        data-testid="folio-choice-switch"
        onClick={() => void actions.setProject(project.key, { choice: project.enabled ? "off" : "on" })}
        className="folio-switch"
      >
        <span className="folio-switch__knob" aria-hidden="true" />
      </button>
      <div className="folio-choice__words">
        <p className="folio-choice__name">{project.name}</p>
        <p className="folio-quiet">
          {hostLine(t, project)}
          {project.folder && <span className="folio-mono folio-choice__folder">{project.folder}</span>}
        </p>
        <p className="folio-choice__reason" data-testid="folio-choice-reason" data-choice={project.choice}>
          <span className={!byHand && project.active ? "folio-chip folio-chip--green" : "folio-chip"}>{reason}</span>
          <span className="folio-choice__numbers">{activityLine(t, project)}</span>
          {byHand && (
            <button
              type="button"
              disabled={busy}
              data-testid="folio-choice-auto"
              onClick={() => void actions.setProject(project.key, { choice: "auto" })}
              className="folio-link"
            >
              {t("folio.project.auto")}
            </button>
          )}
        </p>
        {project.blocked && (
          <p className="folio-blocked folio-blocked--small">
            <strong>{t("folio.blocked.title")}</strong> {project.blocked}
          </p>
        )}
        {error && (
          <p role="alert" className="folio-error">
            {error}
          </p>
        )}
      </div>
      {project.enabled && (
        <div className="folio-choice__mode">
          <p className="folio-label">{t("folio.project.mode")}</p>
          <ModeRibbons project={project} actions={actions} compact />
        </div>
      )}
    </li>
  );
}

/** The project library is being read: a calm line, not an empty list and not an error. */
export function ReadingProjects() {
  const t = useT();
  return (
    <div role="status" className="folio-reading" data-testid="folio-reading">
      <span className="folio-reading__dots" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
      <p>{t("folio.sync.reading")}</p>
    </div>
  );
}

export function ProjectChoice({
  data,
  actions,
  first,
  onDone,
}: {
  data: FolioOverview;
  actions: FolioActions;
  /** The first visit: one button confirms the choice. */
  first: boolean;
  /** Later visits: back to the page. */
  onDone?: () => void;
}) {
  const t = useT();
  // What needs a decision first: the projects in use, then the rest by name.
  const projects = [...data.projects].sort(
    (a, b) => Number(b.enabled) - Number(a.enabled) || b.activity.score - a.activity.score || a.name.localeCompare(b.name),
  );
  const on = projects.filter((p) => p.enabled).length;
  const confirmError = actions.error("confirm");
  // Nothing to choose from yet: the list is still on its way.
  const reading = data.syncing && projects.length === 0;
  return (
    <section className="folio-choice" data-testid={first ? "folio-first-visit" : "folio-projects"} aria-labelledby="folio-choice-title">
      <h2 id="folio-choice-title" className="folio-script folio-choice__title">
        {t(first ? "folio.first.title" : "folio.projects.title")}
      </h2>
      <p className="folio-lead">{t(first ? "folio.first.body" : "folio.projects.body")}</p>

      {reading ? (
        <ReadingProjects />
      ) : projects.length === 0 ? (
        <p className="folio-empty" data-testid="folio-choice-empty">
          {t("folio.first.none")}
        </p>
      ) : (
        <ul className="folio-choice__list">
          {projects.map((project) => (
            <ProjectRow key={project.key} project={project} actions={actions} />
          ))}
        </ul>
      )}

      <div className="folio-choice__foot">
        <p className="folio-quiet" data-testid="folio-choice-count">
          {!reading && <span>{fill(t("folio.first.count"), { n: on, total: projects.length })}</span>}
          {data.syncing && !reading && (
            <span role="status" data-testid="folio-refreshing">
              {t("folio.sync.refreshing")}
            </span>
          )}
        </p>
        {reading && first ? null : first ? (
          <button
            type="button"
            disabled={actions.busy("confirm")}
            data-testid="folio-confirm"
            onClick={() => void actions.run("confirm", () => folioApi.confirm())}
            className="folio-wax-button"
          >
            {t("folio.first.confirm")}
          </button>
        ) : (
          <button type="button" data-testid="folio-projects-done" onClick={onDone} className="folio-wax-button">
            {t("folio.projects.done")}
          </button>
        )}
      </div>
      {confirmError && (
        <p role="alert" className="folio-error folio-error--right">
          {confirmError}
        </p>
      )}
    </section>
  );
}
