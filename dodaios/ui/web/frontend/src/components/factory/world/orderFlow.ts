import {
  BoxGeometry, BufferAttribute, CatmullRomCurve3, Group, InstancedMesh, Matrix4, Mesh,
  MeshBasicMaterial, MeshStandardMaterial, Object3D, Quaternion, SphereGeometry, Vector3,
  type BufferGeometry, type Material,
} from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

import type { FactoryOrder, OrderState } from "../data/orders";
import {
  routeOrderToWorkshops, SPECIALIST_WORKSHOP_IDS,
  type DeliverableKind, type OrderWorkshopRouting, type SpecialistWorkshopId, type WorkshopId,
} from "../data/workshopRouter";
import type { GlbAssetKey, GlbKit } from "./glbKit";
import { buildViaductCurve, HUB_DOCK_Y, WORKSHOP_SITES, type TrunkIndex } from "./topology";
import { boxBlocks, type MovingBox } from "./collision";

/**
 * Physical Order Flow System (F082): maps up to 10 active visible `FactoryOrder`s
 * (1 per primary workshop + up to 4 clean ambient showcase sleds when fewer orders
 * exist) onto instanced `rail_sled.glb` carriages carrying real Blender `.glb`
 * deliverables down the convergence viaducts into `W10`.
 *
 * Uses shared consolidated `InstancedMesh` batches (`< 20` draw calls total) and
 * subtle `0.09 m` corner-post status beacon bulbs (amber for `question`, crimson
 * for `failed`, hidden for normal `working`/`delivered` sleds). Deterministic (`staticRms === 0`).
 */

export const MAX_ACTIVE_ORDER_SLEDS = 10;

const AMBIENT_SHOWCASE_TARGET = 4;
const TRANSIT_MIN_T = 0.04;
const TRANSIT_MAX_T = 0.96;
const SLED_DECK_Y = 0.94;
const HUB_STAGE_RADIUS = 8.6;
const HUB_STAGE_Y = HUB_DOCK_Y;
const HUB_ROTATE_SPEED = 0.045;
const POSE_HEIGHT = 1.45;
const TRUNK_BRANCH_STEP_Y = 0.018;
/** Closest two sleds may come, centre to centre: a loaded sled's length and a buffer. */
const SLED_GAP_M = 4.6;
/** How far back a sled looks for room when it first appears on a rail. */
const SLED_BACKOFF_M = 0.5;
/** How fast a sled that stops (waiting, failed, queued) rolls to its place, in curve per second. */
const SETTLE_RATE = 0.12;
/** Longest frame step the sleds move in one go, so a stalled tab never teleports them. */
const MAX_STEP_S = 0.1;
/** A loaded sled's footprint and height over the rail top, for people around it. */
const SLED_HALF_L_M = 2.0;
const SLED_HALF_W_M = 1.35;
const SLED_TALL_M = 4.0;
/** Room a sled keeps from a person in its way. */
const PERSON_ROOM_M = 0.6;
const BEACON_RADIUS = 0.09;
const BEACON_CORNERS: readonly (readonly [number, number, number])[] = [
  [-1.62, 1.29, -1.02], [1.62, 1.29, -1.02], [-1.62, 1.29, 1.02], [1.62, 1.29, 1.02],
];

export const DELIVERABLE_GLB_KEYS: Readonly<Record<DeliverableKind, GlbAssetKey>> = {
  syntax: "w01_curly_brace", code_slug: "w02_code_slugs", ui_panel: "w03_teal_ui_panel",
  glass_chart: "w04_glass_chart", waveform: "w05_copper_waveform", mosaic: "w06_mosaic_plate",
  filmstrip: "w07_filmstrip_ribbon", model_stag: "w08_lowpoly_stag", diorama: "w09_terrain_chunk",
};

interface DeliverableMount { readonly scale: number; readonly y: number; readonly rotY: number; readonly paired?: boolean; }
const DELIVERABLE_MOUNTS: Readonly<Record<DeliverableKind, DeliverableMount>> = {
  syntax: { scale: 0.68, y: SLED_DECK_Y, rotY: Math.PI / 2, paired: true },
  code_slug: { scale: 0.58, y: SLED_DECK_Y, rotY: 0 },
  ui_panel: { scale: 0.94, y: SLED_DECK_Y, rotY: 0 },
  glass_chart: { scale: 0.52, y: SLED_DECK_Y, rotY: 0 },
  waveform: { scale: 0.41, y: SLED_DECK_Y, rotY: 0 },
  mosaic: { scale: 0.94, y: SLED_DECK_Y + 0.01, rotY: 0 },
  filmstrip: { scale: 0.34, y: SLED_DECK_Y + 0.01, rotY: 0 },
  model_stag: { scale: 0.52, y: SLED_DECK_Y, rotY: 0 },
  diorama: { scale: 0.82, y: SLED_DECK_Y, rotY: 0 },
};

