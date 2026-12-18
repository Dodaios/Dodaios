/**
 * A project's settings, on the line of its tab: how far the assistant may go
 * there (three choices side by side, each with an icon; the sentence of each
 * is its tooltip) and what it has shown it can carry (the level as four pips,
 * the counts behind it in the tooltip). Beside the mode, where the backend has
 * feature bets, the split of self-started work between upkeep, improvement and
 * bets ("70 · 20 · 10"), which a click opens (Bets.tsx, `SharesControl`). Why
 * nothing can run, when something stands in the way, is one line under it.
 */
import type { ReactNode } from "react";
import { GitMerge, GitPullRequest, Hand } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import type { FolioMode, FolioProject } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { SharesControl } from "./Bets";
import { CharterLink } from "./Charter";
import { ErrorLine } from "./parts";

const MODES: readonly { mode: FolioMode; icon: ReactNode }[] = [
  { mode: 1, icon: <Hand aria-hidden="true" /> },
  { mode: 2, icon: <GitPullRequest aria-hidden="true" /> },
  { mode: 3, icon: <GitMerge aria-hidden="true" /> },
];

/** The mode's one sentence; a project that is not on GitHub is reviewed on a local branch. */
export function modeText(t: (key: string) => string, mode: FolioMode, project: FolioProject): string {
  if (mode === 2 && project.host === "local") return t("folio.mode.2.text_local");
  return t(`folio.mode.${mode}.text`);
}

/** The three modes as one switch: icon and name on each choice, its sentence as the tooltip. */
export function ModeSwitch({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const busy = actions.busy(`project:${project.key}`);
  return (
    <div
      role="radiogroup"
      aria-label={t("folio.mode.title")}
      data-testid="folio-modes"
      className="inline-flex items-center gap-0.5 rounded-lg bg-secondary p-0.5"
    >
      {MODES.map(({ mode, icon }) => {
        const on = project.mode === mode;
        return (
          <button
            key={mode}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={busy}
            title={modeText(t, mode, project)}
            data-testid={`folio-mode-${mode}`}
            data-on={on ? "true" : "false"}
            onClick={() => {
              if (!on) void actions.setProject(project.key, { mode });
            }}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-body font-medium transition-colors [&>svg]:h-4 [&>svg]:w-4",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
              on ? "bg-card text-foreground-strong shadow-rim" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {icon}
            <span>{t(`folio.mode.${mode}.name`)}</span>
            {/* The sentence for screen readers; sighted people read it as the tooltip. */}
            <span className="sr-only">{modeText(t, mode, project)}</span>
          </button>
        );
      })}
    </div>
  );
}

/** "Level 2 of 4" with four pips; the counts that earned it are the tooltip. Never a percentage. */
export function LevelLine({ project }: { project: FolioProject }) {
  const t = useT();
  const { now, settled, merged, clean } = project.level;
  const numbers = settled > 0 ? fill(t("folio.level.numbers"), { merged, settled, clean }) : t("folio.level.none");
  return (
    <p
      className="inline-flex items-center gap-2 text-body text-foreground"
      data-testid="folio-level"
      title={`${numbers}. ${t("folio.level.about")}`}
    >
      <span className="flex gap-0.5" aria-hidden="true">
        {[1, 2, 3, 4].map((step) => (
          <span key={step} className={cn("h-3 w-1.5 rounded-full", step <= now ? "bg-foreground" : "bg-border-strong")} />
        ))}
      </span>
      <span className="font-medium">{fill(t("folio.level.now"), { now })}</span>
      <span className="sr-only" data-testid="folio-level-numbers">
        {numbers}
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

/** The mode switch and the level, for the right end of the project's tab line; with `onCharter`, the way to the charter. */
export function ProjectHead({
  project,
  actions,
  charterOpen = false,
  onCharter,
}: {
  project: FolioProject;
  actions: FolioActions;
  charterOpen?: boolean;
  onCharter?: () => void;
}) {
  const error = actions.error(`project:${project.key}`);
  return (
    <div className="flex flex-col items-end gap-1" data-testid="folio-project-head" data-project={project.key}>
      <div className="flex flex-wrap items-center justify-end gap-x-5 gap-y-2">
        {onCharter && <CharterLink project={project} open={charterOpen} onOpen={onCharter} />}
        <LevelLine project={project} />
        <SharesControl project={project} actions={actions} />
        <ModeSwitch project={project} actions={actions} />
      </div>
      {error && <ErrorLine>{error}</ErrorLine>}
    </div>
  );
}
