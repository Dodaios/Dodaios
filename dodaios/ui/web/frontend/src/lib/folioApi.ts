/**
 * Typed client for the Folio page (`/api/folio`).
 *
 * Folio is where the person steers the autonomous build loop: the assistant
 * reads their local coding projects, proposes work, starts a coding agent,
 * looks after it and ends with a pull request or a merge. The shapes below
 * mirror the backend's answer; the backend stays the authority. Errors arrive
 * as `{detail: "<sentence>"}` and are rethrown with the HTTP status, so a
 * control can show the sentence beside itself.
 *
 * `normalizeOverview` fills what an answer leaves out, so a backend that is
 * older or younger than this page never takes the page down.
 */

import { normalizeDiff, type FolioDiff, type FolioDiffCommit, type FolioDiffFile } from "./folioDiff";
export { normalizeDiff, type FolioDiff, type FolioDiffCommit, type FolioDiffFile };

/** 1: proposals wait for the person. 2: runs alone up to a pull request. 3: runs alone to main. */
export type FolioMode = 1 | 2 | 3;
export type FolioLevel = 1 | 2 | 3 | 4;
export type FolioHost = "github" | "local";
/** What the person set for a project; `auto` leaves the choice to the assistant. */
export type FolioChoice = "auto" | "on" | "off";

export interface FolioActivity {
  commits_14d: number;
  threads_14d: number;
  /** Days since the project was last opened; null when it never was. */
  opened_days_ago: number | null;
  score: number;
}

export interface FolioProjectLevel {
  now: FolioLevel;
  /** Runs that came to an end, however they ended. */
  settled: number;
  merged: number;
  /** Merged without the person asking for a change. */
  clean: number;
}

export interface FolioCounts {
  proposed: number;
  running: number;
  review: number;
  merged: number;
  failed: number;
}

export interface FolioProject {
  key: string;
  name: string;
  folder: string;
  /** `owner/name` on GitHub; "" for a project that is not there. */
  repo: string;
  host: FolioHost;
  /** Whether the loop looks after this project right now. */
  enabled: boolean;
  choice: FolioChoice;
  /** The assistant's own reading of the activity. */
  active: boolean;
  activity: FolioActivity;
  mode: FolioMode;
  level: FolioProjectLevel;
  /** "" or the backend's sentence for why nothing can run here. */
  blocked: string;
  counts: FolioCounts;
}

/**
 * Where a proposal came from. `signal` is an idea taken from what the team said
 * in the connected team chat; it always waits for the person's seal.
 */
export type ProposalSource = "issue" | "scout" | "idea" | "person" | "signal";
export type ProposalKind = "fix" | "test" | "feature" | "prototype" | "exploration" | "chore";
export type ProposalSize = "small" | "medium" | "large";
export type ProposalState =
  | "proposed"
  | "queued"
  | "running"
  | "review"
  | "merged"
  | "rejected"
  | "failed"
  | "closed"
  /** The coding agent changed nothing and said why. */
  | "declined"
  | "superseded"
  | "discarded";

export interface FolioProposal {
  id: string;
  /** The project's key. */
  project: string;
  source: ProposalSource;
  kind: ProposalKind;
  title: string;
  why: string;
  /** The order the coding agent gets. */
  prompt: string;
  hypothesis: string;
  measure: string;
  /** The critic's objection; "" when it had none. */
  objection: string;
  size: ProposalSize;
  level: FolioLevel;
  evidence: string[];
  state: ProposalState;
  /** Nothing runs until the person approves it. */
  needs_seal: boolean;
  /** Its source is rested: the assistant does not start it by itself; the person still can. */
  rested: boolean;
  note: string;
  /** The id of its run; "" before one exists. */
  run: string;
  created_ms: number;
  updated_ms: number;
}

/** `declined`: the coding agent finished, changed nothing and said why. A result of its own, not a failure. */
export type RunState = "building" | "review" | "merged" | "closed" | "failed" | "declined" | "stopped";
export type RunStage = "worktree" | "coding" | "judging" | "critic" | "pushing" | "review" | "landing" | "done";
/** `choice`: why this run was started. */
export type JournalKind = "choice" | "stage" | "nudge" | "answer" | "judge" | "critic" | "review" | "note";

export interface FolioPullRequest {
  number: number;
  url: string;
  draft: boolean;
  /** What the checks on the head commit say: passing | failing | running | pending | none.
   *  Only "passing" is a pass; older runs may still carry another word. */
  checks: string;
  /** The commit the checks ran on (12 characters). */
  checked?: string;
  /** Where a click on the checks goes: the failing or running run first. */
  checks_url?: string;
}

export interface FolioJournalLine {
  ts_ms: number;
  kind: JournalKind;
  text: string;
}