interface ShowcaseSpec { readonly id: string; readonly workshopId: SpecialistWorkshopId; readonly kind: DeliverableKind; readonly phase: number; readonly speed: number; }
const AMBIENT_SHOWCASE_SPECS: readonly ShowcaseSpec[] = [
  { id: "showcase-w01-brace", workshopId: "w01", kind: "syntax", phase: 0.14, speed: 0.044 },
  { id: "showcase-w03-ui", workshopId: "w03", kind: "ui_panel", phase: 0.39, speed: 0.044 },
  { id: "showcase-w05-wave", workshopId: "w05", kind: "waveform", phase: 0.64, speed: 0.044 },
  { id: "showcase-w08-stag", workshopId: "w08", kind: "model_stag", phase: 0.86, speed: 0.044 },
];

const STATE_PRIORITY: Readonly<Record<OrderState, number>> = {
  question: 5, failed: 4, working: 3, delivered: 2, stopped: 1, idle: 0,
};

interface OrderSledEntry {
  sessionId: string; state: OrderState; routing: OrderWorkshopRouting; hitRoot: Group;
  phase: number; speed: number; trunkSlot: number; deliveredSlot: number; deliveredTotal: number;
  lastCurveT: number; posePos: Vector3; poseDir: Vector3; worldMatrix: Matrix4;
}
/** One sled's wish for this frame: where it starts, how fast it moves, and where it stops. */
interface RailMover {
  key: string;
  id: SpecialistWorkshopId;
  loops: boolean;
  rate: number;
  start: number;
  target?: number;
}
interface PlacedSled { pos: Vector3; dir: Vector3; trunk: TrunkIndex; remaining: number }
interface ShowcaseSledEntry { spec: ShowcaseSpec; hitRoot: Group; trunkIndex: TrunkIndex; worldMatrix: Matrix4; }
interface InstancedLayer { mesh: InstancedMesh; geometry: BufferGeometry; }

const WORLD_UP = new Vector3(0, 1, 0);

function hashString(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

function fract(v: number): number { return v - Math.floor(v); }

function tagSubtree(root: Object3D, tags: Record<string, unknown>): void {
  Object.assign(root.userData, tags);
  root.traverse((node) => { if (node !== root) Object.assign(node.userData, tags); });
}

function computeBranchOffsets(): Record<SpecialistWorkshopId, number> {
  const counts = new Map<TrunkIndex, number>();
  const offsets = {} as Record<SpecialistWorkshopId, number>;
  for (const id of SPECIALIST_WORKSHOP_IDS) {
    const trunk = WORKSHOP_SITES[id].trunkIndex;
    const slot = counts.get(trunk) ?? 0;
    counts.set(trunk, slot + 1);
    offsets[id] = slot * TRUNK_BRANCH_STEP_Y;
  }
  return offsets;
}

function normalizePart(source: BufferGeometry, matrix: Matrix4): BufferGeometry {
  const plain = source.index ? source.toNonIndexed() : source.clone();
  plain.applyMatrix4(matrix);
  if (!plain.getAttribute("normal")) plain.computeVertexNormals();
  for (const attr of Object.keys(plain.attributes)) {
    if (attr !== "position" && attr !== "normal" && attr !== "uv") plain.deleteAttribute(attr);
  }
  if (!plain.getAttribute("uv")) {
    const count = plain.getAttribute("position")?.count ?? 0;
    plain.setAttribute("uv", new BufferAttribute(new Float32Array(count * 2), 2));
  }
  plain.morphAttributes = {};
  return plain;
}

function mergeParts(parts: BufferGeometry[]): BufferGeometry | null {
  if (parts.length === 0) return null;
  if (parts.length === 1) {
    const single = parts[0];
    single.computeBoundingBox();
    single.computeBoundingSphere();
    return single;
  }
  const merged = mergeGeometries(parts, false);
  for (const p of parts) p.dispose();
  if (!merged) return null;
  merged.computeBoundingBox();
  merged.computeBoundingSphere();
  return merged;
}

interface MaterialBucket {
  readonly material: Material;
  readonly label: string;
  readonly parts: BufferGeometry[];
  renderOrder: number;
}

/** Consolidate a GLB template into GPU InstancedMesh layers grouped by authentic GLB Material identity. */
function buildConsolidatedLayers(
  kit: GlbKit, key: GlbAssetKey, capacity: number, namePrefix: string,
  fallbackGeo: BufferGeometry, fallbackMat: Material, fallbackOffsetY: number,
): InstancedLayer[] {
  const makeLayer = (geo: BufferGeometry, mat: Material, suffix: string, renderOrder = 0): InstancedLayer => {
    const mesh = new InstancedMesh(geo, mat, capacity);
    mesh.name = `${namePrefix}:${suffix}`;
    mesh.count = 0;
    mesh.visible = false;
    mesh.frustumCulled = false;
    mesh.renderOrder = renderOrder;
    return { mesh, geometry: geo };
  };

  const makeFallback = (): InstancedLayer[] => {
    const geo = fallbackGeo.clone();
    if (fallbackOffsetY !== 0) geo.translate(0, fallbackOffsetY, 0);
    return [makeLayer(geo, fallbackMat, "fallback")];
  };

  if (!kit.has(key)) return makeFallback();

  const template = kit.clone(key);
  template.updateMatrixWorld(true);
  const invRoot = new Matrix4().copy(template.matrixWorld).invert();
  const localMat = new Matrix4();
  const buckets = new Map<Material, MaterialBucket>();

  template.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    const mat = Array.isArray(node.material) ? node.material[0] : node.material;
    if (!mat) return;
    localMat.multiplyMatrices(invRoot, node.matrixWorld);
    const order = node.renderOrder || (mat.transparent ? 4 : 0);
    let bucket = buckets.get(mat);
    if (!bucket) {
      const label = mat.name || (mat.transparent ? "glass" : `mat${buckets.size}`);
      bucket = { material: mat, label, parts: [], renderOrder: order };
      buckets.set(mat, bucket);
    } else {
      bucket.renderOrder = Math.max(bucket.renderOrder, order);
    }
    bucket.parts.push(normalizePart(node.geometry, localMat));
  });

  const layers: InstancedLayer[] = [];
  for (const bucket of buckets.values()) {
    const merged = mergeParts(bucket.parts);
    if (merged) layers.push(makeLayer(merged, bucket.material, bucket.label, bucket.renderOrder));
  }
  return layers.length > 0 ? layers : makeFallback();
}

