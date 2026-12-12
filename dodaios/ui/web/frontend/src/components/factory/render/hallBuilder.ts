import {
  AdditiveBlending,
  BoxGeometry,
  CanvasTexture,
  Color,
  CylinderGeometry,
  DoubleSide,
  Group,
  LinearFilter,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PlaneGeometry,
  SRGBColorSpace,
  type BufferGeometry,
  type Material,
  type Texture,
} from "three";

import {
  BAY_COUNT,
  BAY_ZS,
  HALL_HALF_X,
  HALL_HALF_Z,
  HALL_HEIGHT,
  LINE_X,
  SUBAGENT_BAY_COUNT,
  SUBAGENT_BAY_XS,
  SUBAGENT_BAY_Z,
  WALL_THICKNESS,
} from "../sim/hallLayout";
import type { FactoryPbrMaterials } from "./pbrMaterials";

/**
 * Precision Gigafactory Architectural Hall Builder.
 *
 * Constructs the 56 x 34 x 13 m modern robotics cleanroom hall with:
 * - Glossy epoxy micro-concrete floor & crisp stenciled lane/bay floor decals
 * - Ribbed architectural perimeter walls, titanium pilasters, overhead steel roof trusses
 * - 4 giant daylight skylight bays + soft volumetric light shafts
 * - 4 glass-fronted Sub-Agent Docking Bays along the North wall with animated doors
 * - Full-length ceiling bridge-crane gantry rails.
 */

export interface GigafactoryHall {
  readonly group: Group;
  setSubAgentDoor(slot: number, open01: number): void;
  dispose(): void;
}

function makeFloorDecalTexture(
  w: number,
  h: number,
  draw: (ctx: CanvasRenderingContext2D, w: number, h: number) => void,
): CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d");
  if (!ctx) return null;
  draw(ctx, w, h);
  const tex = new CanvasTexture(c);
  tex.colorSpace = SRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  tex.anisotropy = 8;
  tex.needsUpdate = true;
  return tex;
}

function makeSignMesh(
  text: string,
  subtitle: string,
  accentHex: string,
  widthM: number,
  heightM: number,
  ownedGeos: BufferGeometry[],
  ownedMats: Material[],
  ownedTexs: Texture[],
): Mesh {
  const tex = makeFloorDecalTexture(768, 160, (ctx, w, h) => {
    ctx.fillStyle = "#121822";
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = accentHex;
    ctx.fillRect(0, 0, 16, h);
    ctx.strokeStyle = "rgba(255,255,255,0.18)";
    ctx.lineWidth = 4;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.fillStyle = "#eef4fb";
    ctx.font = '700 44px "JetBrains Mono", ui-monospace, monospace';
    ctx.textBaseline = "middle";
    ctx.fillText(text, 38, h * 0.40, w - 64);
    ctx.fillStyle = accentHex;
    ctx.font = '600 24px "JetBrains Mono", ui-monospace, monospace';
    ctx.fillText(subtitle, 38, h * 0.76, w - 64);
  });
  if (tex) ownedTexs.push(tex);
  const geo = new PlaneGeometry(widthM, heightM);
  const mat = new MeshStandardMaterial({
    map: tex,
    color: "#ffffff",
    emissive: new Color("#ffffff"),
    emissiveMap: tex,
    emissiveIntensity: 0.42,
    roughness: 0.35,
    metalness: 0.2,
  });
  ownedGeos.push(geo);
  ownedMats.push(mat);
  return new Mesh(geo, mat);
}