export interface FolioRun {
  id: string;
  /** The id of the proposal it builds. */
  proposal: string;
  project: string;
  mode: FolioMode;
  state: RunState;
  stage: RunStage;
  branch: string;
  host: FolioHost;
  pr: FolioPullRequest | null;
  /** The coding agent's chat session; "" when there is none to open. */
  thread: string;
  provider: string;
  /** The coding CLI's id ("codex", "claude-code"), for its mark; empty on runs from before it was sent. */
  agent_id: string;
  /** How often the assistant had to push the agent on. */
  nudges: number;
  /**
   * The review facts and the journal: what the detail of work in hand or in
   * review shows. A settled run is an entry of the history and comes without
   * them; `normalizeRun` leaves them empty then.
   */
  tests: string;
  changed: string[];
  summary: string;
  critic: { verdict: "pass" | "object" | ""; findings: string[] };
  journal: FolioJournalLine[];
  started_ms: number;
  updated_ms: number;
  note: string;
}

/** A settled run a kind of work names that the page's window of runs lacks, with the title of its work. */
export interface FolioNamedRun extends FolioRun {
  title: string;
}

export interface FolioCheck {
  id: string;
  project: string;
  title: string;
  command: string;
  /** When the check applies, in the backend's words. */
  trigger: string;
  passes: number;
  fails: number;
  state: "active" | "archived";
  origin: string;
}

export interface FolioLesson {
  id: string;
  project: string;
  text: string;
  ts_ms: number;
}

/** How the last runs of one kind of work compare with the ones before, in counts. */
export interface FolioProgress {
  /** `too_few`: fewer settled runs than `needed`, so nothing can be said yet. */
  verdict: "too_few" | "better" | "worse" | "same";
  settled: number;
  needed: number;
  /** Merged unchanged among the last runs; null while there are too few. */
  recent: { clean: number; of: number } | null;
  before: { clean: number; of: number } | null;
}

/** How a settled run is counted in the record. */
export type CellOutcome = "clean" | "corrected" | "closed" | "failed" | "declined";

/** One of a cell's last settled runs: enough to draw it as a mark that opens the run. */
export interface FolioCellRun {
  id: string;
  outcome: CellOutcome;
  /** When the run came to its end; 0 when the backend does not say. */
  at_ms: number;
}

/**
 * What the backend says about a cell beyond its counts: it is losing ground
 * (its recent runs went worse than the ones before, under the backend's rule)
 * or it rests (Folio starts none of this work by itself for a while). Empty
 * until the backend reports one; the page never works either out itself.
 */
export type CellStanding = "" | "losing" | "resting";

/** One kind of work in a project (a source, a kind, a level) and how its runs ended. */
export interface FolioCell {
  source: ProposalSource;
  kind: ProposalKind;
  level: FolioLevel;
  /** Runs that came to an end: the five counts below add up to it. */
  settled: number;
  /** Merged unchanged. */
  clean: number;
  /** Merged after the person changed it. */
  corrected: number;
  /** Closed or rejected. */
  closed: number;
  failed: number;
  declined: number;
  /** The median number of follow-up orders its runs needed. */
  nudges: number;
  /** At least four of its last five runs merged unchanged. */
  mastered: boolean;
  progress: FolioProgress;
  /** Its last settled runs, the newest first, five at most. */
  last: FolioCellRun[];
  standing: CellStanding;
}

/** A source the assistant starts nothing from by itself for a while. */
export interface FolioRest {
  since_ms: number;
  until_ms: number;
  /** How the three proposals in a row that began the rest ended. */
  declined: number;
  discarded: number;
}

export interface FolioSourceRecord {
  source: ProposalSource;
  proposed: number;
  started: number;
  declined: number;
  discarded: number;
  merged: number;
  /** When one of its proposals last changed: the time of its row; 0 when the backend does not say. */
  at_ms: number;
  rest: FolioRest | null;
}

/** What the assistant knows about its own work in one project: plain counts. */
export interface FolioRecord {
  project: string;
  cells: FolioCell[];
  sources: FolioSourceRecord[];
  /** The person's answers to "was it worth it?" here, per kind of goal and per kind of work. `normalizeOverview` always sets it. */
  worth: FolioWorthRecord;
}

/** The answers to "was it worth it?" on one kind of goal or kind of work: counts only. */
export interface FolioWorthCount {
  worth: number;
  not_worth: number;
  /** Every answer: a question left unanswered is not one. */
  answered: number;
  /** Fewer answers than `needed`: too few to say anything yet. */
  too_few: boolean;
  needed: number;
}

export interface FolioWorthGoal extends FolioWorthCount {
  kind: string;
  /** The kind rests until then (two "not worth it" in a row); 0 when it does not. */
  rest_until_ms: number;
}

export interface FolioWorthCell extends FolioWorthCount {
  source: string;
  kind: string;
  level: number;
}

export interface FolioWorthRecord {
  goals: FolioWorthGoal[];
  cells: FolioWorthCell[];
}

/**
 * The weekly question: was one finished piece of work worth it? `facts` name it:
 * a goal's kind, subject, numbers and end, or a merged run's title and kind of work.
 */
