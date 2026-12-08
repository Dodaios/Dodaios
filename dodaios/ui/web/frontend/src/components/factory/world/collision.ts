import { Matrix4, Vector3, type BufferGeometry, type Object3D } from "three";

import { overPatch, toWorld, type Patch } from "./walk";

/**
 * What a person bumps into in the Factory.
 *
 * `Walk` knows where there is floor; this knows where there is something in
 * the way at body height. It is built once from the world's own triangles:
 * every surface over or beside a walkable patch is sampled into a grid of
 * small columns, and each column keeps, as bits, the heights at which it is
 * solid. A person standing at a height is blocked by a column that is solid
 * between their knees and the top of their head, so a machine, a railing or a
 * wall stops them, while the floor under them and a beam well above them do
 * not. The camera uses the same columns so it never looks through a wall.
 *
 * Pure geometry: no rendering, no three.js scene state is kept.
 */

/** Grid cell edge in metres. */
export const CELL_M = 0.25;
/** The person's radius. */
export const BODY_RADIUS_M = 0.32;
/** Solid between these heights above the feet blocks the person. */
export const KNEE_M = 0.62;
export const HEAD_M = 1.78;
const SLICES = 128;
const WORDS = SLICES / 32;
/** How far beside a walkable patch geometry still counts. */
const MARGIN_M = 1.25;

export interface GridBounds { minX: number; maxX: number; minZ: number; maxZ: number; minY: number; maxY: number }

export class CollisionGrid {
  readonly nx: number;
  readonly nz: number;
  private readonly bits: Uint32Array;
  /** 1 where a cell is on or beside a walkable patch: only those are sampled. */
  private readonly near: Uint8Array;
  /** Running sums of `near` over rectangles, so "does this box touch a walkway" is four reads. */
  private nearSum: Int32Array = new Int32Array(0);
  /** Scratch polygons for clipping a triangle to a row of cells and then to one cell. */
  private readonly polyA = new Float64Array(3 * 16);
  private readonly polyB = new Float64Array(3 * 16);
  private readonly polyRow = new Float64Array(3 * 16);
  private readonly sliceH: number;
  /** Samples written, for checks. */
  samples = 0;

  constructor(readonly bounds: GridBounds) {
    this.nx = Math.max(1, Math.ceil((bounds.maxX - bounds.minX) / CELL_M));
    this.nz = Math.max(1, Math.ceil((bounds.maxZ - bounds.minZ) / CELL_M));
    this.bits = new Uint32Array(this.nx * this.nz * WORDS);
    this.near = new Uint8Array(this.nx * this.nz);
    this.sliceH = (bounds.maxY - bounds.minY) / SLICES;
  }