export class OrderFlowSystem {
  readonly group = new Group();
  private readonly kit: GlbKit;
  private readonly curves = {} as Record<SpecialistWorkshopId, CatmullRomCurve3>;
  private readonly branchOffsets: Record<SpecialistWorkshopId, number>;
  private readonly orderEntries = new Map<string, OrderSledEntry>();
  private readonly showcaseEntries: ShowcaseSledEntry[] = [];
  private readonly sledLayers: InstancedLayer[] = [];
  private readonly cargoBatches = new Map<DeliverableKind, InstancedLayer[]>();
  private readonly amberBeacons: InstancedMesh;
  private readonly crimsonBeacons: InstancedMesh;
  private readonly amberBeaconMat = new MeshStandardMaterial({
    color: "#ffcf66", emissive: "#ff9a1f", emissiveIntensity: 1.9, roughness: 0.2, metalness: 0.1, toneMapped: false,
  });
  private readonly crimsonBeaconMat = new MeshStandardMaterial({
    color: "#ff5a42", emissive: "#e6261a", emissiveIntensity: 1.85, roughness: 0.2, metalness: 0.1, toneMapped: false,
  });
  private readonly fallbackSledGeo = new BoxGeometry(3.4, 0.92, 2.0);
  private readonly fallbackCargoGeo = new BoxGeometry(1.6, 1.4, 1.2);
  private readonly fallbackSledMat = new MeshStandardMaterial({ color: "#322b26", metalness: 0.72, roughness: 0.62 });
  private readonly fallbackCargoMat = new MeshStandardMaterial({ color: "#44b8b0", metalness: 0.45, roughness: 0.4 });
  private readonly hitBoxGeo = new BoxGeometry(3.5, 2.3, 2.1);
  private readonly hitBoxMat = new MeshBasicMaterial({ visible: false });
  private readonly beaconGeo = new SphereGeometry(BEACON_RADIUS, 10, 8);
  private readonly tmpPos = new Vector3();
  private readonly tmpDir = new Vector3();
  private readonly tmpSide = new Vector3();
  private readonly tmpUp = new Vector3();
  private readonly tmpBasis = new Matrix4();
  private readonly tmpQuat = new Quaternion();
  private readonly tmpMat = new Matrix4();
  private readonly tmpScale = new Vector3();
  private readonly tmpCorner = new Vector3();
  private readonly tmpBeaconMat = new Matrix4();
  private frozenTime = 0;
  private disposed = false;
  /** Where each sled on a rail is (curve parameter), or null while it waits in its workshop. */
  private readonly railU = new Map<string, number | null>();
  private readonly curveLength = {} as Record<SpecialistWorkshopId, number>;
  private lastClock: number | null = null;
  private readonly placed: PlacedSled[] = [];
  private readonly probe = new Vector3();
  private readonly probeDir = new Vector3();
  private person: { x: number; y: number; z: number } | null = null;
  private readonly boxes: MovingBox[] = [];