export interface FolioWorthQuestion {
  id: string;
  project: string;
  about: "goal" | "run";
  ref: string;
  topic: string;
  facts: {
    kind: string;
    subject: string;
    target: number;
    span: number;
    unit: string;
    state: string;
    title: string;
    source: string;
    level: number;
  };
  finished_ms: number;
  asked_ms: number;
  /** It disappears unanswered then. */
  until_ms: number;
}

/** Whether the question is on, the one the page shows (at most one), and how long a kind of goal rests. */
export interface FolioWorth {
  asking: boolean;
  question: FolioWorthQuestion | null;
  rest_days: number;
}

/** `level`: reach the next level. `source`: propose better work. `nudges`: need fewer follow-up orders. */
export type GoalKind = "level" | "source" | "nudges";
/**
 * `open`, then one end: `met`, `met_at_a_cost` (the target was reached while a guardrail fell),
 * `missed`, `given_up` (its window can no longer be filled) or `superseded` (another goal
 * replaced it).
 */
export type GoalState = "open" | "met" | "met_at_a_cost" | "missed" | "given_up" | "superseded";

/** How much of a goal's window is in (`counted`) and what its metric stands at (`value`). */
export interface FolioGoalNumbers {
  counted: number;
  value: number;
}

/** Why a goal was opened: the kind of observation and the runs or proposals behind it. */
export interface FolioGoalTrigger {
  /** `below_top_level`, `unwanted_proposals`, `many_follow_ups`; "" for a goal from before. */
  kind: string;
  runs: string[];
  proposals: string[];
}

/**
 * What the assistant expected when it opened the goal, from counts only: "expects `value` of
 * `span`; so far here `so_far.value` of `so_far.counted`". Written once, never changed.
 */
export interface FolioGoalPrediction {
  /** The goal's metric expected over its window; null when `too_few`. */
  value: number | null;
  span: number;
  /** The record it was counted from. */
  so_far: FolioGoalNumbers;
  /** The record held fewer than `needed`: too few to say. */
  too_few: boolean;
  needed: number;
}

/** A metric that must not get worse while the goal is open. */
export interface FolioGoalGuardrail {
  /** `clean_runs`, `started_proposals` (must not fall) or `median_nudges` (must not rise). */
  metric: string;
  /** What it stood at over the last `span` before the goal. */
  baseline: FolioGoalNumbers;
  /** What it stands at over the goal's window; for a goal that ended, what it ended at. */
  reading: FolioGoalNumbers;
  /** The window is full and the metric is worse than its baseline. */
  fell: boolean;
  /** The baseline held fewer than the window, so the guardrail is not judged. */
  too_few: boolean;
}

/** A goal or a lesson a goal came from. */
export interface FolioGoalParent {
  kind: "goal" | "lesson";
  id: string;
}

/** Why a goal ended. `code` is "" while it is open and for a goal from before. */
export interface FolioGoalReason {
  /**
   * `target_met`, `target_missed`, `guardrail_fell`, `project_off`, `project_gone`,
   * `source_off`, `level_fell`.
   */
  code: string;
  /** With `guardrail_fell`: the metrics that fell. */
  guardrails: string[];
  /** With `level_fell`: the id of the goal that replaced this one. */
  by: string;
}

/**
 * A measurable goal the assistant set itself, held as a bet. Its target, prediction and
 * guardrails never change after it was opened.
 */
export interface FolioGoal {
  id: string;
  project: string;
  kind: GoalKind;
  /** The level whose runs count, or the source of the proposals; "" for `nudges`. */
  subject: string;
  target: number;
  /** How many runs or proposals after the goal was opened are counted. */
  span: number;
  unit: "runs" | "proposals";
  /** The numbers it started from. */
  baseline: FolioGoalNumbers;
  state: GoalState;
  /** The numbers so far; for a settled goal, the numbers it was settled with. */
  progress: FolioGoalNumbers;
  opened_ms: number;
  settled_ms: number;
  trigger: FolioGoalTrigger;
  /** Null for a goal from before goals held a prediction. */
  prediction: FolioGoalPrediction | null;
  guardrails: FolioGoalGuardrail[];
  parents: FolioGoalParent[];
  reason: FolioGoalReason;
}

export type CapabilityState = "current" | "stale";
export type CapabilityEvidenceKind = "command" | "route" | "setting" | "page" | "doc" | "file";

/** Where a capability shows in the repository: a declaration in a file, or the file itself. */
export interface FolioCapabilityEvidence {
  kind: CapabilityEvidenceKind;
  /** The file, relative to the repository root. */
  path: string;
  /** The route, command, setting or heading as the file declares it; "" for a whole file. */
  text: string;
  /** It was not found at the revision the map was last checked at. */
  gone: boolean;
}

