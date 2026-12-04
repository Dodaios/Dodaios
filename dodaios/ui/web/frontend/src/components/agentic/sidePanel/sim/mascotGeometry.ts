import {
  BoxGeometry,
  ConeGeometry,
  CylinderGeometry,
  DodecahedronGeometry,
  OctahedronGeometry,
  SphereGeometry,
  type BufferGeometry,
} from "three";

import { mascotSpecFor, type MascotSpec } from "./mascotSpecs";

/**
 * Builds first-party low-poly 3D geometric totems for coding agents in the
 * simulation and factory views.
 *
 * Every solid is assembled from standard Three.js primitives (zero external
 * SVG parsing or texture uploads), sits flush on y = 0, is centred on x = 0,
 * and fits within `MASCOT_HEIGHT_M` metres so shadows, floor rings, hit boxes
 * and animations stay aligned across every runner.
 */

/** A figure's nominal height in metres. */
export const MASCOT_HEIGHT_M = 1;

export interface MascotPart {
  geometry: BufferGeometry;
  /** First-party fill colour as `#rrggbb`, or null to inherit theme ink. */
  fill: string | null;
  /** Dark visor/eye accent that stays legible on either theme. */
  eye: boolean;
}

export interface MascotSolid {
  parts: MascotPart[];
  /** The figure's width and thickness in metres; its height is `<= MASCOT_HEIGHT_M`. */
  widthM: number;
  depthM: number;
}

function placed(geometry: BufferGeometry, x: number, y: number, z: number): BufferGeometry {
  geometry.translate(x, y, z);
  return geometry;
}

function buildSilhouetteParts(spec: MascotSpec): MascotPart[] {
  const { accent, trim } = spec;
  const parts: MascotPart[] = [];

  switch (spec.silhouette) {
    case "arch": {
      // Twin tapered columns supporting a bridged crown.
      parts.push({ geometry: placed(new BoxGeometry(0.18, 0.72, 0.34), -0.22, 0.36, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.18, 0.72, 0.34), 0.22, 0.36, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.64, 0.2, 0.36), 0, 0.82, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.32, 0.08, 0.08), 0, 0.82, 0.16), fill: null, eye: true });
      break;
    }
    case "bot": {
      // Wide friendly geometric block figure with feet and twin eyes.
      parts.push({ geometry: placed(new BoxGeometry(0.76, 0.56, 0.38), 0, 0.44, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.2, 0.16, 0.32), -0.2, 0.08, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.2, 0.16, 0.32), 0.2, 0.08, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.46, 0.12, 0.3), 0, 0.78, 0), fill: trim, eye: false });
      for (const eye of spec.eyes ?? []) {
        parts.push({
          geometry: placed(new BoxGeometry(eye.width, eye.height, 0.08), eye.x, eye.y, 0.17),
          fill: null,
          eye: true,
        });
      }
      break;
    }
    case "beacon": {
      // Stepped hexagonal pedestal with faceted diamond beacon top.
      parts.push({ geometry: placed(new CylinderGeometry(0.28, 0.34, 0.52, 6), 0, 0.26, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new OctahedronGeometry(0.22, 0), 0, 0.74, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.26, 0.08, 0.08), 0, 0.4, 0.25), fill: null, eye: true });
      break;
    }
    case "prism": {
      // Triangular chamfered prism standing on a plinth.
      parts.push({ geometry: placed(new CylinderGeometry(0.34, 0.36, 0.14, 6), 0, 0.07, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new ConeGeometry(0.34, 0.78, 4), 0, 0.53, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.22, 0.08, 0.08), 0, 0.46, 0.19), fill: null, eye: true });
      break;
    }
    case "capsule": {
      // Rounded cylinder core with spherical dome cap.
      parts.push({ geometry: placed(new CylinderGeometry(0.28, 0.3, 0.54, 16), 0, 0.27, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new SphereGeometry(0.28, 16, 12), 0, 0.62, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.28, 0.09, 0.08), 0, 0.58, 0.25), fill: null, eye: true });
      break;
    }
    case "turret": {
      // Three-tier stacked geometric turret.
      parts.push({ geometry: placed(new BoxGeometry(0.58, 0.26, 0.42), 0, 0.13, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.46, 0.36, 0.38), 0, 0.44, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.3, 0.24, 0.3), 0, 0.74, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.24, 0.09, 0.08), 0, 0.48, 0.18), fill: null, eye: true });
      break;
    }
    case "monolith": {
      // Tall architectural slab with recessed crest bar.
      parts.push({ geometry: placed(new BoxGeometry(0.54, 0.84, 0.3), 0, 0.42, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.42, 0.1, 0.34), 0, 0.89, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.32, 0.09, 0.08), 0, 0.62, 0.14), fill: null, eye: true });
      break;
    }
    case "spire": {
      // Faceted obelisk spire with collar ring.
      parts.push({ geometry: placed(new CylinderGeometry(0.18, 0.32, 0.62, 8), 0, 0.31, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new ConeGeometry(0.22, 0.32, 8), 0, 0.78, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.24, 0.08, 0.08), 0, 0.48, 0.22), fill: null, eye: true });
      break;
    }
    case "orbiter": {
      // Pedestal with faceted dodecahedron head.
      parts.push({ geometry: placed(new CylinderGeometry(0.18, 0.3, 0.46, 12), 0, 0.23, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new DodecahedronGeometry(0.26, 0), 0, 0.68, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.24, 0.08, 0.08), 0, 0.68, 0.22), fill: null, eye: true });
      break;
    }
    case "frame": {
      // Architectural hollow-feeling framed block totem.
      parts.push({ geometry: placed(new BoxGeometry(0.62, 0.16, 0.34), 0, 0.08, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.16, 0.56, 0.34), -0.23, 0.44, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.16, 0.56, 0.34), 0.23, 0.44, 0), fill: accent, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.62, 0.16, 0.34), 0, 0.8, 0), fill: trim, eye: false });
      parts.push({ geometry: placed(new BoxGeometry(0.2, 0.24, 0.22), 0, 0.44, 0), fill: null, eye: true });
      break;
    }
  }

  return parts;
}

