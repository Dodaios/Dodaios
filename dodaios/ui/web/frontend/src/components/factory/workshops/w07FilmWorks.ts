import {
  AdditiveBlending, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color,
  ConeGeometry, CylinderGeometry, DoubleSide, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, PlaneGeometry, Quaternion, ShaderMaterial, SRGBColorSpace,
  TorusGeometry, Vector3, type Material, type Object3D,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { createFilmstripShaderMaterial } from "../shaders/industrialShaders";
import type { GlbKit } from "../world/glbKit";
import { siteToWorld, type WorkshopSite } from "../world/topology";
import type { WorkshopModule, WorkshopUpdateContext } from "./types";

const REEL_AXLE_Y = 3.0;
const REEL_POS = new Vector3(4.2, 0.2, -0.5);
const GATE_POS = new Vector3(-4.2, 0.2, 0.4);
const REAR_GANTRY_Z = -2.95; // Tucked cleanly behind projector gate, filmstrip & cinema reel
const REEL_ROTATING_NODES = new Set<string>([
  "ReelCopperCoil", "ReelBrassFlanges", "ReelPolishedBrass", "ReelBronzeTrim", "ReelSteelAxle",
]);

const BEAM_VERT = `varying vec2 vUv; void main(){ vUv=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0); }`;
const BEAM_FRAG = `
uniform vec3 uColor; uniform float uOpacity; varying vec2 vUv;
void main(){
  float along = smoothstep(0.0,0.16,vUv.y)*smoothstep(1.0,0.12,vUv.y);
  float edge = pow(sin(clamp(vUv.x,0.0,1.0)*3.14159265),0.85);
  gl_FragColor = vec4(uColor*0.78, along*(0.38+0.62*edge)*uOpacity);
}`;

function createRadialGlowTexture(innerHex: string, midHex: string): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 128;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const grad = ctx.createRadialGradient(64, 64, 4, 64, 64, 62);
  grad.addColorStop(0.0, innerHex);
  grad.addColorStop(0.38, midHex);
  grad.addColorStop(1.0, "rgba(0,0,0,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 128, 128);
  const tex = new CanvasTexture(canvas);
  tex.colorSpace = SRGBColorSpace;
  return tex;
}

function buildGeometryFromIndices(src: BufferGeometry, triIndices: readonly number[], offsetY: number): BufferGeometry {
  const pos = src.getAttribute("position");
  const norm = src.getAttribute("normal");
  const uv = src.getAttribute("uv");
  const count = triIndices.length;
  const positions = new Float32Array(count * 3);
  const normals = norm ? new Float32Array(count * 3) : null;
  const uvs = uv ? new Float32Array(count * 2) : null;
  for (let i = 0; i < count; i += 1) {
    const idx = triIndices[i];
    positions[i * 3] = pos.getX(idx);
    positions[i * 3 + 1] = pos.getY(idx) - offsetY;
    positions[i * 3 + 2] = pos.getZ(idx);
    if (normals && norm) { normals[i * 3] = norm.getX(idx); normals[i * 3 + 1] = norm.getY(idx); normals[i * 3 + 2] = norm.getZ(idx); }
    if (uvs && uv) { uvs[i * 2] = uv.getX(idx); uvs[i * 2 + 1] = uv.getY(idx); }
  }
  const out = new BufferGeometry();
  out.setAttribute("position", new BufferAttribute(positions, 3));
  if (normals) out.setAttribute("normal", new BufferAttribute(normals, 3));
  else out.computeVertexNormals();
  if (uvs) out.setAttribute("uv", new BufferAttribute(uvs, 2));
  out.computeBoundingBox();
  out.computeBoundingSphere();
  return out;
}

/** Splits a cinema reel mesh into bolted pedestal vs rotating spoked-wheel triangles. */
function splitCinemaReelMesh(mesh: Mesh, wheelPivot: Group, disposableGeos: BufferGeometry[]): void {
  const geo = mesh.geometry;
  const pos = geo.getAttribute("position");
  if (!pos) return;
  const index = geo.getIndex();
  const triCount = index ? Math.floor(index.count / 3) : Math.floor(pos.count / 3);
  const staticIdx: number[] = [];
  const wheelIdx: number[] = [];

  for (let t = 0; t < triCount; t += 1) {
    const i0 = index ? index.getX(t * 3) : t * 3;
    const i1 = index ? index.getX(t * 3 + 1) : t * 3 + 1;
    const i2 = index ? index.getX(t * 3 + 2) : t * 3 + 2;
    const cy = (pos.getY(i0) + pos.getY(i1) + pos.getY(i2)) / 3;
    const cz = (pos.getZ(i0) + pos.getZ(i1) + pos.getZ(i2)) / 3;
    if ((cy > 0.36 && Math.abs(cz) < 0.89) || (cy > 2.1 && Math.abs(cz) > 1.38)) wheelIdx.push(i0, i1, i2);
    else staticIdx.push(i0, i1, i2);
  }
  if (wheelIdx.length === 0) return;

  const wheelGeo = buildGeometryFromIndices(geo, wheelIdx, REEL_AXLE_Y);
  disposableGeos.push(wheelGeo);
  const wheelMesh = new Mesh(wheelGeo, mesh.material);
  wheelMesh.name = `${mesh.name}_Rotating`;
  wheelMesh.castShadow = mesh.castShadow;
  wheelMesh.receiveShadow = mesh.receiveShadow;
  wheelPivot.add(wheelMesh);

  if (staticIdx.length > 0) {
    const staticGeo = buildGeometryFromIndices(geo, staticIdx, 0);
    disposableGeos.push(staticGeo);
    mesh.geometry = staticGeo;
  } else {
    mesh.visible = false;
  }
}

function paintFilmTallyPlate(canvas: HTMLCanvasElement, title: string, subtitle: string, activeCount: number): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#1a130c"; ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = "#c89644"; ctx.lineWidth = 6; ctx.strokeRect(5, 5, w - 10, h - 10);
  ctx.fillStyle = "#e6b44c"; ctx.fillRect(14, 14, w - 28, 8);
  ctx.fillStyle = "#f4dfb8"; ctx.font = '700 22px "JetBrains Mono", monospace'; ctx.fillText("W07 FILM WORKS", 18, 52);
  ctx.fillStyle = "#f2c254"; ctx.font = '600 18px "JetBrains Mono", monospace'; ctx.fillText(title.slice(0, 24), 18, 84);
  ctx.fillStyle = "#b8a382"; ctx.font = '500 15px "JetBrains Mono", monospace'; ctx.fillText(subtitle.slice(0, 28), 18, 112);
  ctx.fillStyle = activeCount > 0 ? "#74e39b" : "#9c7138";
  ctx.fillText(activeCount > 0 ? `REEL ACTIVE (${activeCount})` : "STANDBY LOOP", 18, 138);
}