/** One thing a user can get done with the project today. */
export interface FolioCapability {
  id: string;
  project: string;
  /** The job in one sentence, in the user's words. */
  job: string;
  /** The part of the product it belongs to. */
  area: string;
  /** `stale`: none of its evidence was found at the last checked revision. */
  state: CapabilityState;
  /** The person worded or confirmed it; a rebuild leaves it alone. */
  edited: boolean;
  /** The last revision its evidence was seen at. */
  revision: string;
  evidence: FolioCapabilityEvidence[];
}

/** The capability map of one project that is switched on. */
export interface FolioCapabilityMap {
  project: string;
  /** The revision the map was last checked at; "" before the first look. */
  revision: string;
  /** False while reachable surfaces still wait to be sorted into jobs: the list is a part. */
  complete: boolean;
  /** How many of the collected surfaces were sorted so far. */
  surfaces: { sorted: number; of: number };
  /** How many of the listed entries are stale. */
  stale: { count: number; of: number };
  entries: FolioCapability[];
}

export interface FolioStatus {
  /** When the loop last looked; 0 before the first round. */
  at_ms: number;
  note: string;
  /** What is being built right now; "" when nothing is. */
  running: string;
  /** The coding agent the loop works with; "" when none is set. */
  seat: string;
}

export interface Investigation {
  id: string;
  project: string;
  question: string;
  state: string;
  why: string;
  finding: string;
  next: string;
  review: string;
  revision: string;
  proposal: string;
  options: string[];
  references: {ref: string; quote: string}[];
  unread: string[];
  result: {before: number; after: number; improved: boolean; path: string; head: string} | null;
}

export interface FolioOverview {
  investigations?: Investigation[];
  research_wait?: string;
  /** Per project that is switched on: what it can do today. Read-only; `normalizeOverview` always sets it. */
  capabilities?: FolioCapabilityMap[];
  paused: boolean;
  /** The person has not confirmed the choice of projects yet. */
  first_visit: boolean;
  /**
   * The project library is still being read in the background. The answer never
   * waits for it: `projects` may be empty or stale until `FolioChanged` arrives.
   */
  syncing: boolean;
  status: FolioStatus;
  projects: FolioProject[];
  /** The newest proposals. */
  proposals: FolioProposal[];
  /** The newest runs: the list, its history a whole slice of them. */
  runs: FolioRun[];
  /**
   * Apart from `runs`: every run a kind of work names among its last ones
   * (`FolioCell.last`) that `runs` lacks, however old. The list does not show
   * them; a kind of work's detail opens them. `normalizeOverview` always sets it.
   */
  named_runs?: FolioNamedRun[];
  checks: FolioCheck[];
  lessons: FolioLesson[];
  /** Per project that is switched on: what the assistant knows about its own work there. */
  record: FolioRecord[];
  /** The goals the assistant set itself, open and settled, of the projects that are switched on. */
  goals: FolioGoal[];
  /** The weekly question about worth. `normalizeOverview` always sets it. */
  worth?: FolioWorth;
}

// ------------------------------------------------------------------ reading

/** The five steps of one experiment, as the page draws them. */
export const LOOP_STEPS = ["observe", "hypothesize", "experiment", "verify", "learn"] as const;
export type LoopStep = (typeof LOOP_STEPS)[number];

const STEP_OF_STAGE: Record<RunStage, LoopStep> = {
  worktree: "experiment",
  coding: "experiment",
  judging: "verify",
  critic: "verify",
  pushing: "verify",
  review: "verify",
  landing: "learn",
  done: "learn",
};

/**
 * Where a run stands in the loop. Observing and stating the hypothesis happen
 * before a run exists, so a run is never earlier than the experiment; an
 * unknown stage reads as the experiment too.
 */
export function loopStep(stage: string): LoopStep {
  return STEP_OF_STAGE[stage as RunStage] ?? "experiment";
}

/** Whether every step of the loop is behind this run. */
export function loopDone(stage: string): boolean {
  return stage === "done";
}

const SETTLED: readonly string[] = ["merged", "closed", "failed", "declined", "stopped"];

/** A run that came to an end, however it ended. */
export function isSettled(run: Pick<FolioRun, "state">): boolean {
  return SETTLED.includes(run.state);
}

/** A proposal that asks for more than the project has shown it can carry. */
export function aboveLevel(proposal: Pick<FolioProposal, "level">, project: Pick<FolioProject, "level">): boolean {
  return proposal.level > project.level.now;
}

/** Proposals that ended without ever becoming a run: the person or the loop let them go. */
const DROPPED: readonly string[] = ["rejected", "discarded", "failed", "closed"];