  constructor(kit: GlbKit) {
    this.kit = kit;
    this.group.name = "order-flow-system";
    this.branchOffsets = computeBranchOffsets();
    for (const id of SPECIALIST_WORKSHOP_IDS) {
      this.curves[id] = buildViaductCurve(id);
      this.curveLength[id] = this.curves[id].getLength();
    }

    this.sledLayers = buildConsolidatedLayers(
      kit, "rail_sled", MAX_ACTIVE_ORDER_SLEDS, "order-sled",
      this.fallbackSledGeo, this.fallbackSledMat, 0.46,
    );
    for (const layer of this.sledLayers) this.group.add(layer.mesh);

    const maxBeacons = MAX_ACTIVE_ORDER_SLEDS * BEACON_CORNERS.length;
    this.amberBeacons = this.createBeaconMesh("order-beacons:amber", this.amberBeaconMat, maxBeacons);
    this.crimsonBeacons = this.createBeaconMesh("order-beacons:crimson", this.crimsonBeaconMat, maxBeacons);

    for (const spec of AMBIENT_SHOWCASE_SPECS) {
      const hitRoot = this.createHitRoot(spec.id);
      hitRoot.visible = false;
      tagSubtree(hitRoot, { workshopId: spec.workshopId, action: "focus" });
      this.group.add(hitRoot);
      this.showcaseEntries.push({ spec, hitRoot, trunkIndex: WORKSHOP_SITES[spec.workshopId].trunkIndex, worldMatrix: new Matrix4() });
    }
  }

  /** Replace active visible orders (max 10, deduplicated to 1 per primary workshop) deterministically. */
  setOrders(orders: FactoryOrder[]): void {
    if (this.disposed) return;

    const routed = orders.map((order) => ({ order, routing: routeOrderToWorkshops(order) }));
    routed.sort((a, b) => STATE_PRIORITY[b.order.state] - STATE_PRIORITY[a.order.state]);

    const selected: Array<{ order: FactoryOrder; routing: OrderWorkshopRouting }> = [];
    const seenWorkshops = new Set<SpecialistWorkshopId>();
    let deliveredCount = 0;
    for (const item of routed) {
      if (selected.length >= MAX_ACTIVE_ORDER_SLEDS) break;
      if (item.order.state === "delivered") {
        if (deliveredCount >= 1) continue;
        deliveredCount += 1;
        selected.push(item);
      } else if (!seenWorkshops.has(item.routing.primaryWorkshop)) {
        seenWorkshops.add(item.routing.primaryWorkshop);
        selected.push(item);
      }
    }

    const nextIds = new Set(selected.map((item) => item.order.session_id));
    for (const [sessionId, entry] of this.orderEntries) {
      if (!nextIds.has(sessionId)) {
        this.group.remove(entry.hitRoot);
        this.orderEntries.delete(sessionId);
        this.railU.delete(sessionId);
      }
    }

    const trunkCounters = new Map<TrunkIndex, number>();
    const deliveredTotal = Math.max(1, deliveredCount);
    let deliveredIdx = 0;

    for (const { order, routing } of selected) {
      const trunk = WORKSHOP_SITES[routing.primaryWorkshop].trunkIndex;
      const trunkSlot = trunkCounters.get(trunk) ?? 0;
      trunkCounters.set(trunk, trunkSlot + 1);
      const deliveredSlot = order.state === "delivered" ? deliveredIdx++ : 0;
      const existing = this.orderEntries.get(order.session_id);

      if (existing) {
        existing.state = order.state;
        existing.routing = routing;
        existing.trunkSlot = trunkSlot;
        existing.deliveredSlot = deliveredSlot;
        existing.deliveredTotal = deliveredTotal;
        this.applyOrderTags(existing);
      } else {
        const seed = hashString(order.session_id);
        const created: OrderSledEntry = {
          sessionId: order.session_id, state: order.state, routing,
          hitRoot: this.createHitRoot(`order-sled-${order.session_id}`),
          phase: (seed & 0xffff) / 0x10000, speed: 0.048 + (((seed >>> 16) & 0xff) / 255) * 0.016,
          trunkSlot, deliveredSlot, deliveredTotal, lastCurveT: TRANSIT_MIN_T,
          posePos: new Vector3(), poseDir: new Vector3(1, 0, 0), worldMatrix: new Matrix4(),
        };
        this.applyOrderTags(created);
        this.orderEntries.set(order.session_id, created);
        this.group.add(created.hitRoot);
      }
      this.ensureCargoBatch(routing.deliverableKind);
    }

    const neededShowcase = Math.max(0, AMBIENT_SHOWCASE_TARGET - this.orderEntries.size);
    for (let i = 0; i < neededShowcase && i < this.showcaseEntries.length; i += 1) {
      this.ensureCargoBatch(this.showcaseEntries[i].spec.kind);
    }
    this.update(this.frozenTime, true);
  }

