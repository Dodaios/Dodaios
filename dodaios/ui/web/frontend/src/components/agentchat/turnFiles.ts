/** One file a turn changed: `path` within `folder`, the root of its checkout. */
export interface TurnFile {
  path: string;
  folder: string;
  added: number | null;
  removed: number | null;
}

export interface TurnFiles {
  files: TurnFile[];
  /** Files an editing tool wrote whose change is gone again (full paths). */
  undone: string[];
  /** The agent may have changed more than Git could tie to this turn. */
  partial: boolean;
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const count = (value: unknown): number | null => (typeof value === "number" ? value : null);

/** The payload of a `turn_files` event. */
export function parseTurnFiles(payload: Record<string, unknown>): TurnFiles {
  const files = Array.isArray(payload.files) ? (payload.files as Record<string, unknown>[]) : [];
  return {
    files: files.map((file) => ({
      path: text(file.path), folder: text(file.folder), added: count(file.added), removed: count(file.removed),
    })),
    undone: Array.isArray(payload.undone) ? payload.undone.map(text) : [],
    partial: payload.partial === true,
  };
}