function makeSprocketRoller(
  radius: number, width: number, brassMat: Material, bronzeMat: Material, steelMat: Material, geos: BufferGeometry[],
): Group {
  const roller = new Group();
  const drumGeo = new CylinderGeometry(radius, radius, width, 18);
  drumGeo.rotateX(Math.PI * 0.5);
  const flangeGeo = new TorusGeometry(radius + 0.04, 0.032, 8, 20);
  const spokeGeo = new BoxGeometry(radius * 1.8, 0.055, width * 0.6);
  const axleGeo = new CylinderGeometry(0.065, 0.065, width + 0.34, 12);
  axleGeo.rotateX(Math.PI * 0.5);
  geos.push(drumGeo, flangeGeo, spokeGeo, axleGeo);

  roller.add(new Mesh(drumGeo, brassMat), new Mesh(axleGeo, steelMat));
  for (const sz of [-1, 1]) {
    const flange = new Mesh(flangeGeo, bronzeMat);
    flange.position.z = sz * (width * 0.48);
    roller.add(flange);
  }
  for (let i = 0; i < 3; i += 1) {
    const spoke = new Mesh(spokeGeo, bronzeMat);
    spoke.rotation.z = (i * Math.PI) / 3;
    roller.add(spoke);
  }
  return roller;
}

