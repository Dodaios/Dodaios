import type { OutputKind } from "./evidence";

export type District = "summit" | "valley" | "harbor";
export type Stage = "planned" | "active" | "review" | "complete";

export interface Plot {
  id: string;
  district: District;
  x: number;
  z: number;
}

export const plots: Plot[] = (["summit", "valley", "harbor"] as const).flatMap((district, index) =>
  [-11, 11].map((x, side) => ({
    id: district + "-" + side, district, x, z: [-48, 0, 50][index],
  })),
);

export interface ReceiptRef {
  sessionId: string;
  outputId: string;
  kind?: OutputKind;
}

export interface Placement {
  plotId: string;
  projectId: string;
  name: string;
  builtAt: number;
  milestone?: ReceiptRef & { readable?: true };
}

const storageKey = "dodaios.alpine.placements.v1";

const kinds: readonly OutputKind[] = ["change", "check", "document", "image", "model", "page"];

export function isOutputKind(value: unknown): value is OutputKind {
  return kinds.some(kind => kind === value);
}

function storedMilestone(value: unknown): Placement["milestone"] {
  if (!value || typeof value !== "object") return undefined;
  const ref = value as Record<string, unknown>;
  if (typeof ref.sessionId !== "string" || !ref.sessionId || typeof ref.outputId !== "string" || !ref.outputId) return undefined;
  return {
    sessionId: ref.sessionId, outputId: ref.outputId,
    ...(isOutputKind(ref.kind) ? { kind: ref.kind } : {}),
    ...(ref.readable === true && ref.kind !== "check" ? { readable: true } : {}),
  };
}

export function readPlacements(): Placement[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    if (!Array.isArray(saved)) return [];
    const seen = new Set<string>();
    return saved.flatMap((p): Placement[] => {
      if (!p || typeof p.projectId !== "string" || typeof p.name !== "string" ||
          !Number.isFinite(p.builtAt) || !plots.some(plot => plot.id === p.plotId) || seen.has(p.plotId)) return [];
      seen.add(p.plotId);
      const milestone = storedMilestone(p.milestone);
      return [{ plotId: p.plotId, projectId: p.projectId, name: p.name, builtAt: p.builtAt, ...(milestone ? { milestone } : {}) }];
    });
  } catch {
    // Invalid or unavailable storage starts an empty view; writes report failure to the user.
    return [];
  }
}

export async function placeProject(placement: Placement): Promise<Placement[]> {
  const write = () => {
    const saved = readPlacements();
    if (saved.some(p => p.plotId === placement.plotId || p.projectId === placement.projectId)) return saved;
    const next = [...saved, placement];
    localStorage.setItem(storageKey, JSON.stringify(next));
    return next;
  };
  return navigator.locks ? navigator.locks.request(storageKey, write) : write();
}

/** Once a verified deliverable commissioned a site, a new order may use the
 * building again. Persist only its reference; re-open content from its source. */
export async function commissionSite(plotId: string, projectId: string, milestone: NonNullable<Placement["milestone"]>, previousId?: string) {
  const write = () => {
    const saved = readPlacements();
    const site = saved.find(p => p.plotId === plotId && p.projectId === projectId);
    if (!site || site.milestone?.outputId !== previousId) return saved;
    // Older verified receipts have no saved kind. Enrich only the same receipt.
    if (site.milestone?.readable && (site.milestone.kind || !milestone.kind ||
      site.milestone.sessionId !== milestone.sessionId || site.milestone.outputId !== milestone.outputId)) return saved;
    site.milestone = milestone;
    localStorage.setItem(storageKey, JSON.stringify(saved));
    return saved;
  };
  return navigator.locks ? navigator.locks.request(storageKey, write) : write();
}

export function watchPlacements(listener: () => void): () => void {
  const changed = (event: StorageEvent) => {
    if (event.key === storageKey || event.key === null) listener();
  };
  window.addEventListener("storage", changed);
  return () => window.removeEventListener("storage", changed);
}
