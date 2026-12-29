/**
 * Folio's pictures: what a sentence alone explains badly.
 *
 * - Who built a piece of work (the coding agent's own mark) and where it went
 *   (the pull request with GitHub's own icon and state colours, or the local
 *   branch).
 * - A proposal at a glance: what kind of work, how big, how risky against the
 *   project's level, where the idea came from.
 * - The experiment of an exploration as a path: the claim, how it is measured,
 *   and what either result means.
 * - What happens after "Build it", step by step, ending where the project's
 *   mode ends: a pull request that waits, or a merge into main.
 *
 * Everything is HTML and inline SVG in the app's tokens, so it reads in both
 * themes and needs no asset.
 */
import type { ReactNode } from "react";
import {
  ArrowRight,
  Bot,
  Bug,
  Check,
  CircleCheck,
  CircleX,
  Compass,
  Dices,
  FileSearch,
  FlaskConical,
  FolderGit2,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  Lightbulb,
  MessagesSquare,
  Ruler,
  ScanSearch,
  ShieldCheck,
  Sparkles,
  TestTube,
  Ticket,
  User,
  Wrench,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { AgentMark } from "@/components/agentic/AgentMark";
import type { FolioMode, FolioProject, FolioProposal, FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { TEXT_LINK } from "./parts";
import { word } from "./words";

// ------------------------------------------------------------------ the agent

/** The mark a coding CLI is drawn with, from its id and, for older runs, its name. */
export function agentKey(id: string, label: string): string {
  const text = `${id} ${label}`.toLowerCase();
  if (text.includes("codex")) return "codex";
  if (text.includes("claude")) return "claude";
  if (text.includes("antigravity") || text.includes("gemini") || /\bagy\b/.test(text)) return "antigravity";
  if (text.includes("grok") || text.includes("cursor")) return "grok-build";
  if (text.includes("devin")) return "devin";
  if (text.includes("opencode")) return "opencode";
  if (text.includes("kimi")) return "kimi";
  if (text.includes("glm") || text.includes("z.ai") || text.includes("zai")) return "glm";
  if (text.includes("deepseek")) return "deepseek-harness";
  return id || label;
}

/** The coding agent that built a run: its own mark and its name. */
export function AgentBadge({ run, size = "md" }: { run: Pick<FolioRun, "agent_id" | "provider">; size?: "sm" | "md" }) {
  const t = useT();
  const name = run.provider || run.agent_id;
  if (!name) return null;
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1.5", size === "md" ? "text-body" : "text-meta")} data-testid="folio-agent" title={t("folio.visual.agent")}>
      <AgentMark agent={agentKey(run.agent_id, run.provider)} label={name} variant="plain" size="sm" className="shrink-0" />
      <span className={cn("truncate", size === "md" ? "font-medium text-foreground" : "text-muted-foreground")}>{name}</span>
    </span>
  );
}

// ------------------------------------------------------------------ the pull request

type PrState = "draft" | "open" | "merged" | "closed";

/** Where a run's pull request stands, read the way GitHub shows it. */
export function prState(run: Pick<FolioRun, "pr" | "state">): PrState | null {
  if (!run.pr) return null;
  if (run.state === "merged") return "merged";
  if (run.state === "closed" || run.state === "failed" || run.state === "stopped") return "closed";
  return run.pr.draft ? "draft" : "open";
}

const PR_LOOK: Record<PrState, { icon: ReactNode; ink: string }> = {
  draft: { icon: <GitPullRequestDraft aria-hidden="true" />, ink: "text-muted-foreground" },
  open: { icon: <GitPullRequest aria-hidden="true" />, ink: "text-success" },
  merged: { icon: <GitMerge aria-hidden="true" />, ink: "text-[hsl(var(--gh-merged))]" },
  closed: { icon: <GitPullRequestClosed aria-hidden="true" />, ink: "text-destructive" },
};

/**
 * The pull request as GitHub draws it: its icon in its state colour, its
 * number as a link, and the state in a word. A run on a local branch shows the
 * branch instead. `compact` is the list row's form: icon and number only.
 */
export function PrBadge({ run, compact = false }: { run: FolioRun; compact?: boolean }) {
  const t = useT();
  const state = prState(run);
  const link = run.pr && /^https?:\/\//.test(run.pr.url) ? run.pr.url : "";
  if (!run.pr || !state) {
    if (!run.branch) return null;
    return (
      <span className={cn("inline-flex min-w-0 items-center gap-1.5 text-muted-foreground", compact ? "text-meta" : "text-body")} data-testid="folio-branch">
        <GitBranch aria-hidden="true" className="h-4 w-4 shrink-0" />
        <span className="truncate font-mono text-sm">{run.branch}</span>
      </span>
    );
  }
  const look = PR_LOOK[state];
  const number = compact ? `#${run.pr.number}` : fill(t("folio.pr.link"), { number: run.pr.number });
  return (
    <span className={cn("inline-flex items-center gap-1.5", compact ? "text-meta" : "text-body")} data-testid="folio-pr-badge" data-state={state}>
      <span className={cn("shrink-0 [&>svg]:h-4 [&>svg]:w-4", look.ink)}>{look.icon}</span>
      {link && !compact ? (
        <a href={link} target="_blank" rel="noreferrer" className={TEXT_LINK}>
          {number}
        </a>
      ) : (
        <span className={compact ? "text-muted-foreground" : "font-medium text-foreground"}>{number}</span>
      )}
      {!compact && (
        <span className={cn("font-medium", look.ink)} data-testid="folio-pr-draft">
          {t(`folio.visual.pr.${state}`)}
        </span>
      )}
    </span>
  );
}

// ------------------------------------------------------------------ a proposal at a glance

export const KIND_ICON: Record<string, ReactNode> = {
  fix: <Bug aria-hidden="true" />,
  test: <TestTube aria-hidden="true" />,
  feature: <Sparkles aria-hidden="true" />,
  prototype: <FlaskConical aria-hidden="true" />,
  exploration: <Compass aria-hidden="true" />,
  chore: <Wrench aria-hidden="true" />,
};

export const SOURCE_ICON: Record<string, ReactNode> = {
  issue: <Ticket aria-hidden="true" />,
  scout: <ScanSearch aria-hidden="true" />,
  idea: <Lightbulb aria-hidden="true" />,
  person: <User aria-hidden="true" />,
  signal: <MessagesSquare aria-hidden="true" />,
  bet: <Dices aria-hidden="true" />,
};

const SIZE_STEPS: Record<string, number> = { small: 1, medium: 2, large: 3 };

function Fact({ label, icon, value, children }: { label: string; icon?: ReactNode; value: string; children?: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-2 py-4 pr-5 [@container_(min-width:720px)]:pl-5 [@container_(min-width:720px)]:first:pl-0">
      <span className="text-meta text-muted-foreground">{label}</span>
      <span className="flex items-start gap-2 text-title font-semibold text-foreground-strong">
        {icon && <span className="mt-0.5 shrink-0 text-muted-foreground [&>svg]:h-5 [&>svg]:w-5">{icon}</span>}
        <span className="min-w-0 break-words">{value}</span>
      </span>
      {children}
    </div>
  );
}

/** Kind, effort, risk against the project's level, and where the idea came from: four facts in one band. */
export function GlanceBand({ proposal, project }: { proposal: FolioProposal; project: FolioProject }) {
  const t = useT();
  const steps = SIZE_STEPS[proposal.size] ?? 2;
  const above = proposal.level > project.level.now;
  return (
    <div
      className="grid grid-cols-2 divide-border border-y border-border [@container_(min-width:720px)]:grid-cols-4 [@container_(min-width:720px)]:divide-x"
      data-testid="folio-glance"
    >
      <Fact label={t("folio.visual.kind")} icon={KIND_ICON[proposal.kind]} value={word(t, "kind", proposal.kind)} />
      <Fact label={t("folio.visual.effort")} value={word(t, "size", proposal.size)}>
        <span className="flex gap-1" aria-hidden="true">
          {[1, 2, 3].map((step) => (
            <span key={step} className={cn("h-1.5 w-8 rounded-full", step <= steps ? "bg-foreground" : "bg-border-strong")} />
          ))}
        </span>
      </Fact>
      <Fact label={t("folio.visual.level")} value={fill(t("folio.level.now"), { now: proposal.level })}>
        <span className="flex items-center gap-1" aria-hidden="true">
          {[1, 2, 3, 4].map((step) => (
            <span
              key={step}
              className={cn(
                "h-1.5 w-6 rounded-full",
                step > proposal.level ? "bg-border-strong" : step > project.level.now ? "bg-warning" : "bg-foreground",
              )}
            />
          ))}
        </span>
        <span className={cn("text-meta", above ? "text-warning" : "text-muted-foreground")}>
          {fill(t(above ? "folio.visual.level_above" : "folio.visual.level_ok"), { now: project.level.now })}
        </span>
      </Fact>
      <Fact label={t("folio.visual.source")} icon={SOURCE_ICON[proposal.source]} value={word(t, "source", proposal.source)} />
    </div>
  );
}

// ------------------------------------------------------------------ the experiment

function Node({ icon, label, children, tone }: { icon: ReactNode; label: string; children: ReactNode; tone?: "life" | "fault" }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-2 rounded-lg bg-card px-4 py-3 ring-1 ring-border">
      <span
        className={cn(
          "flex items-center gap-2 text-meta font-medium [&>svg]:h-4 [&>svg]:w-4",
          tone === "life" ? "text-success" : tone === "fault" ? "text-destructive" : "text-muted-foreground",
        )}
      >
        {icon}
        {label}
      </span>
      <div className="text-body text-foreground">{children}</div>
    </div>
  );
}

