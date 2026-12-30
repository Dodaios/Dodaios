/**
 * Folio's small wording helpers: a backend word turned into the page's word,
 * and the two ways the page writes a moment in time.
 */
import {
  aboveLevel,
  type FolioCell,
  type FolioCheck,
  type FolioGoal,
  type FolioLesson,
  type FolioOverview,
  type FolioProject,
  type FolioProposal,
  type FolioRecord,
  type FolioRun,
  type FolioSourceRecord,
} from "@/lib/folioApi";
import type { FolioWorth, FolioWorthQuestion } from "@/lib/folioWorth";

export type Translate = (key: string) => string;

/**
 * The page's word for a value the backend sends (`folio.<group>.<value>`). A
 * value this build has no word for is shown as it came, so a newer backend
 * reads a little raw instead of printing a key.
 */
export function word(t: Translate, group: string, value: string): string {
  if (!value) return "";
  const key = `folio.${group}.${value}`;
  const found = t(key);
  return found === key ? value : found;
}

/** A word that begins a sentence elsewhere ("from an open issue", "open") as a title: with a capital. */
export function capital(text: string, locale: string): string {
  return text.charAt(0).toLocaleUpperCase(locale) + text.slice(1);
}

/** A journal line's time: the clock today, the day and the clock before that. */
export function inkTime(ms: number, locale: string, now = Date.now()): string {
  if (!ms) return "";
  const date = new Date(ms);
  const sameDay = new Date(now).toDateString() === date.toDateString();
  const clock = date.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return clock;
  return `${date.toLocaleDateString(locale, { day: "numeric", month: "short" })}, ${clock}`;
}

/** A chronicle entry's day. */
export function inkDay(ms: number, locale: string): string {
  if (!ms) return "";
  return new Date(ms).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" });
}

/** What one project holds, cut out of the overview once. */
export interface ProjectPage {
  investigations: NonNullable<FolioOverview["investigations"]>;
  project: FolioProject;
  /** Proposals that still wait: for the seal, or sealed and queued. */
  proposals: FolioProposal[];
  building: FolioRun[];
  review: FolioRun[];
  settled: FolioRun[];
  /** Settled runs a kind of work names that the page's window of runs lacks: no row of the list, a kind of work's detail opens them. */
  named: FolioRun[];
  /** Proposals that ended without ever becoming a run. */
  dropped: FolioProposal[];
  titles: ReadonlyMap<string, string>;
  /** The kind of work of every proposal the page holds, by proposal id. */
  kinds: ReadonlyMap<string, string>;
  /** The level of every proposal the page holds, by proposal id. */
  levels: ReadonlyMap<string, number>;
  checks: FolioCheck[];
  lessons: FolioLesson[];
  /** The goals the assistant set itself here, open and settled. */
  goals: FolioGoal[];
  /** What it knows about its own work here; undefined when the backend sent none. */
  record: FolioRecord | undefined;
  /** The weekly question about worth when it is about this project's work; null otherwise. */
  worth: FolioWorthQuestion | null;
  /** Whether the question is on (all projects share the switch). */
  asking: Pick<FolioWorth, "asking">;
}

export function projectPage(data: FolioOverview, project: FolioProject): ProjectPage {
  const proposals = data.proposals.filter((p) => p.project === project.key);
  const runs = data.runs.filter((r) => r.project === project.key);
  const named = (data.named_runs ?? []).filter((r) => r.project === project.key);
  const ended = ["merged", "closed", "failed", "declined", "stopped"];
  return {
    project,
    investigations: (data.investigations ?? []).filter((row) => row.project === project.key),
    proposals: proposals
      .filter((p) => p.state === "proposed" || p.state === "queued")
      .sort((a, b) => Number(b.needs_seal) - Number(a.needs_seal) || b.created_ms - a.created_ms),
    building: runs.filter((r) => r.state === "building").sort((a, b) => b.updated_ms - a.updated_ms),
    review: runs.filter((r) => r.state === "review").sort((a, b) => b.updated_ms - a.updated_ms),
    settled: runs.filter((r) => ended.includes(r.state)).sort((a, b) => b.updated_ms - a.updated_ms),
    named,
    dropped: proposals.filter((p) => ["rejected", "discarded", "failed", "closed"].includes(p.state) && !p.run),
    // A named run's work is older than the page's proposals: its title comes with the run.
    titles: new Map([...named.map((run): [string, string] => [run.proposal, run.title]), ...data.proposals.map((p): [string, string] => [p.id, p.title])]),
    kinds: new Map(data.proposals.map((p) => [p.id, p.kind as string])),
    levels: new Map(data.proposals.map((p) => [p.id, p.level as number])),
    checks: data.checks.filter((check) => check.project === project.key),
    // An archived lesson no longer reaches a coding agent; the page lists the lessons that do.
    lessons: data.lessons.filter((lesson) => lesson.project === project.key && lesson.state !== "archived"),
    goals: data.goals.filter((goal) => goal.project === project.key),
    record: data.record.find((known) => known.project === project.key),
    worth: data.worth?.question?.project === project.key ? data.worth.question : null,
    asking: { asking: data.worth?.asking ?? true },
  };
}

