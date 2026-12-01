/**
 * "Which projects shall I look after?": every project with a switch.
 *
 * On the first visit this is the whole page. Projects the assistant found
 * active are switched on already and say so, with the numbers it went by; the
 * person confirms once. Later the same list is behind the page's "Projects"
 * control, so a project can be switched on or off at any time. A project the
 * person has switched by hand offers the way back to the assistant's choice.
 *
 * The backend answers before it has read the project library (`syncing`). With
 * no project to show yet, the page says calmly that the projects are being
 * read; with projects on it, a small note says the list is being refreshed.
 */
import { Loader2 } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type FolioOverview, type FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { Blocked, ModePicker, hostLine } from "./ProjectHead";
import { CARD, Empty, ErrorLine, Label, TextLink } from "./parts";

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
      className="flex flex-wrap items-start gap-x-4 gap-y-3 px-5 py-4"
      data-testid="folio-choice-row"
      data-project={project.key}
      data-enabled={project.enabled ? "true" : "false"}
    >
      <Switch
        checked={project.enabled}
        aria-label={fill(t("folio.project.switch"), { project: project.name })}
        disabled={busy}
        data-testid="folio-choice-switch"
        onCheckedChange={() => void actions.setProject(project.key, { choice: project.enabled ? "off" : "on" })}
        className="mt-0.5"
      />
      <div className="flex min-w-0 flex-1 basis-72 flex-col gap-1.5">
        <p className={cn("text-base font-medium", project.enabled ? "text-foreground-strong" : "text-foreground-secondary")}>
          {project.name}
        </p>
        <p className="flex flex-wrap items-baseline gap-x-2 text-sm text-muted-foreground">
          <span>{hostLine(t, project)}</span>
          {project.folder && (
            <span className="min-w-0 truncate font-mono text-xs text-foreground-faint" title={project.folder}>
              {project.folder}
            </span>
          )}
        </p>
        <div
          className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground"
          data-testid="folio-choice-reason"
          data-choice={project.choice}
        >
          <Badge variant={!byHand && project.active ? "success" : "default"}>{reason}</Badge>
          <span>{activityLine(t, project)}</span>
          {byHand && (
            <TextLink
              disabled={busy}
              data-testid="folio-choice-auto"
              onClick={() => void actions.setProject(project.key, { choice: "auto" })}
            >
              {t("folio.project.auto")}
            </TextLink>
          )}
        </div>
        {project.blocked && <Blocked title={t("folio.blocked.title")} reason={project.blocked} />}
        {error && <ErrorLine>{error}</ErrorLine>}
      </div>
      {project.enabled && (
        <div className="flex flex-col gap-1.5">
          <Label>{t("folio.project.mode")}</Label>
          <ModePicker project={project} actions={actions} compact />
        </div>
      )}
    </li>
  );
}

/** The project library is being read: a calm line, not an empty list and not an error. */
export function ReadingProjects() {
  const t = useT();
  return (
    <div
      role="status"
      className={cn(CARD, "flex items-center gap-3 px-5 py-4 text-base text-muted-foreground")}
      data-testid="folio-reading"
    >
      <Loader2 aria-hidden="true" className="h-4 w-4 shrink-0 motion-safe:animate-spin" />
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
    <section
      className="flex flex-col gap-4 pt-2"
      data-testid={first ? "folio-first-visit" : "folio-projects"}
      aria-labelledby="folio-choice-title"
    >
      <div>
        <h2 id="folio-choice-title" className="text-lg font-semibold text-foreground-strong">
          {t(first ? "folio.first.title" : "folio.projects.title")}
        </h2>
        <p className="mt-1 max-w-[90ch] text-base text-muted-foreground">
          {t(first ? "folio.first.body" : "folio.projects.body")}
        </p>
      </div>

      {reading ? (
        <ReadingProjects />
      ) : projects.length === 0 ? (
        <Empty data-testid="folio-choice-empty">{t("folio.first.none")}</Empty>
      ) : (
        <ul className={cn(CARD, "divide-y divide-border")}>
          {projects.map((project) => (
            <ProjectRow key={project.key} project={project} actions={actions} />
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex flex-wrap gap-x-3 text-sm text-muted-foreground" data-testid="folio-choice-count">
          {!reading && <span>{fill(t("folio.first.count"), { n: on, total: projects.length })}</span>}
          {data.syncing && !reading && (
            <span role="status" data-testid="folio-refreshing">
              {t("folio.sync.refreshing")}
            </span>
          )}
        </p>
        {reading && first ? null : first ? (
          <Button
            type="button"
            disabled={actions.busy("confirm")}
            data-testid="folio-confirm"
            onClick={() => void actions.run("confirm", () => folioApi.confirm())}
          >
            {t("folio.first.confirm")}
          </Button>
        ) : (
          <Button type="button" data-testid="folio-projects-done" onClick={onDone}>
            {t("folio.projects.done")}
          </Button>
        )}
      </div>
      {confirmError && <ErrorLine className="text-right">{confirmError}</ErrorLine>}
    </section>
  );
}