function Arrow() {
  return (
    <span className="flex shrink-0 items-center justify-center text-foreground-faint [@container_(max-width:719px)]:rotate-90" aria-hidden="true">
      <ArrowRight className="h-5 w-5" />
    </span>
  );
}

/** An exploration's claim as a path: what it believes, how that is measured, and what each answer leads to. */
export function ExperimentFlow({ proposal }: { proposal: FolioProposal }) {
  const t = useT();
  if (!proposal.hypothesis && !proposal.measure) return null;
  return (
    <section className="flex flex-col gap-3" data-testid="folio-hypothesis">
      <h3 className="text-title font-semibold text-foreground-strong">{t("folio.visual.experiment")}</h3>
      <div className="flex flex-col gap-2 [@container_(min-width:720px)]:flex-row [@container_(min-width:720px)]:items-stretch">
        {proposal.hypothesis && (
          <Node icon={<Lightbulb aria-hidden="true" />} label={t("folio.proposal.hypothesis")}>
            {proposal.hypothesis}
          </Node>
        )}
        {proposal.hypothesis && proposal.measure && <Arrow />}
        {proposal.measure && (
          <Node icon={<Ruler aria-hidden="true" />} label={t("folio.proposal.measure")}>
            {proposal.measure}
          </Node>
        )}
        <Arrow />
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <Node icon={<CircleCheck aria-hidden="true" />} label={t("folio.visual.holds")} tone="life">
            {t("folio.visual.holds_text")}
          </Node>
          <Node icon={<CircleX aria-hidden="true" />} label={t("folio.visual.refuted")} tone="fault">
            {t("folio.visual.refuted_text")}
          </Node>
        </div>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ after "Build it"

/**
 * What happens once the person says "Build it", as numbered steps on a line.
 * The last step is where the project's mode ends: a pull request that waits
 * for the person, or a merge into main.
 */
export function BuildPath({ mode, agent, local }: { mode: FolioMode; agent: string; local: boolean }) {
  const t = useT();
  const toMain = mode === 3;
  const steps: { icon: ReactNode; text: string; last?: boolean }[] = [
    { icon: <FolderGit2 aria-hidden="true" />, text: t("folio.visual.step_copy") },
    { icon: <Bot aria-hidden="true" />, text: agent ? fill(t("folio.visual.step_code"), { agent }) : t("folio.visual.step_code_any") },
    { icon: <FileSearch aria-hidden="true" />, text: t("folio.visual.step_check") },
    { icon: <ShieldCheck aria-hidden="true" />, text: t("folio.visual.step_critic") },
    toMain
      ? { icon: <GitMerge aria-hidden="true" />, text: t("folio.visual.step_main"), last: true }
      : local
        ? { icon: <GitBranch aria-hidden="true" />, text: t("folio.visual.step_branch"), last: true }
        : { icon: <GitPullRequest aria-hidden="true" />, text: t("folio.visual.step_pr"), last: true },
  ];
  return (
    <section className="flex flex-col gap-4" data-testid="folio-build-path" data-mode={mode}>
      <h3 className="text-title font-semibold text-foreground-strong">{t("folio.visual.path")}</h3>
      <ol className="grid gap-3 [@container_(min-width:720px)]:grid-cols-5">
        {steps.map((step, index) => (
          <li key={index} className="relative flex gap-3 [@container_(min-width:720px)]:flex-col">
            <span className="flex items-center gap-2 [@container_(min-width:720px)]:w-full">
              <span
                className={cn(
                  "flex h-9 w-9 shrink-0 items-center justify-center rounded-full [&>svg]:h-4 [&>svg]:w-4",
                  step.last
                    ? toMain
                      ? "bg-[hsl(var(--gh-merged)/0.16)] text-[hsl(var(--gh-merged))]"
                      : "bg-success/[0.14] text-success"
                    : "bg-secondary text-foreground",
                )}
              >
                {step.icon}
              </span>
              {!step.last && <span className="hidden h-px flex-1 bg-border-strong [@container_(min-width:720px)]:block" aria-hidden="true" />}
            </span>
            <span className="text-body text-foreground-secondary">
              <span className="mr-1 font-medium text-foreground tabular-nums">{index + 1}.</span>
              {step.text}
            </span>
          </li>
        ))}
      </ol>
      <p className="flex items-center gap-2 text-body text-muted-foreground">
        <Check aria-hidden="true" className="h-4 w-4 shrink-0 text-success" />
        {t(toMain ? "folio.visual.path_main" : "folio.visual.path_waits")}
      </p>
    </section>
  );
}
