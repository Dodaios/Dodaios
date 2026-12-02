/**
 * Folio's small wording helpers: a backend word turned into the page's word,
 * and the two ways the page writes a moment in time.
 */
import type { FolioGoal, FolioOverview, FolioProject, FolioProposal, FolioRecord, FolioRun } from "@/lib/folioApi";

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
