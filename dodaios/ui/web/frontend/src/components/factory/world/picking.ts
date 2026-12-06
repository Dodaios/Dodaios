import { Raycaster, Vector2, type Camera, type Object3D } from "three";

import { WORKSHOP_IDS, type WorkshopId } from "../data/workshopRouter";

/**
 * 3D Raycast Picker (F087): click and hover detection on tagged 3D objects
 * (`userData.workshopId`, `userData.orderSessionId`, `userData.action`, and
 * W10 hub cube markers), ignoring drags `>= 6 px` so orbiting never opens panels.
 */

export type PickHitKind = "workshop" | "order" | "approval" | "hub_cube";
export type PickAction = "open" | "talk" | "focus" | "approval";

export interface PickHit {
  kind: PickHitKind;
  workshopId?: WorkshopId;
  sessionId?: string;
  action?: PickAction;
}

export interface FactoryPickerOptions {
  canvas: HTMLCanvasElement;
  camera: Camera;
  onPick?: (hit: PickHit) => void;
  onHover?: (hit: PickHit | null) => void;
  manageCursor?: boolean;
}

const CLICK_DRAG_THRESHOLD_PX = 6;
const VALID_WORKSHOPS = new Set<string>(WORKSHOP_IDS);
const VALID_ACTIONS = new Set<string>(["open", "talk", "focus", "approval"]);

function isWorldVisible(object: Object3D): boolean {
  for (let cur: Object3D | null = object; cur; cur = cur.parent) {
    if (!cur.visible && cur.userData.staticBatched !== true) return false;
  }
  return true;
}

function hitKey(hit: PickHit | null): string {
  return hit ? `${hit.kind}|${hit.workshopId ?? ""}|${hit.sessionId ?? ""}|${hit.action ?? ""}` : "";
}

/** Resolve structured `PickHit` metadata by walking upward from an intersected mesh. */
export function resolvePickHit(object: Object3D | null): PickHit | null {
  let workshopId: WorkshopId | undefined;
  let sessionId: string | undefined;
  let action: PickAction | undefined;
  let isHubCube = false;

  for (let cur: Object3D | null = object; cur; cur = cur.parent) {
    const data = cur.userData as Record<string, unknown>;
    if (!workshopId && typeof data.workshopId === "string" && VALID_WORKSHOPS.has(data.workshopId)) {
      workshopId = data.workshopId as WorkshopId;
    }
    if (!sessionId && typeof data.orderSessionId === "string" && data.orderSessionId.length > 0) {
      sessionId = data.orderSessionId;
    }
    if (!action && typeof data.action === "string" && VALID_ACTIONS.has(data.action)) {
      action = data.action as PickAction;
    }
    if (data.pickKind === "hub_cube" || data.hubCube === true) isHubCube = true;
  }

  if (action === "approval") return { kind: "approval", workshopId, sessionId, action };
  if (sessionId !== undefined) return { kind: "order", sessionId, workshopId, action };
  if (isHubCube) return { kind: "hub_cube", workshopId: workshopId ?? "w10", action };
  if (workshopId !== undefined) return { kind: "workshop", workshopId, action };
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
    if (!enabled) { this.pointerDown = false; this.emitHover(null); }
  }

  pickAtNdc(ndcX: number, ndcY: number): PickHit | null {
    if (this.targets.length === 0) return null;
    this.ndc.set(ndcX, ndcY);
    this.raycaster.setFromCamera(this.ndc, this.camera);
    for (const hit of this.raycaster.intersectObjects(this.targets, true)) {
      if (!isWorldVisible(hit.object)) continue;
      const resolved = resolvePickHit(hit.object);
      if (resolved) return resolved;
    }
    return null;
  }

  pickAtClient(clientX: number, clientY: number): PickHit | null {
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return this.pickAtNdc(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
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

  private readonly onPointerLeave = (): void => { this.pointerDown = false; this.emitHover(null); };
}
