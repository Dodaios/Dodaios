import { Raycaster, Vector2, type Camera, type Object3D } from "three";

import { STATION_IDS, type StationId } from "../sim/types";

/**
 * 3D Raycast Picker for the Precision Gigafactory.
 *
 * Detects clicks and hover on any physical code slab, File PCB chassis, robot,
 * approval gate, machine bay, or showcase pedestal — ignoring drags >= 6 px so
 * camera orbiting never accidentally opens panels.
 */

export type PickHitKind = "station" | "order" | "approval";

export interface PickHit {
  readonly kind: PickHitKind;
  readonly bayIndex?: number;
  readonly station?: StationId;
  readonly sessionId?: string;
}

export interface FactoryPickerOptions {
  readonly canvas: HTMLCanvasElement;
  readonly camera: Camera;
  readonly onPick?: (hit: PickHit) => void;
  readonly onHover?: (hit: PickHit | null) => void;
  readonly manageCursor?: boolean;
}

const CLICK_DRAG_THRESHOLD_PX = 6;
const VALID_STATIONS = new Set<string>(STATION_IDS);

function isWorldVisible(object: Object3D): boolean {
  for (let cur: Object3D | null = object; cur; cur = cur.parent) {
    if (!cur.visible) return false;
  }
  return true;
}

function hitKey(hit: PickHit | null): string {
  return hit ? `${hit.kind}|${hit.bayIndex ?? ""}|${hit.station ?? ""}|${hit.sessionId ?? ""}` : "";
}

export function resolvePickHit(object: Object3D | null): PickHit | null {
  let bayIndex: number | undefined;
  let station: StationId | undefined;
  let sessionId: string | undefined;

  for (let cur: Object3D | null = object; cur; cur = cur.parent) {
    const data = cur.userData as Record<string, unknown>;
    if (bayIndex === undefined && typeof data.bayIndex === "number") bayIndex = data.bayIndex;
    if (!station && typeof data.station === "string" && VALID_STATIONS.has(data.station)) {
      station = data.station as StationId;
    }
    if (!sessionId && typeof data.orderSessionId === "string" && data.orderSessionId.length > 0) {
      sessionId = data.orderSessionId;
    }
  }

  if (station === "approval" && sessionId) return { kind: "approval", bayIndex, station, sessionId };
  if (sessionId) return { kind: "order", bayIndex, station, sessionId };
  if (station) return { kind: "station", bayIndex, station };
  return null;
}

export class FactoryPicker {
  private readonly canvas: HTMLCanvasElement;
  private readonly camera: Camera;
  private readonly onPick?: (hit: PickHit) => void;
  private readonly onHover?: (hit: PickHit | null) => void;
  private readonly manageCursor: boolean;
  private readonly raycaster = new Raycaster();
  private readonly ndc = new Vector2();
  private targets: Object3D[] = [];
  private enabled = true;
  private disposed = false;
  private pointerDown = false;
  private downX = 0;
  private downY = 0;
  private lastHoverKey = "";
  private hovered: PickHit | null = null;

  constructor(options: FactoryPickerOptions) {
    this.canvas = options.canvas;
    this.camera = options.camera;
    this.onPick = options.onPick;
    this.onHover = options.onHover;
    this.manageCursor = options.manageCursor ?? true;
    this.canvas.addEventListener("pointerdown", this.onPointerDown);
    this.canvas.addEventListener("pointermove", this.onPointerMove);
    this.canvas.addEventListener("pointerup", this.onPointerUp);
    this.canvas.addEventListener("pointerleave", this.onPointerLeave);
  }

  setTargets(roots: readonly Object3D[]): void { this.targets = [...roots]; }
  getHovered(): PickHit | null { return this.hovered; }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) {
      this.pointerDown = false;
      this.emitHover(null);
    }
  }

  pickAtClient(clientX: number, clientY: number): PickHit | null {
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0 || this.targets.length === 0) return null;
    this.ndc.set(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
    this.raycaster.setFromCamera(this.ndc, this.camera);
    for (const hit of this.raycaster.intersectObjects(this.targets, true)) {
      if (!isWorldVisible(hit.object)) continue;
      const resolved = resolvePickHit(hit.object);
      if (resolved) return resolved;
    }
    return null;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.canvas.removeEventListener("pointerdown", this.onPointerDown);
    this.canvas.removeEventListener("pointermove", this.onPointerMove);
    this.canvas.removeEventListener("pointerup", this.onPointerUp);
    this.canvas.removeEventListener("pointerleave", this.onPointerLeave);
    if (this.manageCursor) this.canvas.style.cursor = "";
    this.targets = [];
    this.hovered = null;
  }

  private emitHover(next: PickHit | null): void {
    const key = hitKey(next);
    if (key === this.lastHoverKey) return;
    this.lastHoverKey = key;
    this.hovered = next;
    if (this.manageCursor) this.canvas.style.cursor = next ? "pointer" : "";
    this.onHover?.(next);
  }

  private readonly onPointerDown = (e: PointerEvent): void => {
    if (!this.enabled || e.button !== 0) return;
    this.pointerDown = true;
    this.downX = e.clientX;
    this.downY = e.clientY;
  };

  private readonly onPointerMove = (e: PointerEvent): void => {
    if (!this.enabled) return;
    if (this.pointerDown) {
      if (Math.hypot(e.clientX - this.downX, e.clientY - this.downY) >= CLICK_DRAG_THRESHOLD_PX) this.emitHover(null);
      return;
    }
    this.emitHover(this.pickAtClient(e.clientX, e.clientY));
  };

  private readonly onPointerUp = (e: PointerEvent): void => {
    if (!this.enabled || !this.pointerDown || e.button !== 0) return;
    this.pointerDown = false;
    if (Math.hypot(e.clientX - this.downX, e.clientY - this.downY) >= CLICK_DRAG_THRESHOLD_PX) return;
    const hit = this.pickAtClient(e.clientX, e.clientY);
    if (hit) this.onPick?.(hit);
  };

  private readonly onPointerLeave = (): void => {
    this.pointerDown = false;
    this.emitHover(null);
  };
}