function normaliseSolid(parts: MascotPart[]): MascotSolid {
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;

  for (const part of parts) {
    part.geometry.computeBoundingBox();
    const box = part.geometry.boundingBox;
    if (!box) continue;
    minX = Math.min(minX, box.min.x);
    maxX = Math.max(maxX, box.max.x);
    minY = Math.min(minY, box.min.y);
    maxY = Math.max(maxY, box.max.y);
    minZ = Math.min(minZ, box.min.z);
    maxZ = Math.max(maxZ, box.max.z);
  }

  if (!Number.isFinite(minY)) return { parts: [], widthM: 0, depthM: 0 };

  const height = maxY - minY;
  const scale = height > MASCOT_HEIGHT_M ? MASCOT_HEIGHT_M / height : 1;
  const centerX = (minX + maxX) / 2;

  for (const part of parts) {
    part.geometry.translate(-centerX, -minY, 0);
    if (scale !== 1) part.geometry.scale(scale, scale, scale);
    part.geometry.computeVertexNormals();
    part.geometry.computeBoundingBox();
    part.geometry.computeBoundingSphere();
  }

  return {
    parts,
    widthM: (maxX - minX) * scale,
    depthM: (maxZ - minZ) * scale,
  };
}

/** Build the first-party solid for one agent spec. The caller owns the returned geometries. */
export function buildMascot(spec: MascotSpec): MascotSolid {
  return normaliseSolid(buildSilhouetteParts(spec));
}

/** The figure of an unlisted agent: a clean neutral block standing on the floor. */
export function buildPlainMascot(): MascotSolid {
  const width = MASCOT_HEIGHT_M * 0.56;
  const height = MASCOT_HEIGHT_M * 0.72;
  const depth = MASCOT_HEIGHT_M * 0.32;
  const geometry = new BoxGeometry(width, height, depth);
  geometry.translate(0, height / 2, 0);
  geometry.computeVertexNormals();
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return { parts: [{ geometry, fill: null, eye: false }], widthM: width, depthM: depth };
}

const solids = new Map<string, MascotSolid>();

/** The solid for an agent, built once per page: its geometric totem, or the plain block when unlisted. */
export function mascotSolidFor(agent: string): MascotSolid {
  const known = solids.get(agent);
  if (known) return known;
  const spec = mascotSpecFor(agent);
  let solid: MascotSolid;
  try {
    solid = spec ? buildMascot(spec) : buildPlainMascot();
  } catch {
    // A geometry failure still yields a standing fallback figure rather than crashing the scene.
    solid = buildPlainMascot();
  }
  if (solid.parts.length === 0) solid = buildPlainMascot();
  solids.set(agent, solid);
  return solid;
}