  /** Advance active order & showcase sleds deterministically; freezes cleanly when `still` is true. */
  update(time: number, still: boolean): void {
    if (this.disposed) return;
    const tClock = still ? this.frozenTime : (this.frozenTime = time);
    const dt = this.lastClock === null ? 0 : Math.max(0, Math.min(MAX_STEP_S, tClock - this.lastClock));
    this.lastClock = tClock;
    const cargoCounts = new Map<DeliverableKind, number>();
    for (const kind of this.cargoBatches.keys()) cargoCounts.set(kind, 0);

    // Every sled that runs on a rail, in one queue, so no two ever share the same stretch.
    const neededShowcase = Math.max(0, AMBIENT_SHOWCASE_TARGET - this.orderEntries.size);
    const movers: RailMover[] = [];
    let budget = MAX_ACTIVE_ORDER_SLEDS;
    for (const entry of this.orderEntries.values()) {
      if (budget <= 0) break;
      budget -= 1;
      if (entry.state === "delivered") continue;
      movers.push(this.orderMover(entry, tClock));
    }
    for (let i = 0; i < this.showcaseEntries.length; i += 1) {
      const showcase = this.showcaseEntries[i];
      if (i >= neededShowcase || budget <= 0) {
        showcase.hitRoot.visible = false;
        this.railU.delete(showcase.spec.id);
        continue;
      }
      budget -= 1;
      const spec = showcase.spec;
      movers.push({
        key: spec.id, id: spec.workshopId, loops: true, rate: spec.speed * (TRANSIT_MAX_T - TRANSIT_MIN_T),
        start: TRANSIT_MIN_T + fract(spec.phase + tClock * spec.speed) * (TRANSIT_MAX_T - TRANSIT_MIN_T),
      });
    }
    this.advanceRail(movers, dt);

    let sledCount = 0;
    let amberCount = 0;
    let crimsonCount = 0;
    budget = MAX_ACTIVE_ORDER_SLEDS;
    for (const entry of this.orderEntries.values()) {
      if (budget <= 0) { entry.hitRoot.visible = false; continue; }
      budget -= 1;
      if (!this.poseOrderSled(entry, tClock)) continue;
      this.writeSledInstance(sledCount++, entry.worldMatrix, entry.routing.deliverableKind, cargoCounts);
      if (entry.state === "question") amberCount = this.writeCornerBeacons(this.amberBeacons, amberCount, entry.worldMatrix);
      else if (entry.state === "failed") crimsonCount = this.writeCornerBeacons(this.crimsonBeacons, crimsonCount, entry.worldMatrix);
    }
    for (let i = 0; i < this.showcaseEntries.length && i < neededShowcase; i += 1) {
      const showcase = this.showcaseEntries[i];
      const u = this.railU.get(showcase.spec.id);
      showcase.hitRoot.visible = u !== undefined && u !== null && sledCount < MAX_ACTIVE_ORDER_SLEDS;
      if (!showcase.hitRoot.visible || u === undefined || u === null) continue;
      this.placeAlongCurve(showcase.hitRoot, showcase.worldMatrix, showcase.spec.workshopId, u);
      this.writeSledInstance(sledCount++, showcase.worldMatrix, showcase.spec.kind, cargoCounts);
    }

    this.commitInstancedLayers(this.sledLayers, sledCount);
    for (const [kind, layers] of this.cargoBatches) this.commitInstancedLayers(layers, cargoCounts.get(kind) ?? 0);

    this.amberBeacons.count = amberCount;
    this.amberBeacons.visible = amberCount > 0;
    if (amberCount > 0) {
      this.amberBeacons.instanceMatrix.needsUpdate = true;
      this.amberBeaconMat.emissiveIntensity = still ? 1.9 : 1.35 + 0.75 * (0.5 + 0.5 * Math.sin(tClock * 4.2));
    }
    this.crimsonBeacons.count = crimsonCount;
    this.crimsonBeacons.visible = crimsonCount > 0;
    if (crimsonCount > 0) this.crimsonBeacons.instanceMatrix.needsUpdate = true;
  }

  getDeliverablePose(sessionId: string, outPos: Vector3, outDir: Vector3): boolean {
    const entry = this.orderEntries.get(sessionId);
    if (!entry) return false;
    outPos.copy(entry.posePos);
    outDir.copy(entry.poseDir);
    return true;
  }