/**
 * How much in a project waits for the person: the rows of its "Needs you" (work
 * to review, the weekly question about worth, proposals to approve), counted by
 * the same rule that lists them, so the tab and the list never disagree.
 */
export function waitingFor(data: FolioOverview, project: FolioProject): number {
  return needsYou(projectPage(data, project)).length;
}

/** What a row in the list stands for; a click opens its detail over the list. */
export type InboxItem =
  | { key: string; type: "research"; investigation: ProjectPage["investigations"][number] }
  | { key: string; type: "review"; run: FolioRun }
  | { key: string; type: "proposal"; proposal: FolioProposal }
  | { key: string; type: "work"; run: FolioRun }
  | { key: string; type: "past"; run?: FolioRun; proposal?: FolioProposal }
  | { key: string; type: "goal"; goal: FolioGoal }
  /** One cell of the record; `shared` when another source has the same kind and level. */
  | { key: string; type: "cell"; cell: FolioCell; shared: boolean }
  | { key: string; type: "source"; source: FolioSourceRecord }
  | { key: string; type: "check"; check: FolioCheck }
  | { key: string; type: "lesson"; lesson: FolioLesson }
  /** The weekly question: was a finished piece of work worth it? */
  | { key: string; type: "worth"; question: FolioWorthQuestion };

export type InboxGroup = "needs" | "work" | "ideas" | "past" | "learned";

export interface Inbox {
  groups: { id: InboxGroup; items: InboxItem[] }[];
  /** Every item in list order. */
  all: InboxItem[];
}

/** A proposal waits for the person: the mode or the level says so, and it is not queued yet. */
export function waitsForSeal(proposal: FolioProposal, project: FolioProject): boolean {
  return proposal.state !== "queued" && (proposal.needs_seal || aboveLevel(proposal, project));
}

/** The kind of work a row belongs to; "" for a row that has none (research, a goal, a check, a lesson, a source). */
export function kindOf(item: InboxItem, page: ProjectPage): string {
  switch (item.type) {
    case "proposal":
      return item.proposal.kind;
    case "review":
    case "work":
      return page.kinds.get(item.run.proposal) ?? "";
    case "past":
      return item.proposal?.kind ?? (item.run ? (page.kinds.get(item.run.proposal) ?? "") : "");
    case "cell":
      return item.cell.kind;
    case "worth":
      return item.question.about === "run" ? item.question.facts.kind : "";
    default:
      return "";
  }
}

/**
 * The time a row shows at the end of its line, and the one its section is
 * sorted by: 0 where the backend says none (a check, a research question).
 */
export function timeOf(item: InboxItem): number {
  switch (item.type) {
    case "review":
    case "work":
      return item.run.updated_ms;
    case "proposal":
      return item.proposal.created_ms;
    case "past":
      return item.run?.updated_ms ?? item.proposal?.updated_ms ?? 0;
    case "goal":
      return item.goal.settled_ms || item.goal.opened_ms;
    case "cell":
      return item.cell.last[0]?.at_ms ?? 0;
    case "source":
      return item.source.at_ms || item.source.rest?.since_ms || 0;
    case "lesson":
      return item.lesson.ts_ms;
    case "worth":
      return item.question.asked_ms;
    case "research":
    case "check":
      return 0;
  }
}

/** The newest first; rows without a time keep their order, after the others. */
const newestFirst = (items: InboxItem[]) => [...items].sort((a, b) => timeOf(b) - timeOf(a));