/** Instanced slim dark flanged H-beam steel stanchions tucked behind machinery. */
function buildRearFlangedStanchions(
  xs: readonly number[],
  z: number,
  height: number,
  darkSteelMat: Material,
  brassMat: Material,
  geos: BufferGeometry[],
  instanced: InstancedMesh[],
  parent: Group,
): void {
  const n = xs.length;
  const webGeo = new BoxGeometry(0.09, height, 0.22);
  const flangeGeo = new BoxGeometry(0.22, height, 0.045);
  const baseGeo = new BoxGeometry(0.4, 0.12, 0.4);
  const collarGeo = new BoxGeometry(0.28, 0.14, 0.28);
  geos.push(webGeo, flangeGeo, baseGeo, collarGeo);

  const webs = new InstancedMesh(webGeo, darkSteelMat, n);
  const flanges = new InstancedMesh(flangeGeo, darkSteelMat, n * 2);
  const bases = new InstancedMesh(baseGeo, brassMat, n);
  const collars = new InstancedMesh(collarGeo, brassMat, n * 2);
  const m = new Matrix4();
  const midY = height * 0.5;
  for (let i = 0; i < n; i += 1) {
    const sx = xs[i];
    webs.setMatrixAt(i, m.makeTranslation(sx, midY, z));
    flanges.setMatrixAt(i * 2, m.makeTranslation(sx, midY, z - 0.095));
    flanges.setMatrixAt(i * 2 + 1, m.makeTranslation(sx, midY, z + 0.095));
    bases.setMatrixAt(i, m.makeTranslation(sx, 0.06, z));
    collars.setMatrixAt(i * 2, m.makeTranslation(sx, height * 0.35, z));
    collars.setMatrixAt(i * 2 + 1, m.makeTranslation(sx, height * 0.72, z));
  }
  webs.instanceMatrix.needsUpdate = true;
  flanges.instanceMatrix.needsUpdate = true;
  bases.instanceMatrix.needsUpdate = true;
  collars.instanceMatrix.needsUpdate = true;
  instanced.push(webs, flanges, bases, collars);
  parent.add(webs, flanges, bases, collars);
}