  getClickableRoots(): Object3D[] {
    const roots: Object3D[] = [];
    for (const entry of this.orderEntries.values()) if (entry.hitRoot.visible) roots.push(entry.hitRoot);
    for (const showcase of this.showcaseEntries) if (showcase.hitRoot.visible) roots.push(showcase.hitRoot);
    return roots;
  }

  getActiveOrderCount(): number { return this.orderEntries.size; }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    for (const entry of this.orderEntries.values()) this.group.remove(entry.hitRoot);
    this.orderEntries.clear();
    for (const showcase of this.showcaseEntries) this.group.remove(showcase.hitRoot);
    this.showcaseEntries.length = 0;

    const dropLayers = (layers: InstancedLayer[]): void => {
      for (const layer of layers) { this.group.remove(layer.mesh); layer.mesh.dispose(); layer.geometry.dispose(); }
    };
    dropLayers(this.sledLayers);
    this.sledLayers.length = 0;
    for (const layers of this.cargoBatches.values()) dropLayers(layers);
    this.cargoBatches.clear();

    this.group.remove(this.amberBeacons, this.crimsonBeacons);
    this.amberBeacons.dispose(); this.crimsonBeacons.dispose();
    this.amberBeaconMat.dispose(); this.crimsonBeaconMat.dispose();
    this.fallbackSledGeo.dispose(); this.fallbackCargoGeo.dispose();
    this.fallbackSledMat.dispose(); this.fallbackCargoMat.dispose();
    this.hitBoxGeo.dispose(); this.hitBoxMat.dispose(); this.beaconGeo.dispose();
  }

  private createBeaconMesh(name: string, mat: MeshStandardMaterial, capacity: number): InstancedMesh {
    const mesh = new InstancedMesh(this.beaconGeo, mat, capacity);
    mesh.name = name; mesh.count = 0; mesh.visible = false; mesh.frustumCulled = false;
    this.group.add(mesh);
    return mesh;
  }

  private createHitRoot(name: string): Group {
    const root = new Group();
    root.name = name;
    const hit = new Mesh(this.hitBoxGeo, this.hitBoxMat);
    hit.position.y = 1.15;
    hit.name = `${name}:hit`;
    root.add(hit);
    return root;
  }

  private applyOrderTags(entry: OrderSledEntry): void {
    const workshopId: WorkshopId = entry.state === "delivered" ? "w10" : entry.routing.primaryWorkshop;
    tagSubtree(entry.hitRoot, { orderSessionId: entry.sessionId, workshopId, action: entry.state === "question" ? "approval" : "open" });
  }

  private ensureCargoBatch(kind: DeliverableKind): InstancedLayer[] {
    const cached = this.cargoBatches.get(kind);
    if (cached) return cached;
    const capacity = DELIVERABLE_MOUNTS[kind].paired ? MAX_ACTIVE_ORDER_SLEDS * 2 : MAX_ACTIVE_ORDER_SLEDS;
    const layers = buildConsolidatedLayers(
      this.kit, DELIVERABLE_GLB_KEYS[kind], capacity, `order-cargo-${kind}`,
      this.fallbackCargoGeo, this.fallbackCargoMat, 0.7,
    );
    for (const layer of layers) this.group.add(layer.mesh);
    this.cargoBatches.set(kind, layers);
    return layers;
  }

  private writeSledInstance(
    sledIndex: number, sledWorldMat: Matrix4, kind: DeliverableKind, cargoCounts: Map<DeliverableKind, number>,
  ): void {
    for (const layer of this.sledLayers) layer.mesh.setMatrixAt(sledIndex, sledWorldMat);
    const layers = this.ensureCargoBatch(kind);
    const mount = DELIVERABLE_MOUNTS[kind];
    let idx = cargoCounts.get(kind) ?? 0;

    const stamp = (offsetZ: number, extraRotY: number): void => {
      this.tmpQuat.setFromAxisAngle(WORLD_UP, mount.rotY + extraRotY);
      this.tmpScale.setScalar(mount.scale);
      this.tmpMat.compose(this.tmpPos.set(0, mount.y, offsetZ), this.tmpQuat, this.tmpScale).premultiply(sledWorldMat);
      for (const layer of layers) layer.mesh.setMatrixAt(idx, this.tmpMat);
      idx += 1;
    };
    if (mount.paired && this.kit.has(DELIVERABLE_GLB_KEYS[kind])) {
      stamp(0.46, 0);
      stamp(-0.46, Math.PI);
    } else {
      stamp(0, 0);
    }
    cargoCounts.set(kind, idx);
  }

  private writeCornerBeacons(mesh: InstancedMesh, startIdx: number, sledWorldMat: Matrix4): number {
    let idx = startIdx;
    for (const [cx, cy, cz] of BEACON_CORNERS) {
      this.tmpCorner.set(cx, cy, cz).applyMatrix4(sledWorldMat);
      this.tmpBeaconMat.makeTranslation(this.tmpCorner.x, this.tmpCorner.y, this.tmpCorner.z);
      mesh.setMatrixAt(idx++, this.tmpBeaconMat);
    }
    return idx;
  }

  private commitInstancedLayers(layers: readonly InstancedLayer[], count: number): void {
    for (const layer of layers) {
      layer.mesh.count = count;
      layer.mesh.visible = count > 0;
      if (count > 0) layer.mesh.instanceMatrix.needsUpdate = true;
    }
  }

