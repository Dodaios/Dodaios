/**
 * The head of one project's folio: its name and where it lives, how far the
 * assistant may go there (three wax-seal ribbons, one per mode), what it has
 * shown it can carry (the level, with the counts behind it), and the sentence
 * that says why nothing can run when something stands in the way.
 */
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import type { FolioMode, FolioProject } from "@/lib/folioApi";
import { WaxSeal } from "./ink";

const MODES: readonly FolioMode[] = [1, 2, 3];
const NUMERALS: Record<FolioMode, string> = { 1: "I", 2: "II", 3: "III" };

/** The mode's one sentence; a project that is not on GitHub is reviewed on a local branch. */
function modeText(t: (key: string) => string, mode: FolioMode, project: FolioProject): string {
  if (mode === 2 && project.host === "local") return t("folio.mode.2.text_local");
  return t(`folio.mode.${mode}.text`);
}

/**
 * The three modes as ribbons that end in a seal. The one in force is pressed
 * in wax; the others show the place where the seal would go. `compact` leaves
 * the sentences out, for the list of all projects.
 */
export function ModeRibbons({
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
      className={compact ? "folio-modes folio-modes--compact" : "folio-modes"}
      data-testid="folio-modes"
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
            className="folio-mode"
          >
            <span className="folio-mode__ribbon" aria-hidden="true" />
            <WaxSeal state={on ? "sealed" : "open"} glyph={NUMERALS[mode]} size={compact ? 30 : 46} />
            <span className="folio-mode__words">
              <span className="folio-mode__name">{t(`folio.mode.${mode}.name`)}</span>
              {!compact && <span className="folio-mode__text">{modeText(t, mode, project)}</span>}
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
    <div className="folio-level" data-testid="folio-level">
      <p className="folio-label">{t("folio.level.title")}</p>
      <p className="folio-level__now">
        <span className="folio-level__pips" aria-hidden="true">
          {[1, 2, 3, 4].map((step) => (
            <span key={step} data-on={step <= now ? "true" : "false"} />
          ))}
        </span>
        <strong>{fill(t("folio.level.now"), { now })}</strong>
      </p>
      <p className="folio-level__numbers" data-testid="folio-level-numbers">
        {settled > 0 ? fill(t("folio.level.numbers"), { merged, settled, clean }) : t("folio.level.none")}
      </p>
      <p className="folio-quiet">{t("folio.level.about")}</p>
    </div>
  );
}

export function hostLine(t: (key: string) => string, project: FolioProject): string {
  return project.host === "github" && project.repo
    ? fill(t("folio.host.github"), { repo: project.repo })
    : t("folio.host.local");
}

export function ProjectHead({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const error = actions.error(`project:${project.key}`);
  return (
    <header className="folio-head" data-testid="folio-project-head" data-project={project.key}>
      <div className="folio-head__name">
        <h2 className="folio-script folio-head__title">{project.name}</h2>
        <p className="folio-head__host">
          {hostLine(t, project)}
          {project.folder && <span className="folio-mono folio-head__folder">{project.folder}</span>}
        </p>
      </div>

      {project.blocked && (
        <p role="status" className="folio-blocked" data-testid="folio-blocked">
          <strong>{t("folio.blocked.title")}</strong> {project.blocked}
        </p>
      )}

      <div className="folio-head__grid">
        <div>
          <p className="folio-label">{t("folio.mode.title")}</p>
          <ModeRibbons project={project} actions={actions} />
          {error && (
            <p role="alert" className="folio-error">
              {error}
            </p>
          )}
        </div>
        <LevelLine project={project} />
      </div>
    </header>
  );
}
