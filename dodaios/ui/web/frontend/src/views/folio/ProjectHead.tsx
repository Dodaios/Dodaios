/**
 * A project's settings, said in one line above its work: how far the assistant
 * may go there (one choice of three, each with its sentence in the menu), what
 * it has shown it can carry (the level, with the counts behind it), and why
 * nothing can run when something stands in the way.
 */
import { fill, useT } from "@/i18n";
import { BrandedSelect } from "@/components/ui/select";
import type { FolioActions } from "@/hooks/useFolio";
import type { FolioMode, FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { ErrorLine } from "./parts";

const MODES: readonly FolioMode[] = [1, 2, 3];

/** The mode's one sentence; a project that is not on GitHub is reviewed on a local branch. */
export function modeText(t: (key: string) => string, mode: FolioMode, project: FolioProject): string {
  if (mode === 2 && project.host === "local") return t("folio.mode.2.text_local");
  return t(`folio.mode.${mode}.text`);
}

/** The mode as one menu: the name on the control, each mode's sentence under its name in the list. */
export function ModeSelect({
  project,
  actions,
  className,
}: {
  project: FolioProject;
  actions: FolioActions;
  className?: string;
}) {
  const t = useT();
  const busy = actions.busy(`project:${project.key}`);
  return (
    <BrandedSelect
      value={String(project.mode)}
      ariaLabel={t("folio.mode.title")}
      disabled={busy}
      testId="folio-mode"
      className={cn("w-auto min-w-56", className)}
      options={MODES.map((mode) => ({
        value: String(mode),
        label: t(`folio.mode.${mode}.name`),
        description: modeText(t, mode, project),
      }))}
      onValueChange={(value) => {
        const mode = Number(value) as FolioMode;
        if (mode !== project.mode) void actions.setProject(project.key, { mode });
      }}
    />
  );
}

/** "Level 2 of 4 · 7 of 9 merged, 5 unchanged"; the rule behind it is the tooltip. Never a percentage. */
export function LevelLine({ project }: { project: FolioProject }) {
  const t = useT();
  const { now, settled, merged, clean } = project.level;
  return (
    <p className="flex items-center gap-2 text-body text-muted-foreground" data-testid="folio-level" title={t("folio.level.about")}>
      <span className="flex gap-0.5" aria-hidden="true">
        {[1, 2, 3, 4].map((step) => (
          <span key={step} className={cn("h-2.5 w-1 rounded-full", step <= now ? "bg-foreground" : "bg-border-strong")} />
        ))}
      </span>
      <span className="font-medium text-foreground">{fill(t("folio.level.now"), { now })}</span>
      <span data-testid="folio-level-numbers">
        {settled > 0 ? fill(t("folio.level.numbers"), { merged, settled, clean }) : t("folio.level.none")}
      </span>
    </p>
  );
}

export function hostLine(t: (key: string) => string, project: FolioProject): string {
  return project.host === "github" && project.repo
    ? fill(t("folio.host.github"), { repo: project.repo })
    : t("folio.host.local");
}

/** Why nothing can run in a project: one line in the paused tone. */
export function Blocked({ reason, title, ...rest }: { reason: string; title: string } & React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p role="status" {...rest} className="text-body text-foreground-secondary">
      <span className="font-medium text-warning">{title}</span> {reason}
    </p>
  );
}

/** The line above a project's list: the mode on the left, the level on the right. */
export function ProjectHead({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const error = actions.error(`project:${project.key}`);
  return (
    <div className="flex flex-col gap-2 py-4" data-testid="folio-project-head" data-project={project.key}>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="flex flex-wrap items-center gap-3 text-body font-medium text-foreground">
          <span>{t("folio.mode.title")}</span>
          <ModeSelect project={project} actions={actions} />
        </div>
        <LevelLine project={project} />
      </div>
      {project.blocked && <Blocked data-testid="folio-blocked" title={t("folio.blocked.title")} reason={project.blocked} />}
      {error && <ErrorLine>{error}</ErrorLine>}
    </div>
  );
}
