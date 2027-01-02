/**
 * Types and normalizer for `GET /api/folio/runs/{id}/diff`.
 */

export interface FolioDiffFile {
  path: string;
  status: string;
  additions: number;
  deletions: number;
}

export interface FolioDiffCommit {
  sha: string;
  short_sha: string;
  subject: string;
  author: string;
  ts_ms: number;
}

export interface FolioDiff {
  files: FolioDiffFile[];
  /** One unified diff over every file. */
  patch: string;
  truncated: boolean;
  base?: string;
  head?: string;
  commits?: FolioDiffCommit[];
}

const text = (v: unknown, fallback = ""): string => (typeof v === "string" ? v : fallback);
const count = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const list = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);

export function normalizeDiff(raw: unknown): FolioDiff {
  const data = (raw && typeof raw === "object" ? raw : {}) as Partial<FolioDiff>;
  return {
    files: list<Partial<FolioDiffFile>>(data.files).map((file) => ({
      path: text(file.path),
      status: text(file.status),
      additions: count(file.additions),
      deletions: count(file.deletions),
    })),
    patch: text(data.patch),
    truncated: Boolean(data.truncated),
    base: text(data.base),
    head: text(data.head),
    commits: list<Partial<FolioDiffCommit>>(data.commits)
      .map((commit) => ({
        sha: text(commit.sha),
        short_sha: text(commit.short_sha) || text(commit.sha).slice(0, 7),
        subject: text(commit.subject),
        author: text(commit.author),
        ts_ms: count(commit.ts_ms),
      }))
      .filter((commit) => Boolean(commit.sha || commit.subject)),
  };
}
