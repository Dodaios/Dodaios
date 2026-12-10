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

export interface Placement {
  plotId: string;
  projectId: string;
  name: string;
  builtAt: number;
}

const storageKey = "dodaios.alpine.placements.v1";

export function readPlacements(): Placement[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    if (!Array.isArray(saved)) return [];
    const seen = new Set<string>();
    return saved.filter((p): p is Placement => {
      if (!p || typeof p.projectId !== "string" || typeof p.name !== "string" ||
          !Number.isFinite(p.builtAt) || !plots.some(plot => plot.id === p.plotId) || seen.has(p.plotId)) return false;
      seen.add(p.plotId);
      return true;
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

export function watchPlacements(listener: () => void): () => void {
  const changed = (event: StorageEvent) => {
    if (event.key === storageKey || event.key === null) listener();
  };
  window.addEventListener("storage", changed);
  return () => window.removeEventListener("storage", changed);
}
