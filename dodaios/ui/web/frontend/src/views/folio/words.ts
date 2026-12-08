/**
 * Folio's small wording helpers: a backend word turned into the page's word,
 * and the two ways the page writes a moment in time.
 */
import {
  aboveLevel,
  type FolioGoal,
  type FolioOverview,
  type FolioProject,
  type FolioProposal,
  type FolioRecord,
  type FolioRun,
} from "@/lib/folioApi";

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
  /** Proposals that ended without ever becoming a run. */
  dropped: FolioProposal[];
  titles: ReadonlyMap<string, string>;
  /** The goals the assistant set itself here, open and settled. */
  goals: FolioGoal[];
  /** What it knows about its own work here; undefined when the backend sent none. */
  record: FolioRecord | undefined;
}

export function projectPage(data: FolioOverview, project: FolioProject): ProjectPage {
  const proposals = data.proposals.filter((p) => p.project === project.key);
  const runs = data.runs.filter((r) => r.project === project.key);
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
    dropped: proposals.filter((p) => ["rejected", "discarded", "failed", "closed"].includes(p.state) && !p.run),
    titles: new Map(data.proposals.map((p) => [p.id, p.title])),
    goals: data.goals.filter((goal) => goal.project === project.key),
    record: data.record.find((known) => known.project === project.key),
  };
}

/** How much in a project waits for the person: seals to give and work to review. */
export function waitingFor(data: FolioOverview, key: string): number {
  const seals = data.proposals.filter((p) => p.project === key && p.state === "proposed" && p.needs_seal).length;
  const reviews = data.runs.filter((r) => r.project === key && r.state === "review").length;
  return seals + reviews;
}

/** What a row in the list stands for; the reading pane shows the matching detail. */
export type InboxItem =
  | { key: string; type: "research"; investigation: ProjectPage["investigations"][number] }
  | { key: string; type: "review"; run: FolioRun }
  | { key: string; type: "proposal"; proposal: FolioProposal }
  | { key: string; type: "work"; run: FolioRun }
  | { key: string; type: "past"; run?: FolioRun; proposal?: FolioProposal }
  | { key: string; type: "goals" }
  | { key: string; type: "record" }
  | { key: string; type: "learned" };

export type InboxGroup = "research" | "needs" | "next" | "work" | "past" | "learned";

export interface Inbox {
  groups: { id: InboxGroup; items: InboxItem[] }[];
  /** Every item in list order, for the first selection and the fallback after an item leaves. */
  all: InboxItem[];
}

/** A proposal waits for the person: the mode or the level says so, and it is not queued yet. */
export function waitsForSeal(proposal: FolioProposal, project: FolioProject): boolean {
  return proposal.state !== "queued" && (proposal.needs_seal || aboveLevel(proposal, project));
}

/**
 * The page's list: what needs the person first (work to review, proposals to
 * approve), then what comes next, what is in work, what is done, and what the
 * assistant learned. The order inside a group is the page's order, unchanged.
 */
export function inbox(page: ProjectPage): Inbox {
  const needs: InboxItem[] = [
    ...page.review.map((run): InboxItem => ({ key: `review:${run.id}`, type: "review", run })),
    ...page.proposals
      .filter((p) => waitsForSeal(p, page.project))
      .map((proposal): InboxItem => ({ key: `proposal:${proposal.id}`, type: "proposal", proposal })),
  ];
  const next = page.proposals
    .filter((p) => !waitsForSeal(p, page.project))
    .map((proposal): InboxItem => ({ key: `proposal:${proposal.id}`, type: "proposal", proposal }));
  const work = page.building.map((run): InboxItem => ({ key: `work:${run.id}`, type: "work", run }));
  const past: InboxItem[] = [
    ...page.settled.map((run) => ({ ts: run.updated_ms, item: { key: `past:run:${run.id}`, type: "past", run } as InboxItem })),
    ...page.dropped.map((proposal) => ({
      ts: proposal.updated_ms,
      item: { key: `past:proposal:${proposal.id}`, type: "past", proposal } as InboxItem,
    })),
  ]
    .sort((a, b) => b.ts - a.ts)
    .map((entry) => entry.item);
  // What the assistant learns: the goals it set itself, what it knows about its own work, its checks and lessons.
  const learned: InboxItem[] = [
    { key: "goals", type: "goals" },
    { key: "record", type: "record" },
    { key: "learned", type: "learned" },
  ];
  const groups: Inbox["groups"] = [
    { id: "needs", items: needs },
    { id: "research", items: page.investigations.map((investigation) => ({
      key: `research:${investigation.id}`, type: "research", investigation,
    })) },
    { id: "next", items: next },
    { id: "work", items: work },
    { id: "past", items: past },
    { id: "learned", items: learned },
  ];
  return { groups, all: groups.flatMap((group) => group.items) };
}
