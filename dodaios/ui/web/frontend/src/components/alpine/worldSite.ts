import type { OutputKind } from "./evidence";
import type { Stage } from "./plots";

/** Transport sends the renderer only geometry state and opaque workpiece handles. */
export interface WorldSite {
  plotId: string;
  stage: Stage;
  workers: number;
  pieces: { id: string; label: string; kind: OutputKind; passed?: boolean | null }[];
}
