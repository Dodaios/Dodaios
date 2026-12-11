import type { OutputKind } from "./evidence";

export type District =
  | "summit"
  | "valley"
  | "harbor"
  | "bastion"
  | "reactor"
  | "proving"
  | "foundry"
  | "arsenal"
  | "archive"
  | "depot"
  | "refinery"
  | "shipyard";

export type Stage = "planned" | "active" | "review" | "complete";

export const WORLD_ORIGIN_CM = -806400;
export const WORLD_SIZE_CM = 1612800;

export interface SectorMeta {
  id: District;
  xCm: number;
  yCm: number;
  role: string;
}

export const sectors: readonly SectorMeta[] = [
  { id: "summit", xCm: -120000, yCm: -580000, role: "citadel" },
  { id: "valley", xCm: -60000, yCm: 160000, role: "logistics" },
  { id: "harbor", xCm: -380000, yCm: 540000, role: "harbor" },
  { id: "bastion", xCm: -520000, yCm: -540000, role: "fortress" },
  { id: "reactor", xCm: 380000, yCm: -520000, role: "reactor" },
  { id: "proving", xCm: -580000, yCm: -160000, role: "proving" },
  { id: "foundry", xCm: -140000, yCm: -200000, role: "foundry" },
  { id: "arsenal", xCm: 360000, yCm: -180000, role: "arsenal" },
  { id: "archive", xCm: 620000, yCm: -60000, role: "archive" },
  { id: "depot", xCm: -520000, yCm: 220000, role: "depot" },
  { id: "refinery", xCm: 340000, yCm: 200000, role: "refinery" },
  { id: "shipyard", xCm: 260000, yCm: 520000, role: "shipyard" },
];

export const sectorRoutes: readonly (readonly [District, District])[] = [
  ["bastion", "summit"],
  ["summit", "reactor"],
  ["bastion", "proving"],
  ["proving", "depot"],
  ["depot", "harbor"],
  ["summit", "foundry"],
  ["foundry", "valley"],
  ["valley", "harbor"],
  ["foundry", "proving"],
  ["foundry", "arsenal"],
  ["arsenal", "reactor"],
  ["arsenal", "archive"],
  ["arsenal", "refinery"],
  ["refinery", "shipyard"],
  ["shipyard", "harbor"],
  ["valley", "depot"],
  ["valley", "refinery"],
  ["valley", "shipyard"],
];

export interface Plot {
  id: string;
  district: District;
  x: number;
  z: number;
}

export const plots: Plot[] = sectors.flatMap(sector =>
  [-1, 1].map((sign, side) => ({
    id: `${sector.id}-${side}`,
    district: sector.id,
    x: sector.xCm / 100 + sign * 14.5,
    z: sector.yCm / 100,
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