/** What waits for the person in a project: work to review, the weekly question about worth, proposals to approve. */
function needsYou(page: ProjectPage): InboxItem[] {
  return [
    ...page.review.map((run): InboxItem => ({ key: `review:${run.id}`, type: "review", run })),
    // The weekly question about worth is an ordinary row; the backend never sends it while work waits for review.
    ...(page.worth ? [{ key: `worth:${page.worth.id}`, type: "worth", question: page.worth } satisfies InboxItem] : []),
    ...page.proposals
      .filter((p) => waitsForSeal(p, page.project))
      .map((proposal): InboxItem => ({ key: `proposal:${proposal.id}`, type: "proposal", proposal })),
  ];
}

/**
 * The page's list: what needs the person first (work to review, the weekly
 * question about worth, proposals to approve), then the pull requests in work, the ideas (research and proposals
 * that come next), what is done, and what the assistant learned: its goals,
 * what it knows about each kind of work, where its proposals come from, its
 * checks and its lessons. With a `kind`, only the rows of that kind of work.
 * Inside every section the newest row stands first, by the time its line ends with.
 */
export function inbox(page: ProjectPage, kind = ""): Inbox {
  const needs = needsYou(page);
  const ideas: InboxItem[] = [
    ...page.investigations.map((investigation): InboxItem => ({ key: `research:${investigation.id}`, type: "research", investigation })),
    ...page.proposals
      .filter((p) => !waitsForSeal(p, page.project))
      .map((proposal): InboxItem => ({ key: `proposal:${proposal.id}`, type: "proposal", proposal })),
  ];
  const work = page.building.map((run): InboxItem => ({ key: `work:${run.id}`, type: "work", run }));
  const past: InboxItem[] = [
    ...page.settled.map((run): InboxItem => ({ key: `past:run:${run.id}`, type: "past", run })),
    ...page.dropped.map((proposal): InboxItem => ({ key: `past:proposal:${proposal.id}`, type: "past", proposal })),
  ];
  const cells = (page.record?.cells ?? []).filter((cell) => cell.settled > 0);
  const learned: InboxItem[] = [
    ...page.goals.map((goal): InboxItem => ({ key: `goal:${goal.id}`, type: "goal", goal })),
    ...cells.map(
      (cell): InboxItem => ({
        key: `cell:${cell.source}:${cell.kind}:${cell.level}`,
        type: "cell",
        cell,
        shared: cells.some((other) => other !== cell && other.kind === cell.kind && other.level === cell.level),
      }),
    ),
    // Where the proposals come from: every source, with what became of its proposals.
    ...(page.record?.sources ?? []).map((source): InboxItem => ({ key: `source:${source.source}`, type: "source", source })),
    // The checks in use first; an archived one stays readable under them.
    ...[...page.checks]
      .sort((a, b) => Number(a.state === "archived") - Number(b.state === "archived"))
      .map((check): InboxItem => ({ key: `check:${check.id}`, type: "check", check })),
    ...[...page.lessons].sort((a, b) => b.ts_ms - a.ts_ms).map((lesson): InboxItem => ({ key: `lesson:${lesson.id}`, type: "lesson", lesson })),
  ];
  const only = (items: InboxItem[]) => newestFirst(kind ? items.filter((item) => kindOf(item, page) === kind) : items);
  const groups: Inbox["groups"] = [
    { id: "needs", items: only(needs) },
    { id: "work", items: only(work) },
    { id: "ideas", items: only(ideas) },
    { id: "past", items: only(past) },
    { id: "learned", items: only(learned) },
  ];
  return { groups, all: groups.flatMap((group) => group.items) };
}

/**
 * What a key opens: a row of the list or, for a run a kind of work names that
 * the page's window lacks, its entry of the history; null once it is gone.
 */
export function itemOf(page: ProjectPage, key: string): InboxItem | null {
  const row = inbox(page).all.find((item) => item.key === key);
  if (row) return row;
  const run = page.named.find((known) => `past:run:${known.id}` === key);
  return run ? { key, type: "past", run } : null;
}

/** The kinds of work that occur in a project, in the page's order; a kind it has no word for follows them. */
export function projectKinds(page: ProjectPage): string[] {
  const known = ["fix", "test", "feature", "prototype", "exploration", "chore"];
  const found = new Set(inbox(page).all.map((item) => kindOf(item, page)).filter(Boolean));
  return [...known.filter((kind) => found.has(kind)), ...[...found].filter((kind) => !known.includes(kind)).sort()];
}