export function isDropped(proposal: Pick<FolioProposal, "state" | "run">): boolean {
  return DROPPED.includes(proposal.state) && !proposal.run;
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function oneOf<T extends number>(value: unknown, allowed: readonly T[], fallback: T): T {
  return allowed.includes(value as T) ? (value as T) : fallback;
}

const MODES: readonly FolioMode[] = [1, 2, 3];
const LEVELS: readonly FolioLevel[] = [1, 2, 3, 4];

function normalizeProject(raw: Partial<FolioProject>): FolioProject {
  const activity = (raw.activity ?? {}) as Partial<FolioActivity>;
  const level = (raw.level ?? {}) as Partial<FolioProjectLevel>;
  const counts = (raw.counts ?? {}) as Partial<FolioCounts>;
  return {
    key: text(raw.key),
    name: text(raw.name) || text(raw.key),
    folder: text(raw.folder),
    repo: text(raw.repo),
    host: raw.host === "github" ? "github" : "local",
    enabled: Boolean(raw.enabled),
    choice: raw.choice === "on" || raw.choice === "off" ? raw.choice : "auto",
    active: Boolean(raw.active),
    activity: {
      commits_14d: count(activity.commits_14d),
      threads_14d: count(activity.threads_14d),
      opened_days_ago: typeof activity.opened_days_ago === "number" ? activity.opened_days_ago : null,
      score: count(activity.score),
    },
    mode: oneOf(raw.mode, MODES, 1),
    level: {
      now: oneOf(level.now, LEVELS, 1),
      settled: count(level.settled),
      merged: count(level.merged),
      clean: count(level.clean),
    },
    blocked: text(raw.blocked),
    counts: {
      proposed: count(counts.proposed),
      running: count(counts.running),
      review: count(counts.review),
      merged: count(counts.merged),
      failed: count(counts.failed),
    },
  };
}

function normalizeProposal(raw: Partial<FolioProposal>): FolioProposal {
  return {
    id: text(raw.id),
    project: text(raw.project),
    source: (text(raw.source) || "scout") as ProposalSource,
    kind: (text(raw.kind) || "chore") as ProposalKind,
    title: text(raw.title),
    why: text(raw.why),
    prompt: text(raw.prompt),
    hypothesis: text(raw.hypothesis),
    measure: text(raw.measure),
    objection: text(raw.objection),
    size: (text(raw.size) || "small") as ProposalSize,
    level: oneOf(raw.level, LEVELS, 1),
    evidence: list<unknown>(raw.evidence).map(text).filter(Boolean),
    state: (text(raw.state) || "proposed") as ProposalState,
    needs_seal: Boolean(raw.needs_seal),
    rested: Boolean(raw.rested),
    note: text(raw.note),
    run: text(raw.run),
    created_ms: count(raw.created_ms),
    updated_ms: count(raw.updated_ms),
  };
}

function normalizeRun(raw: Partial<FolioRun>): FolioRun {
  const critic = (raw.critic ?? {}) as Partial<FolioRun["critic"]>;
  const pr = raw.pr && typeof raw.pr === "object" ? (raw.pr as Partial<FolioPullRequest>) : null;
  return {
    id: text(raw.id),
    proposal: text(raw.proposal),
    project: text(raw.project),
    mode: oneOf(raw.mode, MODES, 1),
    state: (text(raw.state) || "building") as RunState,
    stage: (text(raw.stage) || "worktree") as RunStage,
    branch: text(raw.branch),
    host: raw.host === "github" ? "github" : "local",
    pr: pr
      ? {
          number: count(pr.number),
          url: text(pr.url),
          draft: Boolean(pr.draft),
          checks: text(pr.checks),
          // Older runs carry neither: left out, not filled in.
          ...(pr.checked ? { checked: text(pr.checked) } : {}),
          ...(pr.checks_url ? { checks_url: text(pr.checks_url) } : {}),
        }
      : null,
    thread: text(raw.thread),
    provider: text(raw.provider),
    agent_id: text(raw.agent_id),
    nudges: count(raw.nudges),
    tests: text(raw.tests),
    changed: list<unknown>(raw.changed).map(text).filter(Boolean),
    summary: text(raw.summary),
    critic: {
      verdict: critic.verdict === "pass" || critic.verdict === "object" ? critic.verdict : "",
      findings: list<unknown>(critic.findings).map(text).filter(Boolean),
    },
    journal: list<Partial<FolioJournalLine>>(raw.journal).map((line) => ({
      ts_ms: count(line.ts_ms),
      kind: (text(line.kind) || "note") as JournalKind,
      text: text(line.text),
    })),
    started_ms: count(raw.started_ms),
    updated_ms: count(raw.updated_ms),
    note: text(raw.note),
  };
}

function normalizeProgress(raw: Partial<FolioProgress>): FolioProgress {
  const span = (part: unknown) => {
    if (!part || typeof part !== "object") return null;
    const { clean, of } = part as { clean?: unknown; of?: unknown };
    return { clean: count(clean), of: count(of) };
  };
  const recent = span(raw.recent);
  const before = span(raw.before);
  const known = raw.verdict === "better" || raw.verdict === "worse" || raw.verdict === "same";
  return {
    // A verdict without its counts is no verdict: the page never shows one bare.
    verdict: known && recent && before ? (raw.verdict as FolioProgress["verdict"]) : "too_few",
    settled: count(raw.settled),
    needed: count(raw.needed),
    recent,
    before,
  };
}

const CELL_OUTCOMES: readonly CellOutcome[] = ["clean", "corrected", "closed", "failed", "declined"];
/** How many of a cell's last runs the map draws; the backend sends no more (`record.LAST_RUNS`). */
export const CELL_LAST_RUNS = 5;

/** A run without an id or with an outcome this build cannot draw is left out, never guessed. */
function normalizeLast(raw: unknown): FolioCellRun[] {
  return list<Partial<FolioCellRun>>(raw)
    .filter((run) => text(run?.id) !== "" && CELL_OUTCOMES.includes(run.outcome as CellOutcome))
    .slice(0, CELL_LAST_RUNS)
    .map((run) => ({ id: text(run.id), outcome: run.outcome as CellOutcome, at_ms: count(run.at_ms) }));
}

function normalizeCell(raw: Partial<FolioCell>): FolioCell {
  return {
    source: (text(raw.source) || "scout") as ProposalSource,
    kind: (text(raw.kind) || "chore") as ProposalKind,
    level: oneOf(raw.level, LEVELS, 1),
    settled: count(raw.settled),
    clean: count(raw.clean),
    corrected: count(raw.corrected),
    closed: count(raw.closed),
    failed: count(raw.failed),
    declined: count(raw.declined),
    nudges: count(raw.nudges),
    mastered: Boolean(raw.mastered),
    progress: normalizeProgress((raw.progress ?? {}) as Partial<FolioProgress>),
    last: normalizeLast(raw.last),
    standing: raw.standing === "losing" || raw.standing === "resting" ? raw.standing : "",
  };
}

function normalizeSource(raw: Partial<FolioSourceRecord>): FolioSourceRecord {
  const rest = raw.rest && typeof raw.rest === "object" ? (raw.rest as Partial<FolioRest>) : null;
  return {
    source: (text(raw.source) || "scout") as ProposalSource,
    proposed: count(raw.proposed),
    started: count(raw.started),
    declined: count(raw.declined),
    discarded: count(raw.discarded),
    merged: count(raw.merged),
    at_ms: count(raw.at_ms),
    rest: rest
      ? {
          since_ms: count(rest.since_ms),
          until_ms: count(rest.until_ms),
          declined: count(rest.declined),
          discarded: count(rest.discarded),
        }
      : null,
  };
}

function normalizeNumbers(raw: unknown): FolioGoalNumbers {
  const numbers = (raw && typeof raw === "object" ? raw : {}) as Partial<FolioGoalNumbers>;
  return { counted: count(numbers.counted), value: count(numbers.value) };
}

const GOAL_KINDS: readonly string[] = ["level", "source", "nudges"];
const GOAL_STATES: readonly string[] = ["open", "met", "met_at_a_cost", "missed", "given_up", "superseded"];

function fields(raw: unknown): Record<string, unknown> {
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
}

function texts(raw: unknown): string[] {
  return list<unknown>(raw)
    .map((item) => text(item))
    .filter(Boolean);
}

function normalizePrediction(raw: unknown): FolioGoalPrediction | null {
  const said = fields(raw);
  if (!("so_far" in said)) return null;
  const value = typeof said.value === "number" && Number.isFinite(said.value) ? said.value : null;
  return {
    value,
    span: count(said.span),
    so_far: normalizeNumbers(said.so_far),
    // A prediction without a value is never shown as an expected 0.
    too_few: said.too_few === true || value === null,
    needed: count(said.needed),
  };
}

function normalizeGuardrail(raw: unknown): FolioGoalGuardrail {
  const rail = fields(raw);
  return {
    metric: text(rail.metric),
    baseline: normalizeNumbers(rail.baseline),
    reading: normalizeNumbers(rail.reading),
    fell: rail.fell === true,
    too_few: rail.too_few === true,
  };
}

function normalizeParent(raw: unknown): FolioGoalParent {
  const parent = fields(raw);
  return { kind: parent.kind === "lesson" ? "lesson" : "goal", id: text(parent.id) };
}

function normalizeGoal(raw: Partial<FolioGoal>): FolioGoal {
  return {
    id: text(raw.id),
    project: text(raw.project),
    kind: text(raw.kind) as GoalKind,
    subject: text(raw.subject),
    target: count(raw.target),
    span: count(raw.span),
    unit: raw.unit === "proposals" ? "proposals" : "runs",
    baseline: normalizeNumbers(raw.baseline),
    state: GOAL_STATES.includes(text(raw.state)) ? (raw.state as GoalState) : "open",
    progress: normalizeNumbers(raw.progress),
    opened_ms: count(raw.opened_ms),
    settled_ms: count(raw.settled_ms),
    trigger: {
      kind: text(fields(raw.trigger).kind),
      runs: texts(fields(raw.trigger).runs),
      proposals: texts(fields(raw.trigger).proposals),
    },
    prediction: normalizePrediction(raw.prediction),
    guardrails: list<unknown>(raw.guardrails)
      .map(normalizeGuardrail)
      .filter((rail) => rail.metric),
    parents: list<unknown>(raw.parents)
      .map(normalizeParent)
      .filter((parent) => parent.id),
    reason: {
      code: text(fields(raw.reason).code),
      guardrails: texts(fields(raw.reason).guardrails),
      by: text(fields(raw.reason).by),
    },
  };
}

const EVIDENCE_KINDS: readonly string[] = ["command", "route", "setting", "page", "doc", "file"];

function normalizeCapability(raw: Partial<FolioCapability>): FolioCapability {
  return {
    id: text(raw.id),
    project: text(raw.project),
    job: text(raw.job),
    area: text(raw.area),
    state: raw.state === "stale" ? "stale" : "current",
    edited: Boolean(raw.edited),
    revision: text(raw.revision),
    evidence: list<Partial<FolioCapabilityEvidence>>(raw.evidence).map((item) => ({
      kind: (EVIDENCE_KINDS.includes(text(item.kind)) ? text(item.kind) : "file") as CapabilityEvidenceKind,
      path: text(item.path),
      text: text(item.text),
      gone: Boolean(item.gone),
    })),
  };
}

function normalizeCapabilityMap(raw: Partial<FolioCapabilityMap>): FolioCapabilityMap {
  const surfaces = (raw.surfaces ?? {}) as Partial<FolioCapabilityMap["surfaces"]>;
  const stale = (raw.stale ?? {}) as Partial<FolioCapabilityMap["stale"]>;
  return {
    project: text(raw.project),
    revision: text(raw.revision),
    complete: Boolean(raw.complete),
    surfaces: { sorted: count(surfaces.sorted), of: count(surfaces.of) },
    stale: { count: count(stale.count), of: count(stale.of) },
    entries: list<Partial<FolioCapability>>(raw.entries).map(normalizeCapability),
  };
}

function normalizeWorthCount(raw: Record<string, unknown>): FolioWorthCount {
  return {
    worth: count(raw.worth),
    not_worth: count(raw.not_worth),
    answered: count(raw.answered),
    too_few: raw.too_few !== false,
    needed: count(raw.needed),
  };
}

function normalizeWorthRecord(raw: unknown): FolioWorthRecord {
  const data = fields(raw);
  return {
    goals: list<unknown>(data.goals).map((row) => {
      const known = fields(row);
      return { kind: text(known.kind), ...normalizeWorthCount(known), rest_until_ms: count(known.rest_until_ms) };
    }),
    cells: list<unknown>(data.cells).map((row) => {
      const known = fields(row);
      return { source: text(known.source), kind: text(known.kind), level: count(known.level), ...normalizeWorthCount(known) };
    }),
  };
}

function normalizeWorthQuestion(raw: unknown): FolioWorthQuestion | null {
  const data = fields(raw);
  if (!text(data.id)) return null;
  const facts = fields(data.facts);
  return {
    id: text(data.id),
    project: text(data.project),
    about: data.about === "goal" ? "goal" : "run",
    ref: text(data.ref),
    topic: text(data.topic),
    facts: {
      kind: text(facts.kind),
      subject: text(facts.subject),
      target: count(facts.target),
      span: count(facts.span),
      unit: text(facts.unit),
      state: text(facts.state),
      title: text(facts.title),
      source: text(facts.source),
      level: count(facts.level),
    },
    finished_ms: count(data.finished_ms),
    asked_ms: count(data.asked_ms),
    until_ms: count(data.until_ms),
  };
}

/** The weekly question as the page reads it: on unless the person switched it off. */
export function normalizeWorth(raw: unknown): FolioWorth {
  const data = fields(raw);
  return { asking: data.asking !== false, question: normalizeWorthQuestion(data.question), rest_days: count(data.rest_days) };
}

/** The overview with every list and every nested record present. */
export function normalizeOverview(raw: unknown): FolioOverview {
  const data = (raw && typeof raw === "object" ? raw : {}) as Partial<FolioOverview>;
  const status = (data.status ?? {}) as Partial<FolioStatus>;
  return {
    paused: Boolean(data.paused),
    investigations: list<Partial<Investigation>>(data.investigations).map((row) => ({
      id: text(row.id), project: text(row.project), question: text(row.question), state: text(row.state),
      why: text(row.why), finding: text(row.finding), review: text(row.review), next: text(row.next),
      proposal: text(row.proposal), revision: text(row.revision),
      options: list<string>(row.options).map(text), unread: list<string>(row.unread).map(text),
      references: list<Investigation["references"][number]>(row.references).map((r) => ({ ref: text(r.ref), quote: text(r.quote) })),
      result: row.result ?? null,
    })),
    research_wait: text(data.research_wait),
    capabilities: list<Partial<FolioCapabilityMap>>(data.capabilities).map(normalizeCapabilityMap),
    first_visit: Boolean(data.first_visit),
    syncing: Boolean(data.syncing),
    status: {
      at_ms: count(status.at_ms),
      note: text(status.note),
      running: text(status.running),
      seat: text(status.seat),
    },
    projects: list<Partial<FolioProject>>(data.projects).map(normalizeProject),
    proposals: list<Partial<FolioProposal>>(data.proposals).map(normalizeProposal),
    runs: list<Partial<FolioRun>>(data.runs).map(normalizeRun),
    named_runs: list<Partial<FolioNamedRun>>(data.named_runs).map((run) => ({ ...normalizeRun(run), title: text(run.title) })),
    checks: list<Partial<FolioCheck>>(data.checks).map((check) => ({
      id: text(check.id),
      project: text(check.project),
      title: text(check.title),
      command: text(check.command),
      trigger: text(check.trigger),
      passes: count(check.passes),
      fails: count(check.fails),
      state: check.state === "archived" ? "archived" : "active",
      origin: text(check.origin),
    })),
    lessons: list<Partial<FolioLesson>>(data.lessons).map((lesson) => ({
      id: text(lesson.id),
      project: text(lesson.project),
      text: text(lesson.text),
      ts_ms: count(lesson.ts_ms),
    })),
    record: list<Partial<FolioRecord>>(data.record).map((known) => ({
      project: text(known.project),
      cells: list<Partial<FolioCell>>(known.cells).map(normalizeCell),
      sources: list<Partial<FolioSourceRecord>>(known.sources).map(normalizeSource),
      worth: normalizeWorthRecord(known.worth),
    })),
    // A goal of a kind this page has no sentence for is left out, not shown as a riddle.
    goals: list<Partial<FolioGoal>>(data.goals)
      .map(normalizeGoal)
      .filter((goal) => GOAL_KINDS.includes(goal.kind)),
    worth: normalizeWorth(data.worth),
  };
}

// ------------------------------------------------------------------ calling

export class FolioApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "FolioApiError";
  }
}