export function buildW07FilmWorks(kit: GlbKit, site: WorkshopSite, detail: 0 | 1 | 2): WorkshopModule {
  const group = new Group();
  group.name = "workshop_w07_film_works";
  group.position.set(site.x, site.y, site.z);
  group.rotation.y = site.yaw;

  const disposableGeos: BufferGeometry[] = [];
  const disposableMats: Material[] = [];
  const disposableTextures: CanvasTexture[] = [];
  const localInstanced: InstancedMesh[] = [];

  const metal = (color: string, metalness: number, roughness: number, envMapIntensity = 1.2): MeshStandardMaterial => {
    const mat = new MeshStandardMaterial({ color, metalness, roughness, envMapIntensity });
    disposableMats.push(mat);
    return mat;
  };
  const addBox = (w: number, h: number, d: number, mat: Material, x: number, y: number, z: number, parent: Group = group): Mesh => {
    const geo = new BoxGeometry(w, h, d);
    disposableGeos.push(geo);
    const mesh = new Mesh(geo, mat);
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  };

  const ironMat = metal("#1e2228", 0.8, 0.58, 1.1);
  const bronzeMat = metal("#805b2c", 0.85, 0.44, 1.2);
  const brassMat = metal("#be8d3c", 0.88, 0.34, 1.25);
  const copperMat = metal("#c46d3a", 0.9, 0.28, 1.28);
  const steelMat = metal("#4e5660", 0.88, 0.36, 1.2);

  // 1. Grounded dark-iron machinery plinths (Y = -0.02 .. 0.20, zero coplanar overlap at Y = 0)
  addBox(4.1, 0.22, 3.1, ironMat, REEL_POS.x, 0.09, REEL_POS.z);
  addBox(2.3, 0.22, 2.0, ironMat, GATE_POS.x, 0.09, GATE_POS.z);

  // 2. Colossal copper-and-brass spoked cinema reel mounted on the right
  const reelRoot = kit.clone("w07_cinema_reel");
  reelRoot.position.copy(REEL_POS);
  const reelWheelPivot = new Group();
  reelWheelPivot.name = "w07_reel_wheel_pivot";
  reelWheelPivot.position.set(0, REEL_AXLE_Y, 0);
  reelRoot.add(reelWheelPivot);

  const reelMeshes: Mesh[] = [];
  reelRoot.traverse((node) => { if (node instanceof Mesh && REEL_ROTATING_NODES.has(node.name)) reelMeshes.push(node); });
  for (const mesh of reelMeshes) splitCinemaReelMesh(mesh, reelWheelPivot, disposableGeos);
  group.add(reelRoot);

  // 3. Heavy projector gate on the left + spinning brass sprocket rollers & toned-down aperture window
  const gateRoot = kit.clone("w07_projector_gate");
  gateRoot.position.copy(GATE_POS);
  gateRoot.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    if (node.name === "GateProjectorApertureGlow" || node.material.name === "M_WeldArc") {
      const toned = node.material.clone();
      toned.color.set("#cce8ff");
      toned.emissive.set("#7ec8f8");
      toned.emissiveIntensity = 0.95; // Controlled crisp glow — zero white-out supernova
      node.material = toned;
      disposableMats.push(toned);
    }
  });
  group.add(gateRoot);

  const upperSprocket = makeSprocketRoller(0.32, 0.66, brassMat, bronzeMat, steelMat, disposableGeos);
  upperSprocket.position.set(-3.26, 2.94, 0.76);
  const lowerSprocket = makeSprocketRoller(0.32, 0.66, brassMat, bronzeMat, steelMat, disposableGeos);
  lowerSprocket.position.set(-3.26, 1.04, 0.76);
  const frontFlywheel = makeSprocketRoller(0.72, 0.26, copperMat, brassMat, steelMat, disposableGeos);
  frontFlywheel.position.set(-4.95, 1.08, 1.38);
  group.add(upperSprocket, lowerSprocket, frontFlywheel);
  addBox(0.18, 2.86, 0.22, ironMat, -3.26, 1.63, 0.34);

  // 4. Delicate cool-white volumetric projector aperture cone (opacity strictly <= 0.14, toneMapped)
  const makeBeamMat = (name: string, hex: string, opacity: number): ShaderMaterial => {
    const mat = new ShaderMaterial({
      name, vertexShader: BEAM_VERT, fragmentShader: BEAM_FRAG, transparent: true,
      depthWrite: false, blending: AdditiveBlending, side: DoubleSide, toneMapped: true, fog: false,
      uniforms: { uColor: { value: new Color(hex) }, uOpacity: { value: opacity } },
    });
    disposableMats.push(mat);
    return mat;
  };
  const beamMatOuter = makeBeamMat("W07ProjectorBeamOuter", "#8fd2f8", 0.08);
  const beamMatCore = makeBeamMat("W07ProjectorBeamCore", "#d2f0ff", 0.12);
  const outerBeamGeo = new ConeGeometry(0.86, 3.2, 24, 1, true);
  outerBeamGeo.translate(0, -1.6, 0);
  const coreBeamGeo = new ConeGeometry(0.36, 2.2, 18, 1, true);
  coreBeamGeo.translate(0, -1.1, 0);
  disposableGeos.push(outerBeamGeo, coreBeamGeo);

  const beamGroup = new Group();
  beamGroup.position.set(-4.18, 1.92, 0.68);
  beamGroup.rotation.set(0.32, 0, 1.18);
  const outerBeamMesh = new Mesh(outerBeamGeo, beamMatOuter);
  outerBeamMesh.renderOrder = 6;
  const coreBeamMesh = new Mesh(coreBeamGeo, beamMatCore);
  coreBeamMesh.renderOrder = 7;
  beamGroup.add(outerBeamMesh, coreBeamMesh);
  group.add(beamGroup);

  // 5. Sweeping S-curved backlit filmstrip ribbon with vivid 4-frame flapping mechanical bird shader
  const filmstripShader = createFilmstripShaderMaterial({
    frameCount: 4.0, scrollSpeed: 0.14, flapSpeed: 0.38, borderGlow: 0.92,
  });
  disposableMats.push(filmstripShader);
  const filmstripRoot = kit.clone("w07_filmstrip_ribbon");
  filmstripRoot.position.set(-0.15, 1.55, 0.06);
  filmstripRoot.rotation.z = 0.14;
  filmstripRoot.scale.set(0.86, 0.96, 1.0);
  filmstripRoot.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    const mat = node.material;
    if (node.name === "FilmstripFramesWindow" || (!Array.isArray(mat) && mat.name === "M_FilmFrames")) {
      node.material = filmstripShader;
    } else if (mat instanceof MeshStandardMaterial && mat.name === "M_CelluloidAmber") {
      const tonedAmber = mat.clone();
      tonedAmber.emissiveIntensity = 0.62; // Warm backlit amber border, zero bloom bleed onto bird frames
      node.material = tonedAmber;
      disposableMats.push(tonedAmber);
    }
  });
  group.add(filmstripRoot);

  // 6. Subtle warm copper-amber rim glow behind the colossal cinema reel (toneMapped, non-blinding)
  const amberGlowTex = createRadialGlowTexture("rgba(232, 146, 56, 0.72)", "rgba(196, 86, 22, 0.3)");
  if (amberGlowTex) disposableTextures.push(amberGlowTex);
  const reelBacklightMat = new MeshBasicMaterial({
    map: amberGlowTex ?? undefined, color: new Color("#d86a1e"), transparent: true, opacity: 0.18,
    depthWrite: false, blending: AdditiveBlending, side: DoubleSide, toneMapped: true, fog: false,
  });
  const backlightGeo = new PlaneGeometry(4.4, 4.4);
  disposableMats.push(reelBacklightMat);
  disposableGeos.push(backlightGeo);
  const reelBacklight = new Mesh(backlightGeo, reelBacklightMat);
  reelBacklight.position.set(4.55, 3.15, -2.18);
  reelBacklight.rotation.y = -0.35;
  reelBacklight.renderOrder = 5;
  group.add(reelBacklight);

  // 7. Rear overhead gantry beam, slim dark flanged stanchions tucked behind machines & insulators
  const gantryRoot = kit.clone("gantry_beam");
  gantryRoot.position.set(-1.3, 5.6, REAR_GANTRY_Z);
  gantryRoot.scale.set(1.02, 0.85, 0.92);
  group.add(gantryRoot);
  buildRearFlangedStanchions([-5.1, 2.1], REAR_GANTRY_Z, 5.72, ironMat, brassMat, disposableGeos, localInstanced, group);

  const insQuat = new Quaternion();
  const insScale = new Vector3(0.86, 0.86, 0.86);
  const insPositions: readonly [number, number, number][] = [
    [-4.6, 5.9, REAR_GANTRY_Z + 0.3], [-2.9, 5.9, REAR_GANTRY_Z + 0.3], [-1.2, 5.9, REAR_GANTRY_Z + 0.3],
    [0.5, 5.9, REAR_GANTRY_Z + 0.3], [2.0, 5.9, REAR_GANTRY_Z + 0.3],
  ];
  const stampedInsulators: InstancedMesh[] = kit.stampInstanced(
    "insulator_turquoise",
    insPositions.map(([x, y, z]) => new Matrix4().compose(new Vector3(x, y, z), insQuat, insScale)),
    group,
    "w07_insulators",
  );

  const cassetteBodyGeo = new BoxGeometry(0.76, 0.42, 0.44);
  const hangerStemGeo = new CylinderGeometry(0.036, 0.036, 0.56, 8);
  const cassetteCapGeo = new BoxGeometry(0.82, 0.08, 0.5);
  disposableGeos.push(cassetteBodyGeo, hangerStemGeo, cassetteCapGeo);
  const cassetteBaseX = [-3.15, -1.35, 0.45];
  const cassettes: Group[] = cassetteBaseX.map((cx) => {
    const cassette = new Group();
    cassette.position.set(cx, 5.1, REAR_GANTRY_Z);
    const stem = new Mesh(hangerStemGeo, steelMat);
    stem.position.y = 0.34;
    const cap = new Mesh(cassetteCapGeo, bronzeMat);
    cap.position.y = 0.22;
    cassette.add(stem, new Mesh(cassetteBodyGeo, brassMat), cap);
    group.add(cassette);
    return cassette;
  });

  if (detail >= 1) {
    const pipeKit = kit.clone("steam_pipe_kit");
    pipeKit.position.set(5.9, 0.0, -3.1);
    pipeKit.rotation.y = -0.65;
    const catwalk = kit.clone("catwalk_module");
    catwalk.position.set(2.4, 0.0, -5.0);
    group.add(pipeKit, catwalk);
  }

  const outboundSled = kit.clone("rail_sled");
  outboundSled.position.set(5.7, 0.0, 2.35);
  outboundSled.rotation.y = 0.35;
  outboundSled.scale.setScalar(0.74);
  const miniReel = makeSprocketRoller(0.46, 0.42, copperMat, brassMat, steelMat, disposableGeos);
  miniReel.position.set(0, 1.56, 0);
  outboundSled.add(miniReel);
  group.add(outboundSled);

  // Backlit brass studio tally plaque (+0.025m proud of projector plinth front, toneMapped)
  const tallyCanvas = typeof document !== "undefined" ? document.createElement("canvas") : null;
  let tallyTex: CanvasTexture | null = null;
  if (tallyCanvas) {
    tallyCanvas.width = 320;
    tallyCanvas.height = 160;
    paintFilmTallyPlate(tallyCanvas, "Mechanical Bird", "4-Frame Celluloid Loop", 0);
    tallyTex = new CanvasTexture(tallyCanvas);
    tallyTex.colorSpace = SRGBColorSpace;
    disposableTextures.push(tallyTex);
  }
  const plaqueMat = new MeshBasicMaterial({ map: tallyTex ?? undefined, color: tallyTex ? "#e6d8be" : "#d8a848", toneMapped: true });
  const plaqueGeo = new PlaneGeometry(1.15, 0.56);
  disposableMats.push(plaqueMat);
  disposableGeos.push(plaqueGeo);
  const plaque = new Mesh(plaqueGeo, plaqueMat);
  plaque.position.set(GATE_POS.x, 0.56, GATE_POS.z + 1.04);
  plaque.rotation.x = -0.22;
  group.add(plaque);

  const pickables: Object3D[] = [reelRoot, gateRoot, filmstripRoot];
  for (const obj of pickables) obj.userData.workshopId = site.id;

  const lampSpots = [
    siteToWorld(site, 4.4, 4.8, -2.8),
    siteToWorld(site, -3.8, 4.4, -2.0),
  ];
  const sparkSpots = [siteToWorld(site, -3.2, 5.25, REAR_GANTRY_Z)];
  const steamSpots = [siteToWorld(site, 5.9, 2.4, -3.1)];
  let boundCount = 0;

  return {
    id: site.id, group, lampSpots, pickables, sparkSpots, steamSpots,

    bindOrders(orders: readonly FactoryOrder[], routings: readonly OrderWorkshopRouting[], say: Say): void {
      boundCount = orders.length;
      const primary = orders[0] ?? null;
      const primaryRouting = routings[0] ?? null;
      for (const obj of pickables) {
        obj.userData.workshopId = site.id;
        obj.userData.orderSessionId = primary?.session_id ?? null;
      }
      if (tallyCanvas && tallyTex) {
        const heading = primary?.title || say("factory.workshop.w07") || "Film Works";
        const detailLine = primary?.revision?.path?.split("/").pop()
          ?? (primaryRouting ? `Rev ${primary?.revisions ?? 0} · ${primaryRouting.deliverableKind}` : "Celluloid Transport Ready");
        paintFilmTallyPlate(tallyCanvas, heading, detailLine, boundCount);
        tallyTex.needsUpdate = true;
      }
    },

    update(ctx: WorkshopUpdateContext): void {
      const t = ctx.still ? 0 : ctx.time;
      const energy = Math.min(1, Math.max(0, ctx.activity));
      const drive = 0.48 + 0.72 * energy + (boundCount > 0 ? 0.18 : 0);

      filmstripShader.uniforms.uTime.value = t * drive;
      filmstripShader.uniforms.uBorderGlow.value = 0.88 + 0.1 * energy;
      reelWheelPivot.rotation.z = -t * 0.42 * drive;
      upperSprocket.rotation.z = -t * 1.45 * drive;
      lowerSprocket.rotation.z = t * 1.45 * drive;
      frontFlywheel.rotation.z = -t * 0.78 * drive;
      miniReel.rotation.z = -t * 0.65 * drive;

      const pulse = ctx.still ? 0 : Math.sin(t * 3.6) * 0.012;
      beamMatOuter.uniforms.uOpacity.value = Math.min(0.11, 0.075 + 0.025 * energy + pulse);
      beamMatCore.uniforms.uOpacity.value = Math.min(0.14, 0.105 + 0.025 * energy + pulse);
      reelBacklightMat.opacity = 0.16 + 0.05 * energy + (ctx.still ? 0 : Math.sin(t * 2.1) * 0.015);
      for (let i = 0; i < cassettes.length; i += 1) {
        cassettes[i].position.x = cassetteBaseX[i] + (ctx.still ? 0 : Math.sin(t * 0.48 + i * 2.1) * 0.34);
      }
    },

    dispose(): void {
      for (const inst of stampedInsulators) inst.removeFromParent();
      for (const inst of localInstanced) inst.dispose();
      for (const geo of disposableGeos) geo.dispose();
      for (const mat of disposableMats) mat.dispose();
      for (const tex of disposableTextures) tex.dispose();
    },
  };
}