  /** A grid covering every patch, with room above the highest for a standing person. */
  static forPatches(patches: readonly Patch[]): CollisionGrid {
    let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const patch of patches) {
      for (const corner of patchCorners(patch)) {
        minX = Math.min(minX, corner.x); maxX = Math.max(maxX, corner.x);
        minZ = Math.min(minZ, corner.z); maxZ = Math.max(maxZ, corner.z);
        minY = Math.min(minY, corner.y); maxY = Math.max(maxY, corner.y);
      }
    }
    if (!Number.isFinite(minX)) { minX = -1; maxX = 1; minZ = -1; maxZ = 1; minY = 0; maxY = 0; }
    const grid = new CollisionGrid({
      minX: minX - MARGIN_M - 1, maxX: maxX + MARGIN_M + 1, minZ: minZ - MARGIN_M - 1, maxZ: maxZ + MARGIN_M + 1,
      minY: minY - 1, maxY: maxY + HEAD_M + 1.5,
    });
    grid.markNear(patches);
    grid.sumNear();
    return grid;
  }

  private markNear(patches: readonly Patch[]): void {
    const { minX, minZ } = this.bounds;
    for (const patch of patches) {
      let x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity;
      for (const corner of patchCorners(patch)) {
        x0 = Math.min(x0, corner.x); x1 = Math.max(x1, corner.x); z0 = Math.min(z0, corner.z); z1 = Math.max(z1, corner.z);
      }
      const i0 = Math.max(0, Math.floor((x0 - MARGIN_M - minX) / CELL_M));
      const i1 = Math.min(this.nx - 1, Math.floor((x1 + MARGIN_M - minX) / CELL_M));
      const k0 = Math.max(0, Math.floor((z0 - MARGIN_M - minZ) / CELL_M));
      const k1 = Math.min(this.nz - 1, Math.floor((z1 + MARGIN_M - minZ) / CELL_M));
      for (let k = k0; k <= k1; k += 1) {
        for (let i = i0; i <= i1; i += 1) {
          const cx = minX + (i + 0.5) * CELL_M;
          const cz = minZ + (k + 0.5) * CELL_M;
          if (overPatch(patch, cx, cz, MARGIN_M)) this.near[k * this.nx + i] = 1;
        }
      }
    }
  }

  private sumNear(): void {
    const w = this.nx + 1;
    const sum = new Int32Array(w * (this.nz + 1));
    for (let k = 0; k < this.nz; k += 1) {
      let row = 0;
      for (let i = 0; i < this.nx; i += 1) {
        row += this.near[k * this.nx + i];
        sum[(k + 1) * w + i + 1] = sum[k * w + i + 1] + row;
      }
    }
    this.nearSum = sum;
  }

  /** Record a solid point. */
  mark(x: number, y: number, z: number): void {
    const cell = this.cellAt(x, z);
    if (cell < 0 || this.near[cell] === 0) return;
    const slice = Math.floor((y - this.bounds.minY) / this.sliceH);
    if (slice < 0 || slice >= SLICES) return;
    this.bits[cell * WORDS + (slice >> 5)] |= 1 << (slice & 31);
    this.samples += 1;
  }

  /** Sample every triangle of a geometry placed by `matrix` (and each instance's own matrix). */
  addGeometry(geometry: BufferGeometry, matrix: Matrix4): void {
    const position = geometry.getAttribute("position");
    if (!position) return;
    const index = geometry.getIndex();
    const count = index ? index.count : position.count;
    const e = matrix.elements;
    const { minX, maxX, minZ, maxZ, minY, maxY } = this.bounds;
    const read = (i: number, out: Float64Array, o: number) => {
      const v = index ? index.getX(i) : i;
      const x = position.getX(v), y = position.getY(v), z = position.getZ(v);
      out[o] = e[0] * x + e[4] * y + e[8] * z + e[12];
      out[o + 1] = e[1] * x + e[5] * y + e[9] * z + e[13];
      out[o + 2] = e[2] * x + e[6] * y + e[10] * z + e[14];
    };
    const t = new Float64Array(9);
    for (let i = 0; i + 2 < count; i += 3) {
      read(i, t, 0); read(i + 1, t, 3); read(i + 2, t, 6);
      const ax = t[0], ay = t[1], az = t[2], bx = t[3], by = t[4], bz = t[5], cx = t[6], cy = t[7], cz = t[8];
      if (Math.max(ax, bx, cx) < minX || Math.min(ax, bx, cx) > maxX) continue;
      if (Math.max(az, bz, cz) < minZ || Math.min(az, bz, cz) > maxZ) continue;
      if (Math.max(ay, by, cy) < minY || Math.min(ay, by, cy) > maxY) continue;
      this.addTriangle(t);
    }
  }

  /**
   * Marks a triangle exactly: it is clipped to each row of cells it crosses, then to each
   * walkway cell in that row, and the cell is solid over the height the clipped piece spans.
   * The work is one clip per cell the triangle covers, so a wall costs what it covers.
   */
  private addTriangle(tri: Float64Array): void {
    const { minX, minZ, minY, maxY } = this.bounds;
    if (Math.max(tri[1], tri[4], tri[7]) < minY || Math.min(tri[1], tri[4], tri[7]) > maxY) return;
    const x0 = Math.min(tri[0], tri[3], tri[6]), x1 = Math.max(tri[0], tri[3], tri[6]);
    const z0 = Math.min(tri[2], tri[5], tri[8]), z1 = Math.max(tri[2], tri[5], tri[8]);
    const i0 = Math.max(0, Math.floor((x0 - minX) / CELL_M)), i1 = Math.min(this.nx - 1, Math.floor((x1 - minX) / CELL_M));
    const k0 = Math.max(0, Math.floor((z0 - minZ) / CELL_M)), k1 = Math.min(this.nz - 1, Math.floor((z1 - minZ) / CELL_M));
    if (i0 > i1 || k0 > k1 || !this.anyNear(i0, i1, k0, k1)) return;
    const row = this.polyRow, a = this.polyA, b = this.polyB;
    for (let k = k0; k <= k1; k += 1) {
      if (!this.anyNear(i0, i1, k, k)) continue;
      const zLo = minZ + k * CELL_M;
      let n = clipPlane(tri, 3, a, 2, zLo, 1);
      n = clipPlane(a, n, row, 2, zLo + CELL_M, -1);
      if (n === 0) continue;
      let rx0 = Infinity, rx1 = -Infinity;
      for (let p = 0; p < n; p += 1) { rx0 = Math.min(rx0, row[p * 3]); rx1 = Math.max(rx1, row[p * 3]); }
      const ia = Math.max(i0, Math.floor((rx0 - minX) / CELL_M)), ib = Math.min(i1, Math.floor((rx1 - minX) / CELL_M));
      for (let i = ia; i <= ib; i += 1) {
        const cell = k * this.nx + i;
        if (this.near[cell] === 0) continue;
        const xLo = minX + i * CELL_M;
        let m = clipPlane(row, n, a, 0, xLo, 1);
        m = clipPlane(a, m, b, 0, xLo + CELL_M, -1);
        if (m === 0) continue;
        let y0 = Infinity, y1 = -Infinity;
        for (let p = 0; p < m; p += 1) { y0 = Math.min(y0, b[p * 3 + 1]); y1 = Math.max(y1, b[p * 3 + 1]); }
        this.markSpan(cell, y0, y1);
      }
    }
  }

  /** Solid in a column from one height to another. */
  private markSpan(cell: number, y0: number, y1: number): void {
    const s0 = Math.max(0, Math.floor((y0 - this.bounds.minY) / this.sliceH));
    const s1 = Math.min(SLICES - 1, Math.floor((y1 - this.bounds.minY) / this.sliceH));
    if (s1 < s0) return;
    const base = cell * WORDS;
    for (let w = s0 >> 5; w <= s1 >> 5; w += 1) {
      const lo = Math.max(s0, w << 5) - (w << 5);
      const hi = Math.min(s1, (w << 5) + 31) - (w << 5);
      const span = hi - lo + 1;
      this.bits[base + w] |= (span === 32 ? 0xffffffff : ((1 << span) - 1)) << lo;
    }
    this.samples += 1;
  }

  private anyNear(i0: number, i1: number, k0: number, k1: number): boolean {
    const w = this.nx + 1;
    const sum = this.nearSum;
    return sum[(k1 + 1) * w + i1 + 1] - sum[k0 * w + i1 + 1] - sum[(k1 + 1) * w + i0] + sum[k0 * w + i0] > 0;
  }

  /** Sample every visible mesh under `root`, skipping the given subtrees and anything that moves on its own. */
  addScene(root: Object3D, skip: ReadonlySet<Object3D>): void {
    root.updateMatrixWorld(true);
    const instance = new Matrix4();
    const placed = new Matrix4();
    const visit = (node: Object3D): void => {
      if (!node.visible || skip.has(node)) return;
      const mesh = node as Object3D & {
        isMesh?: boolean; isSkinnedMesh?: boolean; isInstancedMesh?: boolean; count?: number;
        geometry?: BufferGeometry; material?: { visible?: boolean } | { visible?: boolean }[];
        getMatrixAt?: (i: number, m: Matrix4) => void;
      };
      if (mesh.isMesh && !mesh.isSkinnedMesh && mesh.geometry) {
        const material = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material;
        if (material?.visible !== false) {
          if (mesh.isInstancedMesh && mesh.getMatrixAt) {
            for (let i = 0; i < (mesh.count ?? 0); i += 1) {
              mesh.getMatrixAt(i, instance);
              this.addGeometry(mesh.geometry, placed.multiplyMatrices(node.matrixWorld, instance));
            }
          } else {
            this.addGeometry(mesh.geometry, node.matrixWorld);
          }
        }
      }
      for (const child of node.children) visit(child);
    };
    visit(root);
  }

  private cellAt(x: number, z: number): number {
    const i = Math.floor((x - this.bounds.minX) / CELL_M);
    const k = Math.floor((z - this.bounds.minZ) / CELL_M);
    if (i < 0 || k < 0 || i >= this.nx || k >= this.nz) return -1;
    return k * this.nx + i;
  }

  /** Whether the column at a point is solid anywhere between two heights. */
  solid(x: number, z: number, y0: number, y1: number): boolean {
    const cell = this.cellAt(x, z);
    if (cell < 0) return false;
    let s0 = Math.floor((y0 - this.bounds.minY) / this.sliceH);
    let s1 = Math.floor((y1 - this.bounds.minY) / this.sliceH);
    if (s1 < 0 || s0 >= SLICES) return false;
    s0 = Math.max(0, s0);
    s1 = Math.min(SLICES - 1, s1);
    const base = cell * WORDS;
    for (let s = s0; s <= s1; s += 1) if (this.bits[base + (s >> 5)] & (1 << (s & 31))) return true;
    return false;
  }

  /** Whether a person with their feet at `feetY` fits at (x, z). */
  fits(x: number, feetY: number, z: number, radius = BODY_RADIUS_M): boolean {
    const y0 = feetY + KNEE_M;
    const y1 = feetY + HEAD_M;
    const r2 = (radius + CELL_M * 0.35) ** 2;
    const reach = Math.ceil(radius / CELL_M) + 1;
    const ci = Math.floor((x - this.bounds.minX) / CELL_M);
    const ck = Math.floor((z - this.bounds.minZ) / CELL_M);
    for (let dk = -reach; dk <= reach; dk += 1) {
      for (let di = -reach; di <= reach; di += 1) {
        // A cell counts when its centre is within the body, widened by a little of the cell
        // (a solid sample may sit anywhere in it), so railings do not narrow a walkway twice.
        const cx = this.bounds.minX + (ci + di + 0.5) * CELL_M;
        const cz = this.bounds.minZ + (ck + dk + 0.5) * CELL_M;
        if ((cx - x) ** 2 + (cz - z) ** 2 > r2) continue;
        if (this.solid(cx, cz, y0, y1)) return false;
      }
    }
    return true;
  }

  /**
   * How far the camera may go from `from` along the unit vector `dir` before
   * a solid column is in the way, up to `max`.
   */
  clearDistance(from: Vector3, dir: Vector3, max: number, pad = 0.3): number {
    const step = CELL_M * 0.5;
    for (let d = step; d <= max; d += step) {
      const x = from.x + dir.x * d, y = from.y + dir.y * d, z = from.z + dir.z * d;
      if (this.solid(x, z, y - 0.22, y + 0.22)) return Math.max(0.2, d - pad);
    }
    return max;
  }

  /** The nearest place to (x, z) where a person fits, searching outwards in rings; null if none within `maxR`. */
  nearestFit(x: number, feetY: number, z: number, ok: (x: number, z: number) => boolean, maxR = 4): { x: number; z: number } | null {
    if (this.fits(x, feetY, z) && ok(x, z)) return { x, z };
    for (let r = CELL_M; r <= maxR; r += CELL_M) {
      const n = Math.max(8, Math.ceil((2 * Math.PI * r) / CELL_M));
      for (let i = 0; i < n; i += 1) {
        const a = (i / n) * Math.PI * 2;
        const px = x + Math.cos(a) * r, pz = z + Math.sin(a) * r;
        if (this.fits(px, feetY, pz) && ok(px, pz)) return { x: px, z: pz };
      }
    }
    return null;
  }
}