const BASE = "/api/folio";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) detail = body.detail;
    } catch {
      /* not JSON: the status line is all there is to say */
    }
    throw new FolioApiError(detail, res.status);
  }
  // An action may answer with nothing at all; that is still a success.
  const body = await res.text();
  return (body ? JSON.parse(body) : null) as T;
}

function send<T>(method: "POST" | "PUT", path: string, body: unknown = {}): Promise<T> {
  return call<T>(path, { method, body: JSON.stringify(body) });
}

const id = encodeURIComponent;

export const folioApi = {
  overview: (signal?: AbortSignal) => call<unknown>("", { signal }).then(normalizeOverview),
  /** Switch a project on or off, hand the choice back (`auto`), or set its mode. */
  setProject: (key: string, patch: { choice?: FolioChoice; mode?: FolioMode }) =>
    send<FolioProject>("PUT", `/projects/${id(key)}`, patch),
  /** The person has seen the choice of projects and agrees with it. */
  confirm: () => send<unknown>("POST", "/confirm"),
  pause: (paused: boolean) => send<unknown>("POST", "/pause", { paused }),
  /** The person's own idea, as a proposal of its own. */
  propose: (project: string, title: string, prompt: string) =>
    send<FolioProposal>("POST", "/proposals", { project, title, prompt }),
  /** Approve a proposal: its run is queued. */
  seal: (proposal: string) => send<unknown>("POST", `/proposals/${id(proposal)}/seal`),
  discard: (proposal: string, note = "") =>
    send<unknown>("POST", `/proposals/${id(proposal)}/discard`, note ? { note } : {}),
  /** Merge a run that waits for review. */
  approve: (run: string) => send<unknown>("POST", `/runs/${id(run)}/approve`),
  /** A follow-up order to the coding agent. */
  requestChanges: (run: string, order: string) => send<unknown>("POST", `/runs/${id(run)}/changes`, { text: order }),
  /** Close the pull request and delete the branch. */
  reject: (run: string) => send<unknown>("POST", `/runs/${id(run)}/reject`),
  stop: (run: string) => send<unknown>("POST", `/runs/${id(run)}/stop`),
  diff: (run: string, signal?: AbortSignal) => call<unknown>(`/runs/${id(run)}/diff`, { signal }).then(normalizeDiff),
  /** Look for new work in a project now. */
  scout: (project: string) => send<unknown>("POST", "/scout", { project }),
  /** The person's answer to the weekly question, and their sentence, kept word for word. */
  answerWorth: (question: string, answer: "worth" | "not_worth", note = "") =>
    send<unknown>("POST", "/worth", { question, answer, note }).then(normalizeWorth),
  /** The person's switch for the weekly question. */
  askWorth: (asking: boolean) => send<unknown>("POST", "/worth", { asking }).then(normalizeWorth),
};
