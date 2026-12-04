import type { Group, Object3D, Vector3 } from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting, WorkshopId } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { GlbKit } from "../world/glbKit";
import type { WorkshopSite } from "../world/topology";

/** Context handed to a workshop module every animation frame. */
export interface WorkshopUpdateContext {
  time: number;
  dt: number;
  still: boolean;
  /** Normalized workshop activity intensity (0 = idle hum, 1 = full active orders). */
  activity: number;
  /** Active orders currently routed through this workshop. */
  orders: readonly FactoryOrder[];
  /** Routed telemetry for the active orders in this workshop. */
  routings: readonly OrderWorkshopRouting[];
}

/** Uniform runtime interface implemented by every bespoke Workshop 01-10 module. */
export interface WorkshopModule {
  readonly id: WorkshopId;
  readonly group: Group;
  /** Warm tungsten / molten light anchor positions in world space for the pooled PointLight rig. */
  readonly lampSpots: Vector3[];
  /** Clickable 3D roots tagged with userData.workshopId / userData.orderSessionId. */
  readonly pickables: Object3D[];
  /** Optional active welding/saw spark emitter anchors in world space. */
  readonly sparkSpots?: Vector3[];
  /** Optional rising steam vent anchors in world space. */
  readonly steamSpots?: Vector3[];
  /** Optional W06 falling pixel tile dispenser world origin. */
  readonly tileOrigin?: Vector3;
  /** Bind current orders routed to this workshop (updates dynamic plates, diffs, images, models, QA rings). */
  bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void;
  /** Advance deterministic mechanical animation from `ctx.time` (0 motion when `ctx.still` is true). */
  update(ctx: WorkshopUpdateContext): void;
  /** Release all local geometries, materials, and canvas textures cleanly. */
  dispose(): void;
}

export type WorkshopBuilder = (kit: GlbKit, site: WorkshopSite, detail: 0 | 1 | 2) => WorkshopModule;