/** Where an order's sled wants to be on its rail: running round, or rolling to where it waits. */
  private orderMover(entry: OrderSledEntry, tClock: number): RailMover {
    const key = entry.sessionId;
    const id = entry.routing.primaryWorkshop;
    if (entry.state === "working") {
      return {
        key, id, loops: true, rate: entry.speed * (TRANSIT_MAX_T - TRANSIT_MIN_T),
        start: TRANSIT_MIN_T + fract(entry.phase + tClock * entry.speed) * (TRANSIT_MAX_T - TRANSIT_MIN_T),
      };
    }
    let target: number;
    if (entry.state === "question") target = Math.max(0.72, Math.min(0.9, 0.88 - entry.trunkSlot * 0.045));
    else if (entry.state === "failed" || entry.state === "stopped") target = Math.max(0.24, Math.min(0.6, 0.56 - entry.trunkSlot * 0.06));
    else target = Math.max(TRANSIT_MIN_T, Math.min(0.22, 0.06 + entry.trunkSlot * 0.04));
    return { key, id, loops: false, rate: SETTLE_RATE, start: target, target };
  }

  /**
   * Moves every rail sled one step without letting any two overlap. Sleds are taken in the
   * order they reach the hub; each one moves only as far as the stretch ahead is free, so a
   * sled behind waits (a queue), and the sled in front can always move: nothing deadlocks.
   * A sled that comes round to its workshop again waits there until its exit is clear.
   */
  private advanceRail(movers: RailMover[], dt: number): void {
    const remaining = (m: RailMover): number => {
      const u = this.railU.get(m.key);
      if (u === null) return Infinity;
      return (1 - (u ?? m.start)) * this.curveLength[m.id];
    };
    movers.sort((a, b) => remaining(a) - remaining(b) || (a.key < b.key ? -1 : 1));
    this.placed.length = 0;
    for (const m of movers) {
      const prev = this.railU.get(m.key);
      let u: number | null;
      if (prev === undefined) {
        u = this.firstFree(m.id, m.start);
      } else if (prev === null) {
        u = this.isFree(m.id, TRANSIT_MIN_T) ? TRANSIT_MIN_T : null;
      } else {
        let next: number;
        if (m.target === undefined) next = prev + m.rate * dt;
        // A rail runs one way: a sled that stops past its waiting place stays where it is.
        else next = prev < m.target ? Math.min(m.target, prev + m.rate * dt) : prev;
        if (m.loops && next > TRANSIT_MAX_T) u = this.isFree(m.id, TRANSIT_MIN_T) ? TRANSIT_MIN_T : null;
        else u = next === prev || this.isFree(m.id, next) ? next : prev;
      }
      this.railU.set(m.key, u);
      if (u !== null) {
        this.placed.push({
          pos: this.railPoint(m.id, u, new Vector3()), dir: this.curves[m.id].getTangentAt(Math.max(0, Math.min(1, u)), new Vector3()),
          trunk: WORKSHOP_SITES[m.id].trunkIndex,
          remaining: (1 - u) * this.curveLength[m.id],
        });
      }
    }
    this.boxes.length = 0;
    for (const p of this.placed) this.boxes.push(this.sledBox(p.pos, p.dir));
  }

  /** The nearest free place at or behind `u` on a rail, or null when the whole way back is taken. */
  private firstFree(id: SpecialistWorkshopId, u: number): number | null {
    const step = SLED_BACKOFF_M / this.curveLength[id];
    for (let t = u; t >= TRANSIT_MIN_T - 1e-9; t -= step) if (this.isFree(id, t)) return t;
    return null;
  }

  /**
   * Whether a sled fits at `u`: clear of every sled already placed this frame, and on a
   * shared trunk at least a sled's gap behind the one ahead, counted along the way to the
   * hub, so two branches never feed sleds into their junction side by side.
   */
  private isFree(id: SpecialistWorkshopId, u: number): boolean {
    this.railPoint(id, u, this.probe);
    const trunk = WORKSHOP_SITES[id].trunkIndex;
    const remaining = (1 - u) * this.curveLength[id];
    if (this.person) {
      this.curves[id].getTangentAt(Math.max(0, Math.min(1, u)), this.probeDir);
      if (boxBlocks(this.sledBox(this.probe, this.probeDir), this.person.x, this.person.y, this.person.z, PERSON_ROOM_M)) return false;
    }
    for (const p of this.placed) {
      if (p.pos.distanceToSquared(this.probe) < SLED_GAP_M * SLED_GAP_M) return false;
      if (p.trunk === trunk && Math.abs(p.remaining - remaining) < SLED_GAP_M) return false;
    }
    return true;
  }

  private railPoint(id: SpecialistWorkshopId, u: number, out: Vector3): Vector3 {
    this.curves[id].getPointAt(Math.max(0, Math.min(1, u)), out);
    out.y -= this.branchOffsets[id];
    return out;
  }

  /** Where the person is, so sleds stop short of them; null when nobody walks the works. */
  setPerson(position: { x: number; y: number; z: number } | null): void {
    this.person = position ? { x: position.x, y: position.y, z: position.z } : null;
  }

  /** Every sled on the rails this frame as a box a person cannot walk into. */
  movingBoxes(): readonly MovingBox[] {
    return this.boxes;
  }

  private sledBox(pos: Vector3, dir: Vector3): MovingBox {
    const flat = Math.hypot(dir.x, dir.z) || 1;
    return {
      x: pos.x, y: pos.y, z: pos.z, dirX: dir.x / flat, dirZ: dir.z / flat,
      halfL: SLED_HALF_L_M, halfW: SLED_HALF_W_M, height: SLED_TALL_M,
    };
  }

  /** Smallest centre distance between two sleds on the rails, for audits; Infinity with fewer than two. */
  auditMinSledGap(): number {
    let best = Infinity;
    for (let i = 0; i < this.placed.length; i += 1) {
      for (let j = i + 1; j < this.placed.length; j += 1) best = Math.min(best, this.placed[i].pos.distanceTo(this.placed[j].pos));
    }
    return best;
  }

  private poseOrderSled(entry: OrderSledEntry, tClock: number): boolean {
    if (entry.state === "delivered") {
      entry.hitRoot.visible = true;
      const theta = (entry.deliveredSlot / entry.deliveredTotal) * Math.PI * 2 + tClock * HUB_ROTATE_SPEED;
      const cos = Math.cos(theta);
      const sin = Math.sin(theta);
      this.tmpPos.set(cos * HUB_STAGE_RADIUS, HUB_STAGE_Y, sin * HUB_STAGE_RADIUS);
      this.tmpDir.set(-cos, 0, -sin).normalize();
      this.applyPose(entry.hitRoot, entry.worldMatrix, this.tmpPos, this.tmpDir);
      entry.lastCurveT = TRANSIT_MAX_T;
      entry.posePos.set(this.tmpPos.x, this.tmpPos.y + POSE_HEIGHT, this.tmpPos.z);
      entry.poseDir.copy(this.tmpDir);
      return true;
    }
    const u = this.railU.get(entry.sessionId);
    entry.hitRoot.visible = u !== undefined && u !== null;
    if (u === undefined || u === null) return false;
    entry.lastCurveT = u;
    this.placeAlongCurve(entry.hitRoot, entry.worldMatrix, entry.routing.primaryWorkshop, u);
    entry.posePos.set(this.tmpPos.x, this.tmpPos.y + POSE_HEIGHT, this.tmpPos.z);
    entry.poseDir.copy(this.tmpDir);
    return true;
  }

  private placeAlongCurve(target: Group, outMatrix: Matrix4, id: SpecialistWorkshopId, u: number): void {
    const curve = this.curves[id];
    curve.getPointAt(u, this.tmpPos);
    this.tmpPos.y -= this.branchOffsets[id];
    curve.getTangentAt(u, this.tmpDir).normalize();
    this.applyPose(target, outMatrix, this.tmpPos, this.tmpDir);
  }

  private applyPose(target: Group, outMatrix: Matrix4, position: Vector3, forward: Vector3): void {
    this.tmpSide.crossVectors(forward, WORLD_UP);
    if (this.tmpSide.lengthSq() < 1e-6) this.tmpSide.set(0, 0, 1);
    else this.tmpSide.normalize();
    this.tmpUp.crossVectors(this.tmpSide, forward).normalize();
    this.tmpBasis.makeBasis(forward, this.tmpUp, this.tmpSide);
    this.tmpQuat.setFromRotationMatrix(this.tmpBasis);
    target.position.copy(position);
    target.quaternion.copy(this.tmpQuat);
    outMatrix.compose(position, this.tmpQuat, this.tmpScale.set(1, 1, 1));
  }
}
