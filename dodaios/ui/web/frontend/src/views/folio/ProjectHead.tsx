/**
 * One project's panel: its name and where it lives, how far the assistant may
 * go there (three options, one per mode), what it has shown it can carry (the
 * level, with the counts behind it), and the sentence that says why nothing
 * can run when something stands in the way.
 */
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import type { FolioMode, FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { CARD, ErrorLine, Label } from "./parts";

const MODES: readonly FolioMode[] = [1, 2, 3];

/** The mode's one sentence; a project that is not on GitHub is reviewed on a local branch. */
function modeText(t: (key: string) => string, mode: FolioMode, project: FolioProject): string {
  if (mode === 2 && project.host === "local") return t("folio.mode.2.text_local");
  return t(`folio.mode.${mode}.text`);
}

/**
 * The three modes as one choice. The full form is a list of options, each with
 * its sentence; `compact` is a row of three names for the list of all
 * projects, with the sentence as the tooltip.
 */
export function ModePicker({
  project,
  actions,
  compact = false,
}: {
  project: FolioProject;
  actions: FolioActions;
  compact?: boolean;
}) {
  const t = useT();
  const key = `project:${project.key}`;
  const busy = actions.busy(key);
  return (
    <div
      role="radiogroup"
      aria-label={t("folio.mode.title")}
      data-testid="folio-modes"
      className={
        compact
          ? "inline-flex flex-wrap gap-0.5 rounded-md border border-border p-0.5"
          : "grid gap-2 [@container_(min-width:640px)_and_(max-width:1079px)]:grid-cols-3"
      }
    >
      {MODES.map((mode) => {
        const on = project.mode === mode;
        return (
          <button
            key={mode}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={busy}
            data-testid={`folio-mode-${mode}`}
            data-on={on ? "true" : "false"}
            title={compact ? modeText(t, mode, project) : undefined}
            onClick={() => {
              if (!on) void actions.setProject(project.key, { mode });
            }}
            className={cn(
              "text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
              compact
                ? "rounded px-2.5 py-1 text-sm font-medium"
                : "flex items-start gap-3 rounded-md border px-3 py-2.5",
              compact
                ? on
                  ? "bg-accent-soft text-accent"
                  : "text-muted-foreground hover:bg-secondary hover:text-foreground"
                : on
                  ? "border-accent bg-accent-soft"
                  : "border-border hover:bg-secondary",
            )}
          >
            {!compact && (
              <span
                aria-hidden="true"
                className={cn(
                  "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-xs font-medium tabular-nums",
                  on ? "border-accent bg-accent text-accent-foreground" : "border-border-strong text-muted-foreground",
                )}
              >
                {mode}
              </span>
            )}
            <span className="min-w-0">
              <span className={cn("block", !compact && "text-base font-medium text-foreground-strong")}>
                {t(`folio.mode.${mode}.name`)}
              </span>
              {!compact && <span className="mt-0.5 block text-sm text-muted-foreground">{modeText(t, mode, project)}</span>}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** "Level 2 of 4" with the counts that earned it; never a percentage. */
export function LevelLine({ project }: { project: FolioProject }) {
  const t = useT();
  const { now, settled, merged, clean } = project.level;
  return (
    <div className="flex flex-col gap-1.5" data-testid="folio-level">
      <Label>{t("folio.level.title")}</Label>
      <p className="flex items-center gap-3">
        <span className="flex gap-1" aria-hidden="true">
          {[1, 2, 3, 4].map((step) => (
            <span
              key={step}
              data-on={step <= now ? "true" : "false"}
              className={cn("h-1.5 w-6 rounded-full", step <= now ? "bg-foreground" : "bg-border-strong")}
            />
          ))}
        </span>
        <strong className="text-base font-semibold text-foreground-strong">{fill(t("folio.level.now"), { now })}</strong>
      </p>
      <p className="text-base text-foreground-secondary" data-testid="folio-level-numbers">
        {settled > 0 ? fill(t("folio.level.numbers"), { merged, settled, clean }) : t("folio.level.none")}
      </p>
      <p className="text-sm text-muted-foreground">{t("folio.level.about")}</p>
    </div>
  );
}

export function hostLine(t: (key: string) => string, project: FolioProject): string {
  return project.host === "github" && project.repo
    ? fill(t("folio.host.github"), { repo: project.repo })
    : t("folio.host.local");
}

/** Why nothing can run in a project, in the tone of a paused thing. */
export function Blocked({ reason, title, ...rest }: { reason: string; title: string } & React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p role="status" {...rest} className="rounded-md bg-warning/[0.12] px-3 py-2 text-sm text-foreground">
      <strong className="font-semibold text-warning">{title}</strong> {reason}
    </p>
  );
}

export function ProjectHead({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const error = actions.error(`project:${project.key}`);
  return (
    <header className={cn(CARD, "flex flex-col gap-5 p-5")} data-testid="folio-project-head" data-project={project.key}>
      <div className="min-w-0">
        <h2 className="truncate text-lg font-semibold text-foreground-strong">{project.name}</h2>
        <p className="mt-0.5 text-sm text-muted-foreground">{hostLine(t, project)}</p>
        {project.folder && (
          <p className="mt-0.5 truncate font-mono text-xs text-foreground-faint" title={project.folder}>
            {project.folder}
          </p>
        )}
      </div>

      {project.blocked && <Blocked data-testid="folio-blocked" title={t("folio.blocked.title")} reason={project.blocked} />}

      <div className="flex flex-col gap-2">
        <Label>{t("folio.mode.title")}</Label>
        <ModePicker project={project} actions={actions} />
        {error && <ErrorLine>{error}</ErrorLine>}
      </div>

      <LevelLine project={project} />
    </header>
  );
}