export function buildGigafactoryHall(mats: FactoryPbrMaterials, detail: 0 | 1 | 2): GigafactoryHall {
  const group = new Group();
  group.name = "gigafactory-hall";
  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedTexs: Texture[] = [];
  const trackGeo = <T extends BufferGeometry>(g: T): T => { ownedGeos.push(g); return g; };
  const trackMat = <T extends Material>(m: T): T => { ownedMats.push(m); return m; };

  const hallW = HALL_HALF_X * 2;
  const hallD = HALL_HALF_Z * 2;

  // 1. Glossy Architectural Epoxy Concrete Floor (receives all real-time soft shadows)
  const floorGeo = trackGeo(new PlaneGeometry(hallW, hallD));
  floorGeo.rotateX(-Math.PI * 0.5);
  const floor = new Mesh(floorGeo, mats.floorEpoxy);
  floor.name = "hall-floor";
  floor.receiveShadow = true;
  group.add(floor);

  // 2. Crisp Floor Lane Markings, Hazard Borders & Stenciled Zone Labels (polygonOffset prevents Z-fighting)
  const floorMarkTex = makeFloorDecalTexture(2048, 1244, (ctx, w, h) => {
    ctx.clearRect(0, 0, w, h);
    const mx = (x: number) => ((x + HALL_HALF_X) / hallW) * w;
    const mz = (z: number) => ((z + HALL_HALF_Z) / hallD) * h;
    const mw = (dx: number) => (dx / hallW) * w;
    const mh = (dz: number) => (dz / hallD) * h;

    // Perimeter walkway guide line
    ctx.strokeStyle = "rgba(148, 184, 218, 0.28)";
    ctx.lineWidth = 4;
    ctx.strokeRect(mx(-22.8), mz(-14.2), mw(48.8), mh(28.8));

    // Cyan Autonomous AGV Transfer Boulevard along X = 18.6
    ctx.fillStyle = "rgba(6, 182, 212, 0.11)";
    ctx.fillRect(mx(LINE_X.agvLaneMin), mz(-14.0), mw(LINE_X.agvLaneMax - LINE_X.agvLaneMin), mh(28.0));
    ctx.strokeStyle = "rgba(34, 211, 238, 0.72)";
    ctx.lineWidth = 5;
    ctx.setLineDash([22, 16]);
    ctx.beginPath();
    ctx.moveTo(mx(LINE_X.agvLaneCenter), mz(-13.6));
    ctx.lineTo(mx(LINE_X.agvLaneCenter), mz(13.6));
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.strokeRect(mx(LINE_X.agvLaneMin), mz(-14.0), mw(LINE_X.agvLaneMax - LINE_X.agvLaneMin), mh(28.0));

    // AGV directional chevrons
    ctx.strokeStyle = "rgba(34, 211, 238, 0.55)";
    ctx.lineWidth = 4;
    for (let z = -11; z <= 11; z += 4.4) {
      const cx = mx(LINE_X.agvLaneCenter);
      const cy = mz(z);
      ctx.beginPath();
      ctx.moveTo(cx - 16, cy + 12);
      ctx.lineTo(cx, cy - 8);
      ctx.lineTo(cx + 16, cy + 12);
      ctx.stroke();
    }

    // East Showcase Atrium circular floor rings & radial inlay
    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const sx = mx(LINE_X.showcaseCenter);
      const sz = mz(BAY_ZS[bay]);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.55)";
      ctx.lineWidth = 5;
      ctx.beginPath();
      ctx.arc(sx, sz, mw(2.1), 0, Math.PI * 2);
      ctx.stroke();
    }

    // Safety borders around each of the 3 Production Bays + floor stenciling
    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const z0 = BAY_ZS[bay];
      const bx0 = mx(-19.9);
      const bx1 = mx(16.7);
      const bz0 = mz(z0 - 2.45);
      const bz1 = mz(z0 + 1.55);

      ctx.fillStyle = "rgba(15, 23, 36, 0.24)";
      ctx.fillRect(bx0, bz0, bx1 - bx0, bz1 - bz0);
      ctx.strokeStyle = "rgba(245, 158, 11, 0.62)";
      ctx.lineWidth = 4;
      ctx.strokeRect(bx0, bz0, bx1 - bx0, bz1 - bz0);

      // Subtle stencil labels on walkable South edge of each bay
      ctx.fillStyle = "rgba(226, 238, 250, 0.62)";
      ctx.font = '700 24px "JetBrains Mono", ui-monospace, monospace';
      ctx.fillText(`BAY 0${bay + 1}`, mx(-19.5), mz(z0 + 2.25));
      ctx.fillStyle = "rgba(148, 184, 218, 0.48)";
      ctx.font = '600 17px "JetBrains Mono", ui-monospace, monospace';
      ctx.fillText("TOKEN PRINTER", mx(-15.5), mz(z0 + 2.22));
      ctx.fillText("ROBOT ASSEMBLY", mx(-1.6), mz(z0 + 2.22));
      ctx.fillText("COMPILER", mx(6.8), mz(z0 + 2.22));
      ctx.fillText("QA LAB", mx(12.2), mz(z0 + 2.22));
    }

    // Major hall zone stencil headers
    ctx.fillStyle = "rgba(56, 189, 248, 0.65)";
    ctx.font = '700 22px "JetBrains Mono", ui-monospace, monospace';
    ctx.fillText("AGV LANE", mx(17.1), mz(14.8));
    ctx.fillText("SHOWCASE ATRIUM", mx(21.1), mz(14.8));
    ctx.fillStyle = "rgba(245, 158, 11, 0.62)";
    ctx.fillText("REPO ARCHIVE", mx(-26.2), mz(14.8));
    ctx.fillStyle = "rgba(56, 189, 248, 0.60)";
    ctx.fillText("SUB-AGENT DOCKING CORRIDOR", mx(-12.5), mz(-13.1));
  });
  if (floorMarkTex) {
    ownedTexs.push(floorMarkTex);
    const decalGeo = trackGeo(new PlaneGeometry(hallW, hallD));
    decalGeo.rotateX(-Math.PI * 0.5);
    const decalMat = trackMat(
      new MeshBasicMaterial({
        map: floorMarkTex,
        transparent: true,
        depthWrite: false,
        polygonOffset: true,
        polygonOffsetFactor: -1,
        polygonOffsetUnits: -1,
      }),
    );
    const decal = new Mesh(decalGeo, decalMat);
    decal.position.y = 0.005;
    decal.renderOrder = 1;
    group.add(decal);
  }

  // 3. Perimeter Architectural Walls & Structural Pilasters
  const t = WALL_THICKNESS;
  const addWall = (w: number, h: number, d: number, x: number, y: number, z: number) => {
    const m = new Mesh(trackGeo(new BoxGeometry(w, h, d)), mats.wallPanel);
    m.position.set(x, y, z);
    m.receiveShadow = true;
    group.add(m);
  };
  addWall(t, HALL_HEIGHT, hallD, -HALL_HALF_X - t * 0.5, HALL_HEIGHT * 0.5, 0);
  addWall(t, HALL_HEIGHT, hallD, HALL_HALF_X + t * 0.5, HALL_HEIGHT * 0.5, 0);
  addWall(hallW + t * 2, HALL_HEIGHT, t, 0, HALL_HEIGHT * 0.5, -HALL_HALF_Z - t * 0.5);
  addWall(hallW + t * 2, HALL_HEIGHT, t, 0, HALL_HEIGHT * 0.5, HALL_HALF_Z + t * 0.5);

  // Horizontal titanium dado trim & illuminated cyan architectural accent bands along walls
  const bandGeo = trackGeo(new BoxGeometry(hallW - 1, 0.14, 0.08));
  for (const sz of [-HALL_HALF_Z + 0.06, HALL_HALF_Z - 0.06]) {
    const band = new Mesh(bandGeo, mats.subagentBlue);
    band.position.set(0, 4.4, sz);
    group.add(band);
  }

  // South structural pilasters (matching static colliders)
  const pilasterGeo = trackGeo(new BoxGeometry(0.68, HALL_HEIGHT, 0.52));
  for (const px of [-20, -10, 0, 10, 20]) {
    const p = new Mesh(pilasterGeo, mats.titaniumDark);
    p.position.set(px, HALL_HEIGHT * 0.5, HALL_HALF_Z - 0.28);
    p.castShadow = true;
    p.receiveShadow = true;
    group.add(p);
  }

  // 4. Vaulted Steel Roof Deck, Trusses, 4 Daylight Skylights & Volumetric Light Shafts
  const roof = new Mesh(trackGeo(new BoxGeometry(hallW + 1, 0.5, hallD + 1)), mats.ceilingDeck);
  roof.position.set(0, HALL_HEIGHT + 0.25, 0);
  group.add(roof);

  const trussGeo = trackGeo(new BoxGeometry(0.42, 0.85, hallD));
  const craneRailGeo = trackGeo(new BoxGeometry(hallW - 2, 0.42, 0.36));
  for (const tx of [-24, -12, 0, 12, 24]) {
    const truss = new Mesh(trussGeo, mats.titaniumDark);
    truss.position.set(tx, HALL_HEIGHT - 0.55, 0);
    group.add(truss);
  }
  for (const rz of [-13.6, 13.6]) {
    const rail = new Mesh(craneRailGeo, mats.aluminumBrushed);
    rail.position.set(0, 10.75, rz);
    group.add(rail);
  }

  // 4 Architectural Daylight Skylights + Volumetric Beams
  const skyPanelGeo = trackGeo(new PlaneGeometry(7.2, 25.0));
  skyPanelGeo.rotateX(Math.PI * 0.5);
  const skyFrameGeo = trackGeo(new BoxGeometry(7.6, 0.28, 25.4));
  const shaftGeo = trackGeo(new CylinderGeometry(3.2, 5.4, 11.8, 12, 1, true));
  const shaftMat = trackMat(
    new MeshBasicMaterial({
      color: new Color("#9ad5ff"),
      transparent: true,
      opacity: detail === 0 ? 0.0 : 0.038,
      blending: AdditiveBlending,
      side: DoubleSide,
      depthWrite: false,
    }),
  );

  for (const sx of [-18, -6, 6, 18]) {
    const frame = new Mesh(skyFrameGeo, mats.titaniumDark);
    frame.position.set(sx, HALL_HEIGHT - 0.14, 0);
    const panel = new Mesh(skyPanelGeo, mats.skylightGlow);
    panel.position.set(sx, HALL_HEIGHT - 0.29, 0);
    group.add(frame, panel);

    if (detail > 0) {
      const shaft = new Mesh(shaftGeo, shaftMat);
      shaft.position.set(sx, 6.6, 0);
      group.add(shaft);
    }
  }

  // 5. East Showcase Atrium Wall Header & West Archive Wall Header
  const showcaseBanner = makeSignMesh(
    "FINAL PRODUCT SHOWCASE",
    "VERIFIED DELIVERABLES · LIVE INSPECTION",
    "#38bdf8",
    7.2,
    1.5,
    ownedGeos,
    ownedMats,
    ownedTexs,
  );
  showcaseBanner.position.set(HALL_HALF_X - 0.08, 6.4, 0);
  showcaseBanner.rotation.y = -Math.PI * 0.5;
  group.add(showcaseBanner);

  const archiveBanner = makeSignMesh(
    "REPOSITORY ARCHIVE",
    "SCOUT DRONE CONTEXT INTAKE",
    "#f59e0b",
    6.4,
    1.4,
    ownedGeos,
    ownedMats,
    ownedTexs,
  );
  archiveBanner.position.set(-HALL_HALF_X + 0.08, 6.4, 0);
  archiveBanner.rotation.y = Math.PI * 0.5;
  group.add(archiveBanner);

  // 6. Four North-Wall Glass Sub-Agent Docking Bays with Animated Sliding Doors
  const doorMeshes: { left: Mesh; right: Mesh; baseX: number }[] = [];
  const baySideGeo = trackGeo(new BoxGeometry(0.18, 3.15, 2.3));
  const bayTopGeo = trackGeo(new BoxGeometry(2.7, 0.24, 2.4));
  const bayPadGeo = trackGeo(new CylinderGeometry(0.72, 0.78, 0.06, 20));
  const doorGeo = trackGeo(new BoxGeometry(1.16, 2.78, 0.06));

  for (let i = 0; i < SUBAGENT_BAY_COUNT; i += 1) {
    const bx = SUBAGENT_BAY_XS[i];
    const bz = SUBAGENT_BAY_Z;

    const leftWall = new Mesh(baySideGeo, mats.titaniumDark);
    leftWall.position.set(bx - 1.25, 1.58, bz - 0.3);
    const rightWall = new Mesh(baySideGeo, mats.titaniumDark);
    rightWall.position.set(bx + 1.25, 1.58, bz - 0.3);
    const roofCap = new Mesh(bayTopGeo, mats.chassisWhite);
    roofCap.position.set(bx, 3.08, bz - 0.3);
    roofCap.castShadow = true;

    const dockPad = new Mesh(bayPadGeo, mats.subagentBlue);
    dockPad.position.set(bx, 0.03, bz);

    const doorL = new Mesh(doorGeo, mats.cleanGlass);
    doorL.position.set(bx - 0.58, 1.42, bz + 0.8);
    const doorR = new Mesh(doorGeo, mats.cleanGlass);
    doorR.position.set(bx + 0.58, 1.42, bz + 0.8);
    doorMeshes.push({ left: doorL, right: doorR, baseX: bx });

    const sign = makeSignMesh(
      `SUB-0${i + 1}`,
      "SPECIALIST BAY",
      "#38bdf8",
      2.3,
      0.52,
      ownedGeos,
      ownedMats,
      ownedTexs,
    );
    sign.position.set(bx, 3.55, bz + 0.84);

    group.add(leftWall, rightWall, roofCap, dockPad, doorL, doorR, sign);
  }

  return {
    group,
    setSubAgentDoor(slot: number, open01: number): void {
      const entry = doorMeshes[slot];
      if (!entry) return;
      const slide = Math.max(0, Math.min(1, open01)) * 0.92;
      entry.left.position.x = entry.baseX - 0.58 - slide;
      entry.right.position.x = entry.baseX + 0.58 + slide;
    },
    dispose(): void {
      for (const g of ownedGeos) g.dispose();
      for (const m of ownedMats) m.dispose();
      for (const t of ownedTexs) t.dispose();
      group.clear();
    },
  };
}