/**
 * Clips a polygon (x, y, z triples) to one side of an axis-aligned plane: keeps the part where
 * `side * (coordinate - value) >= 0`. Returns the number of vertices written to `out`.
 */
function clipPlane(src: Float64Array, n: number, out: Float64Array, axis: 0 | 2, value: number, side: 1 | -1): number {
  let m = 0;
  for (let p = 0; p < n; p += 1) {
    const q = (p + 1) % n;
    const pa = side * (src[p * 3 + axis] - value);
    const qa = side * (src[q * 3 + axis] - value);
    if (pa >= 0) {
      out[m * 3] = src[p * 3]; out[m * 3 + 1] = src[p * 3 + 1]; out[m * 3 + 2] = src[p * 3 + 2];
      m += 1;
    }
    if ((pa >= 0) !== (qa >= 0)) {
      const t = pa / (pa - qa);
      out[m * 3] = src[p * 3] + (src[q * 3] - src[p * 3]) * t;
      out[m * 3 + 1] = src[p * 3 + 1] + (src[q * 3 + 1] - src[p * 3 + 1]) * t;
      out[m * 3 + 2] = src[p * 3 + 2] + (src[q * 3 + 2] - src[p * 3 + 2]) * t;
      m += 1;
    }
  }
  return m;
}

