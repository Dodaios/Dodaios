/**
 * A project's charter, as `/api/folio/projects/{key}/charter` answers it
 * (dodaios/folio/charter.py, docs/folio.md "The charter").
 *
 * Five short lists per project. The assistant drafts them from the project's
 * own files; every drafted line carries the file and the passage it rests on.
 * Nothing is in force until the person confirms it, and what they change later
 * waits for their confirmation again (`state: "amendment"`).
 */
import { FolioApiError } from "@/lib/folioApi";

export const CHARTER_SECTIONS = ["audience", "jobs", "principles", "limits", "not"] as const;
export type CharterSection = (typeof CHARTER_SECTIONS)[number];

/** `none`: nothing yet. `draft`: waits, nothing in force. `amendment`: changes wait, the confirmed charter stays in force. */
export type CharterState = "none" | "draft" | "confirmed" | "amendment";

export interface CharterLine {
  id: string;
  text: string;
  /** Who the line is by: drafted from a file, or written or reworded by the person. */
  by: "folio" | "person";
  /** The file and the passage a drafted line rests on; empty for a line of the person's own. */
  file: string;
  quote: string;
  /** In an amendment: what confirming would change about this line. */
  change: "" | "new" | "changed";
  /** When the line got its present words; 0 for a line stored before lines had a time. */
  at_ms: number;
}

export interface Charter {
  project: string;
  state: CharterState;
  in_force: boolean;
  /** What was read; sent back with every change so a charter that moved meanwhile is not touched. */
  stamp: number;
  revision: string;
  confirmed_ms: number;
  drafted_ms: number;
  /** When what waits for the person was made (a draft, their edits, an amendment); 0 when nothing waits. */
  changed_ms: number;
  sections: Record<CharterSection, CharterLine[]>;
  /** In an amendment: confirmed lines that confirming would remove. */
  removed: Record<CharterSection, CharterLine[]>;
  /** Kinds of file the last draft looked for and did not find. */
  missing: string[];
  /** Lines the last draft wrote, and how many of them kept their place: "kept of drafted". */
  drafted: number;
  kept: number;
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) ? value : 0);

function lines(raw: unknown): CharterLine[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === "object")
    .map((row) => ({
      id: text(row.id),
      text: text(row.text),
      by: row.by === "person" ? "person" : "folio",
      file: text(row.file),
      quote: text(row.quote),
      change: row.change === "new" || row.change === "changed" ? row.change : "",
      at_ms: count(row.at_ms),
    }));
}

function lists(raw: unknown): Record<CharterSection, CharterLine[]> {
  const data = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return Object.fromEntries(CHARTER_SECTIONS.map((section) => [section, lines(data[section])])) as Record<
    CharterSection,
    CharterLine[]
  >;
}

export function normalizeCharter(raw: unknown): Charter {
  const data = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const state = text(data.state);
  return {
    project: text(data.project),
    state: state === "draft" || state === "confirmed" || state === "amendment" ? state : "none",
    in_force: Boolean(data.in_force),
    stamp: count(data.stamp),
    revision: text(data.revision),
    confirmed_ms: count(data.confirmed_ms),
    drafted_ms: count(data.drafted_ms),
    changed_ms: count(data.changed_ms),
    sections: lists(data.sections),
    removed: lists(data.removed),
    missing: Array.isArray(data.missing) ? data.missing.filter((kind): kind is string => typeof kind === "string") : [],
    drafted: count(data.drafted),
    kept: count(data.kept),
  };
}

async function call(project: string, path: string, method: "GET" | "POST" | "PUT", body?: unknown, signal?: AbortSignal) {
  const res = await fetch(`/api/folio/projects/${encodeURIComponent(project)}/charter${path}`, {
    method,
    signal,
    ...(body === undefined ? {} : { body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }),
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const answer = (await res.json()) as { detail?: unknown };
      if (typeof answer.detail === "string" && answer.detail.trim()) detail = answer.detail;
    } catch {
      /* not JSON: the status line is all there is to say */
    }
    throw new FolioApiError(detail, res.status);
  }
  return normalizeCharter(await res.json());
}

/** A line as the person sends it: its id when it was there before, and its words. */
export type CharterDraftLine = Pick<CharterLine, "id" | "text">;

export const folioCharterApi = {
  read: (project: string, signal?: AbortSignal) => call(project, "", "GET", undefined, signal),
  /** Ask for a draft from the project's files now. One model call; it is in force for nothing. */
  draft: (project: string) => call(project, "/draft", "POST", {}),
  /** The person's own version of the lists. It waits for their confirmation. */
  save: (project: string, seen: number, sections: Record<CharterSection, CharterDraftLine[]>) =>
    call(project, "", "PUT", { seen, sections }),
  confirm: (project: string, seen: number) => call(project, "/confirm", "POST", { seen }),
  discard: (project: string, seen: number) => call(project, "/discard", "POST", { seen }),
};