function patchCorners(patch: Patch): { x: number; y: number; z: number }[] {
  const lift = patch.lift?.() ?? 0;
  if (patch.radius !== undefined) {
    const c = toWorld(patch.frame, patch.x0, patch.y0 + lift, patch.z0);
    return [
      { x: c.x - patch.radius, y: c.y, z: c.z - patch.radius },
      { x: c.x + patch.radius, y: c.y, z: c.z + patch.radius },
    ];
  }
  return [
    toWorld(patch.frame, patch.x0, patch.y0 + lift, patch.z0), toWorld(patch.frame, patch.x1, patch.y1 + lift, patch.z0),
    toWorld(patch.frame, patch.x0, patch.y0 + lift, patch.z1), toWorld(patch.frame, patch.x1, patch.y1 + lift, patch.z1),
  ];
}

/**
 * Which of `targets` a person can walk to from `from`, over floor that `walk`
 * knows and past everything the grid holds. Steps on the grid's own lattice;
 * jumps are not used, so a target reached here is reached on foot.
 */
export function walkableReach(
  walk: { footing(x: number, y: number, z: number): { y: number } | null },
  grid: CollisionGrid,
  from: { x: number; y: number; z: number },
  targets: readonly { x: number; y: number; z: number }[],
  onVisit?: (i: number, k: number, y: number) => void,
): boolean[] {
  const { minX, minZ } = grid.bounds;
  const seen = new Map<number, number[]>();
  const key = (i: number, k: number) => k * grid.nx + i;
  const visited = (i: number, k: number, y: number): boolean => {
    const ys = seen.get(key(i, k));
    if (!ys) { seen.set(key(i, k), [y]); return false; }
    if (ys.some((known) => Math.abs(known - y) < 0.3)) return true;
    ys.push(y);
    return false;
  };
  const queue: [number, number, number][] = [];
  const i0 = Math.floor((from.x - minX) / CELL_M);
  const k0 = Math.floor((from.z - minZ) / CELL_M);
  visited(i0, k0, from.y);
  queue.push([i0, k0, from.y]);
  const reached = targets.map(() => false);
  const goals = targets.map((t) => ({ i: Math.floor((t.x - minX) / CELL_M), k: Math.floor((t.z - minZ) / CELL_M), y: t.y }));
  for (let head = 0; head < queue.length; head += 1) {
    const [i, k, y] = queue[head];
    onVisit?.(i, k, y);
    goals.forEach((g, n) => { if (!reached[n] && Math.abs(g.i - i) <= 2 && Math.abs(g.k - k) <= 2 && Math.abs(g.y - y) < 0.6) reached[n] = true; });
    if (reached.every(Boolean)) break;
    for (const [di, dk] of [[1, 0], [-1, 0], [0, 1], [0, -1]] as const) {
      const ni = i + di, nk = k + dk;
      if (ni < 0 || nk < 0 || ni >= grid.nx || nk >= grid.nz) continue;
      const x = minX + (ni + 0.5) * CELL_M, z = minZ + (nk + 0.5) * CELL_M;
      const floor = walk.footing(x, y, z);
      if (!floor || !grid.fits(x, floor.y, z, BODY_RADIUS_M * 0.9)) continue;
      if (visited(ni, nk, floor.y)) continue;
      queue.push([ni, nk, floor.y]);
    }
  }
  return reached;
}

/**
 * Something that moves through the works (a sled), as an upright box: centre of its base,
 * the unit direction it faces in plan, half its length and width, and its height.
 */
export interface MovingBox {
  x: number;
  y: number;
  z: number;
  dirX: number;
  dirZ: number;
  halfL: number;
  halfW: number;
  height: number;
}

/** Whether a body of `radius` with feet at `feetY` at (x, z) would overlap a moving box. */
export function boxBlocks(box: MovingBox, x: number, feetY: number, z: number, radius: number): boolean {
  if (feetY + HEAD_M < box.y || feetY > box.y + box.height) return false;
  const dx = x - box.x;
  const dz = z - box.z;
  const along = dx * box.dirX + dz * box.dirZ;
  const across = dz * box.dirX - dx * box.dirZ;
  return Math.abs(along) < box.halfL + radius && Math.abs(across) < box.halfW + radius;
}
