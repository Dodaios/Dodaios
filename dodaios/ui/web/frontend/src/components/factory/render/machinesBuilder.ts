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
  Object3D,
  PlaneGeometry,
  SRGBColorSpace,
  TorusGeometry,
  type BufferGeometry,
  type Material,
  type Texture,
} from "three";

import {
  BAY_ZS,
  BELT1_LENGTH,
  BELT2_LENGTH,
  BELT3_LENGTH,
  BELT_DECK_Y,
  BELT_WIDTH,
  LINE_X,
} from "../sim/hallLayout";
import type { CheckKind, CraneState, ProductionLineState } from "../sim/types";
import type { FactoryPbrMaterials } from "./pbrMaterials";

/**
 * Modular CAD-Aligned Machinery Builder for all 3 Production Bays + Shared Overhead Crane.
 *
 * Every machine foot rests flush on Y = 0.00 with a grounded soft contact shadow,
 * every conveyor belt connects cleanly to adjacent machine beds at Y = 0.96 m,
 * and every console display & QA LED channel reflects live simulation truth.
 */

const QA_ORDER: readonly CheckKind[] = ["test", "types", "lint", "build", "gate"];

export interface BayMachineHandles {
  readonly bayIndex: number;
  readonly group: Group;
  readonly pickables: Object3D[];
  update(line: ProductionLineState, time: number): void;
  dispose(): void;
}

export interface HallCraneHandle {
  readonly group: Group;
  update(state: CraneState): void;
  dispose(): void;
}

function addContactShadow(
  parent: Group,
  mats: FactoryPbrMaterials,
  w: number,
  d: number,
  x: number,
  z: number,
  trackGeo: <T extends BufferGeometry>(g: T) => T,
): void {
  const geo = trackGeo(new PlaneGeometry(w, d));
  geo.rotateX(-Math.PI * 0.5);
  const mesh = new Mesh(geo, mats.contactShadow);
  mesh.position.set(x, 0.008, z);
  mesh.renderOrder = 2;
  parent.add(mesh);
}

function paintConsoleScreen(canvas: HTMLCanvasElement, line: ProductionLineState): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#0a111a";
  ctx.fillRect(0, 0, w, h);

  const accent = line.order
    ? `hsl(${line.hue}, 82%, 58%)`
    : "#475569";

  // Top telemetry header strip
  ctx.fillStyle = "#131d2b";
  ctx.fillRect(0, 0, w, 56);
  ctx.fillStyle = accent;
  ctx.fillRect(0, 0, 10, h);
  ctx.fillRect(0, 54, w, 3);

  ctx.textBaseline = "middle";
  ctx.fillStyle = "#e2edf8";
  ctx.font = '700 24px "JetBrains Mono", ui-monospace, monospace';
  const order = line.order;
  ctx.fillText(
    order ? `BAY 0${line.bayIndex + 1} · #${order.code} · ${order.agent_label.slice(0, 14)}` : `BAY 0${line.bayIndex + 1} · STANDBY`,
    24,
    28,
  );

  if (!order) {
    ctx.fillStyle = "#64748b";
    ctx.font = '600 22px "Inter", system-ui, sans-serif';
    ctx.fillText("Awaiting coding-agent order…", 24, 118);
    ctx.font = '500 17px "JetBrains Mono", ui-monospace, monospace';
    ctx.fillText("Start a thread or press Tab for Handheld", 24, 162);
    return;
  }

  ctx.fillStyle = "#f8fafc";
  ctx.font = '700 25px "Inter", system-ui, sans-serif';
  ctx.fillText((order.title || order.order?.text || "Active order").slice(0, 34), 24, 96);

  ctx.fillStyle = "#38bdf8";
  ctx.font = '600 18px "JetBrains Mono", ui-monospace, monospace';
  ctx.fillText(`STAGE: ${line.activeStage.toUpperCase()} · TOKENS: ${line.printer.tokensPrinted} (${line.printer.tokensPerSec.toFixed(1)}/s)`, 24, 138);

  ctx.fillStyle = "#a7f3d0";
  ctx.font = '600 17px "JetBrains Mono", ui-monospace, monospace';
  const fileLabel = (line.currentFile || "working").slice(-38);
  ctx.fillText(`FILE: ${fileLabel}`, 24, 174);

  ctx.fillStyle = "#cbd5e1";
  ctx.font = '500 16px "JetBrains Mono", ui-monospace, monospace';
  const liveTxt = line.printer.activeTokenText || line.thoughtPreview || `${order.revisions} rev · ${order.files} files`;
  ctx.fillText(`> ${liveTxt.slice(0, 42)}`, 24, 214);
}

function buildConveyorSegment(
  parent: Group,
  mats: FactoryPbrMaterials,
  startX: number,
  length: number,
  z0: number,
  trackGeo: <T extends BufferGeometry>(g: T) => T,
): MeshStandardMaterial {
  const cx = startX + length * 0.5;
  const beltMat = mats.createBeltMaterial();
  if (beltMat.map) beltMat.map.repeat.set(Math.max(2, Math.round(length * 0.9)), 1);
  if (beltMat.normalMap) beltMat.normalMap.repeat.set(Math.max(2, Math.round(length * 0.9)), 1);
  if (beltMat.roughnessMap) beltMat.roughnessMap.repeat.set(Math.max(2, Math.round(length * 0.9)), 1);

  // Moving ribbed rubber belt surface at exact Y = BELT_DECK_Y
  const beltGeo = trackGeo(new BoxGeometry(length, 0.08, BELT_WIDTH - 0.14));
  const beltMesh = new Mesh(beltGeo, beltMat);
  beltMesh.position.set(cx, BELT_DECK_Y - 0.04, z0);
  beltMesh.castShadow = true;
  beltMesh.receiveShadow = true;
  parent.add(beltMesh);

  // Brushed anodized aluminum side rails
  const railGeo = trackGeo(new BoxGeometry(length, 0.16, 0.09));
  for (const side of [-1, 1]) {
    const rail = new Mesh(railGeo, mats.aluminumBrushed);
    rail.position.set(cx, BELT_DECK_Y - 0.03, z0 + side * (BELT_WIDTH * 0.5));
    rail.castShadow = true;
    rail.receiveShadow = true;
    parent.add(rail);
  }

  // Structural floor stanchion legs + horizontal tie-bars + contact shadows
  const legCount = Math.max(2, Math.round(length / 3.2) + 1);
  const legGeo = trackGeo(new BoxGeometry(0.11, BELT_DECK_Y - 0.08, 0.11));
  const footGeo = trackGeo(new BoxGeometry(0.24, 0.05, 0.24));
  const tieGeo = trackGeo(new BoxGeometry(0.08, 0.08, BELT_WIDTH));

  for (let i = 0; i < legCount; i += 1) {
    const lx = startX + 0.35 + (i / (legCount - 1)) * (length - 0.7);
    for (const side of [-1, 1]) {
      const lz = z0 + side * (BELT_WIDTH * 0.48);
      const leg = new Mesh(legGeo, mats.titaniumDark);
      leg.position.set(lx, (BELT_DECK_Y - 0.08) * 0.5, lz);
      leg.castShadow = true;
      const foot = new Mesh(footGeo, mats.safetyAmber);
      foot.position.set(lx, 0.025, lz);
      parent.add(leg, foot);
    }
    const tie = new Mesh(tieGeo, mats.titaniumDark);
    tie.position.set(lx, 0.34, z0);
    parent.add(tie);
  }
  addContactShadow(parent, mats, length + 0.3, BELT_WIDTH + 0.5, cx, z0, trackGeo);

  return beltMat;
}

export function buildBayMachines(bayIndex: number, mats: FactoryPbrMaterials): BayMachineHandles {
  const group = new Group();
  group.name = `bay-${bayIndex}-machines`;
  const z0 = BAY_ZS[bayIndex];
  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const ownedTexs: Texture[] = [];
  const pickables: Object3D[] = [];
  const trackGeo = <T extends BufferGeometry>(g: T): T => { ownedGeos.push(g); return g; };
  const trackMat = <T extends Material>(m: T): T => { ownedMats.push(m); return m; };

  const tagPick = (obj: Object3D, station: string) => {
    obj.userData.bayIndex = bayIndex;
    obj.userData.station = station;
    obj.traverse((n) => {
      n.userData.bayIndex = bayIndex;
      n.userData.station = station;
    });
    pickables.push(obj);
  };

  // --- 1. Illuminated Repository Archive Rack (West Wall) ---
  const archiveGroup = new Group();
  archiveGroup.position.set(LINE_X.archiveRackCenter, 0, z0);
  const rackFrame = new Mesh(trackGeo(new BoxGeometry(1.15, 4.7, 4.6)), mats.titaniumDark);
  rackFrame.position.y = 2.35;
  rackFrame.castShadow = true;
  rackFrame.receiveShadow = true;
  archiveGroup.add(rackFrame);

  const cassetteLeds: MeshStandardMaterial[] = [];
  const shelfGeo = trackGeo(new BoxGeometry(1.22, 0.06, 4.4));
  const ledGeo = trackGeo(new BoxGeometry(0.06, 0.14, 0.52));
  for (let row = 0; row < 5; row += 1) {
    const sy = 0.75 + row * 0.82;
    const shelf = new Mesh(shelfGeo, mats.aluminumBrushed);
    shelf.position.y = sy;
    archiveGroup.add(shelf);
    for (let col = 0; col < 5; col += 1) {
      const mat = trackMat(
        new MeshStandardMaterial({
          color: "#1e293b",
          emissive: new Color("#38bdf8"),
          emissiveIntensity: 0.35,
          roughness: 0.3,
        }),
      );
      cassetteLeds.push(mat);
      const led = new Mesh(ledGeo, mat);
      led.position.set(0.59, sy + 0.28, -1.6 + col * 0.8);
      archiveGroup.add(led);
    }
  }
  addContactShadow(group, mats, 1.8, 5.1, LINE_X.archiveRackCenter, z0, trackGeo);
  tagPick(archiveGroup, "archive");
  group.add(archiveGroup);

  // --- 2. Order Intake & Blueprint Console ---
  const intakeGroup = new Group();
  intakeGroup.position.set(LINE_X.intakeCenter, 0, z0);
  const intakeBase = new Mesh(trackGeo(new BoxGeometry(1.9, 1.02, 2.0)), mats.chassisWhite);
  intakeBase.position.y = 0.51;
  intakeBase.castShadow = true;
  intakeBase.receiveShadow = true;
  const intakeTrim = new Mesh(trackGeo(new BoxGeometry(2.05, 0.12, 2.12)), mats.titaniumDark);
  intakeTrim.position.y = 0.06;
  intakeGroup.add(intakeBase, intakeTrim);

  let screenCanvas: HTMLCanvasElement | null = null;
  let screenTex: CanvasTexture | null = null;
  if (typeof document !== "undefined") {
    screenCanvas = document.createElement("canvas");
    screenCanvas.width = 512;
    screenCanvas.height = 256;
    screenTex = new CanvasTexture(screenCanvas);
    screenTex.colorSpace = SRGBColorSpace;
    screenTex.minFilter = LinearFilter;
    screenTex.magFilter = LinearFilter;
    ownedTexs.push(screenTex);
  }
  const screenMat = trackMat(
    new MeshStandardMaterial({
      map: screenTex,
      emissive: new Color("#ffffff"),
      emissiveMap: screenTex,
      emissiveIntensity: 0.72,
      roughness: 0.22,
      metalness: 0.1,
    }),
  );
  const screenPivot = new Group();
  screenPivot.position.set(0.08, 1.56, -0.35);
  screenPivot.rotation.set(-0.22, 0.34, 0);
  const screenFrame = new Mesh(trackGeo(new BoxGeometry(1.76, 0.94, 0.1)), mats.titaniumDark);
  const screenFace = new Mesh(trackGeo(new PlaneGeometry(1.66, 0.84)), screenMat);
  screenFace.position.z = 0.056;
  screenPivot.add(screenFrame, screenFace);
  intakeGroup.add(screenPivot);
  addContactShadow(group, mats, 2.5, 2.6, LINE_X.intakeCenter, z0, trackGeo);
  tagPick(intakeGroup, "intake");
  group.add(intakeGroup);

  // --- 3. 3-Axis CNC Laser Token Printer ---
  const printerGroup = new Group();
  printerGroup.position.set(LINE_X.printerCenter, 0, z0);

  // Heavy precision base plinth & workbed
  const pBase = new Mesh(trackGeo(new BoxGeometry(3.45, 0.94, 2.55)), mats.titaniumDark);
  pBase.position.y = 0.47;
  pBase.castShadow = true;
  pBase.receiveShadow = true;
  const pSkirt = new Mesh(trackGeo(new BoxGeometry(3.55, 0.14, 2.65)), mats.chassisWhite);
  pSkirt.position.y = 0.95;
  pSkirt.castShadow = true;
  const pBed = new Mesh(trackGeo(new BoxGeometry(3.1, 0.04, 1.45)), mats.aluminumBrushed);
  pBed.position.y = 1.03;
  pBed.receiveShadow = true;
  printerGroup.add(pBase, pSkirt, pBed);

  // 4 Corner structural titanium columns + precision white roof canopy
  const colGeo = trackGeo(new BoxGeometry(0.18, 1.65, 0.18));
  for (const sx of [-1.58, 1.58]) {
    for (const sz of [-1.14, 1.14]) {
      const col = new Mesh(colGeo, mats.titaniumDark);
      col.position.set(sx, 1.82, sz);
      col.castShadow = true;
      printerGroup.add(col);
    }
  }
  const pRoof = new Mesh(trackGeo(new BoxGeometry(3.56, 0.24, 2.66)), mats.chassisWhite);
  pRoof.position.y = 2.66;
  pRoof.castShadow = true;
  const pStatusStripMat = trackMat(
    new MeshStandardMaterial({
      color: "#06b6d4",
      emissive: new Color("#06b6d4"),
      emissiveIntensity: 1.5,
      toneMapped: false,
    }),
  );
  const pStatusStrip = new Mesh(trackGeo(new BoxGeometry(3.2, 0.08, 2.7)), pStatusStripMat);
  pStatusStrip.position.y = 2.52;
  printerGroup.add(pRoof, pStatusStrip);

  // Enclosed cleanroom glass side panels (front & back open on X for belt outfeed)
  const pGlassGeo = trackGeo(new PlaneGeometry(3.0, 1.48));
  for (const sz of [-1.16, 1.16]) {
    const pane = new Mesh(pGlassGeo, mats.cleanGlass);
    pane.position.set(0, 1.78, sz);
    if (sz < 0) pane.rotation.y = Math.PI;
    printerGroup.add(pane);
  }

  // Chrome X-rails + animated CNC Laser Carriage & vertical laser beam cone
  const xRailGeo = trackGeo(new CylinderGeometry(0.032, 0.032, 3.05, 10));
  xRailGeo.rotateZ(Math.PI * 0.5);
  for (const rz of [-0.72, 0.72]) {
    const rod = new Mesh(xRailGeo, mats.chromeRod);
    rod.position.set(0, 2.26, rz);
    printerGroup.add(rod);
  }

  const cncBridge = new Group();
  cncBridge.position.set(0, 2.24, 0);
  const bridgeBar = new Mesh(trackGeo(new BoxGeometry(0.16, 0.12, 1.55)), mats.aluminumBrushed);
  const laserHead = new Group();
  const headHousing = new Mesh(trackGeo(new BoxGeometry(0.28, 0.34, 0.28)), mats.safetyAmber);
  headHousing.position.y = -0.18;
  const nozzle = new Mesh(trackGeo(new CylinderGeometry(0.03, 0.06, 0.14, 10)), mats.titaniumDark);
  nozzle.position.y = -0.4;
  const laserBeamMat = trackMat(
    new MeshBasicMaterial({
      color: new Color(0.2, 2.4, 2.8),
      transparent: true,
      opacity: 0.85,
      blending: AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    }),
  );
  const laserBeam = new Mesh(trackGeo(new CylinderGeometry(0.012, 0.045, 0.78, 8)), laserBeamMat);
  laserBeam.position.y = -0.84;
  const bedSpot = new Mesh(trackGeo(new CylinderGeometry(0.12, 0.12, 0.02, 14)), laserBeamMat);
  bedSpot.position.y = -1.21;
  laserHead.add(headHousing, nozzle, laserBeam, bedSpot);
  cncBridge.add(bridgeBar, laserHead);
  printerGroup.add(cncBridge);

  addContactShadow(group, mats, 4.1, 3.1, LINE_X.printerCenter, z0, trackGeo);
  tagPick(printerGroup, "printer");
  group.add(printerGroup);

  // --- 4. Belt 1 (Printer -> Assembly) + Optical Pick Sensor Arch ---
  const belt1Mat = buildConveyorSegment(group, mats, LINE_X.belt1Start, BELT1_LENGTH, z0, trackGeo);
  const sensorArch = new Group();
  sensorArch.position.set(LINE_X.belt1PickX, 0, z0);
  for (const sz of [-0.62, 0.62]) {
    const post = new Mesh(trackGeo(new BoxGeometry(0.1, 0.72, 0.1)), mats.titaniumDark);
    post.position.set(0, BELT_DECK_Y + 0.34, sz);
    sensorArch.add(post);
  }
  const archTop = new Mesh(trackGeo(new BoxGeometry(0.14, 0.1, 1.38)), mats.safetyAmber);
  archTop.position.set(0, BELT_DECK_Y + 0.72, 0);
  const sensorBeam = new Mesh(trackGeo(new CylinderGeometry(0.01, 0.01, 1.15, 6)), mats.laserCyan);
  sensorBeam.rotation.x = Math.PI * 0.5;
  sensorBeam.position.set(0, BELT_DECK_Y + 0.22, 0);
  sensorArch.add(archTop, sensorBeam);
  group.add(sensorArch);

  // --- 5. Assembly Cell PCB Fixture Worktable ---
  const asmGroup = new Group();
  asmGroup.position.set(LINE_X.assemblyCenter, 0, z0);
  const asmTable = new Mesh(trackGeo(new BoxGeometry(2.96, BELT_DECK_Y, 1.72)), mats.titaniumDark);
  asmTable.position.y = BELT_DECK_Y * 0.5;
  asmTable.castShadow = true;
  asmTable.receiveShadow = true;
  const asmTop = new Mesh(trackGeo(new BoxGeometry(2.98, 0.06, 1.74)), mats.aluminumBrushed);
  asmTop.position.y = BELT_DECK_Y + 0.03;
  asmTop.receiveShadow = true;
  const pcbBed = new Mesh(trackGeo(new BoxGeometry(2.42, 0.04, 1.18)), mats.pcbSubstrate);
  pcbBed.position.y = BELT_DECK_Y + 0.07;
  pcbBed.receiveShadow = true;
  asmGroup.add(asmTable, asmTop, pcbBed);
  // 4 amber precision PCB corner clamps
  const clampGeo = trackGeo(new BoxGeometry(0.16, 0.1, 0.16));
  for (const cx of [-1.22, 1.22]) {
    for (const cz of [-0.6, 0.6]) {
      const cl = new Mesh(clampGeo, mats.safetyAmber);
      cl.position.set(cx, BELT_DECK_Y + 0.09, cz);
      asmGroup.add(cl);
    }
  }
  addContactShadow(group, mats, 3.4, 2.2, LINE_X.assemblyCenter, z0, trackGeo);
  tagPick(asmGroup, "assembly");
  group.add(asmGroup);

  // --- 6. Belt 2 (Assembly -> Compiler) ---
  const belt2Mat = buildConveyorSegment(group, mats, LINE_X.belt2Start, BELT2_LENGTH, z0, trackGeo);

  // --- 7. Compiler / Build Fusion Reactor ---
  const compGroup = new Group();
  compGroup.position.set(LINE_X.compilerCenter, 0, z0);
  const compBase = new Mesh(trackGeo(new BoxGeometry(3.15, 0.96, 2.55)), mats.titaniumDark);
  compBase.position.y = 0.48;
  compBase.castShadow = true;
  compBase.receiveShadow = true;
  const compCanopy = new Mesh(trackGeo(new CylinderGeometry(1.18, 1.26, 0.34, 24)), mats.chassisWhite);
  compCanopy.position.y = 2.92;
  compCanopy.castShadow = true;
  const compGlass = new Mesh(trackGeo(new CylinderGeometry(1.06, 1.06, 1.82, 24, 1, true)), mats.cleanGlass);
  compGlass.position.y = 1.88;
  const compRing1 = new Mesh(trackGeo(new TorusGeometry(0.84, 0.045, 10, 28)), mats.subagentBlue);
  compRing1.position.y = 1.65;
  compRing1.rotation.x = Math.PI * 0.5;
  const compRing2 = new Mesh(trackGeo(new TorusGeometry(0.72, 0.038, 10, 28)), mats.statusAmber);
  compRing2.position.y = 2.15;
  compRing2.rotation.x = Math.PI * 0.5;
  // 4 outer structural ribs
  for (let i = 0; i < 4; i += 1) {
    const a = (i / 4) * Math.PI * 2 + Math.PI * 0.25;
    const rib = new Mesh(trackGeo(new BoxGeometry(0.16, 2.0, 0.16)), mats.aluminumBrushed);
    rib.position.set(Math.cos(a) * 1.18, 1.94, Math.sin(a) * 1.18);
    rib.castShadow = true;
    compGroup.add(rib);
  }
  compGroup.add(compBase, compCanopy, compGlass, compRing1, compRing2);
  addContactShadow(group, mats, 3.6, 3.0, LINE_X.compilerCenter, z0, trackGeo);
  tagPick(compGroup, "compiler");
  group.add(compGroup);

  // --- 8. Belt 3 (Compiler -> QA) ---
  const belt3Mat = buildConveyorSegment(group, mats, LINE_X.belt3Start, BELT3_LENGTH, z0, trackGeo);

  // --- 9. QA Laser Inspection Tunnel + 5-Channel Check LED Board ---
  const qaGroup = new Group();
  qaGroup.position.set(LINE_X.qaCenter, 0, z0);
  const qaBase = new Mesh(trackGeo(new BoxGeometry(3.15, 0.96, 2.45)), mats.titaniumDark);
  qaBase.position.y = 0.48;
  qaBase.castShadow = true;
  qaBase.receiveShadow = true;
  const qaRoof = new Mesh(trackGeo(new BoxGeometry(3.18, 0.28, 2.5)), mats.chassisWhite);
  qaRoof.position.y = 2.54;
  qaRoof.castShadow = true;
  const qaGlassGeo = trackGeo(new PlaneGeometry(2.85, 1.44));
  for (const sz of [-1.08, 1.08]) {
    const pane = new Mesh(qaGlassGeo, mats.cleanGlass);
    pane.position.set(0, 1.68, sz);
    if (sz < 0) pane.rotation.y = Math.PI;
    qaGroup.add(pane);
  }
  const qaLaserMat = trackMat(
    new MeshBasicMaterial({
      color: new Color(0.15, 2.3, 1.4),
      transparent: true,
      opacity: 0.48,
      blending: AdditiveBlending,
      side: DoubleSide,
      depthWrite: false,
      toneMapped: false,
    }),
  );
  const qaLaserBar = new Mesh(trackGeo(new PlaneGeometry(0.06, 1.42)), qaLaserMat);
  qaLaserBar.rotation.y = Math.PI * 0.5;
  qaLaserBar.position.set(0, 1.68, 0);

  // 5-Channel physical QA LED pods (TEST | TYPES | LINT | BUILD | GATE)
  const qaLedMats: MeshStandardMaterial[] = [];
  const qaLedGeo = trackGeo(new CylinderGeometry(0.12, 0.12, 0.18, 12));
  for (let i = 0; i < QA_ORDER.length; i += 1) {
    const m = trackMat(
      new MeshStandardMaterial({
        color: "#334155",
        emissive: new Color("#0f172a"),
        emissiveIntensity: 0.2,
        roughness: 0.2,
        toneMapped: false,
      }),
    );
    qaLedMats.push(m);
    const bulb = new Mesh(qaLedGeo, m);
    bulb.position.set(-1.0 + i * 0.5, 2.78, 0.86);
    qaGroup.add(bulb);
  }
  qaGroup.add(qaBase, qaRoof, qaLaserBar);
  addContactShadow(group, mats, 3.6, 2.9, LINE_X.qaCenter, z0, trackGeo);
  tagPick(qaGroup, "qa");
  group.add(qaGroup);

  // --- 10. Human-in-the-Loop Approval Gate ---
  const gateGroup = new Group();
  gateGroup.position.set(LINE_X.gateCenter, 0, z0);
  const gateBed = new Mesh(trackGeo(new BoxGeometry(1.52, BELT_DECK_Y, 1.48)), mats.titaniumDark);
  gateBed.position.y = BELT_DECK_Y * 0.5;
  gateBed.castShadow = true;
  gateBed.receiveShadow = true;
  const gatePost = new Mesh(trackGeo(new BoxGeometry(0.24, 1.68, 0.24)), mats.safetyAmber);
  gatePost.position.set(0, 0.84, 0.82);
  gatePost.castShadow = true;

  const gateArmPivot = new Group();
  gateArmPivot.position.set(0, 1.54, 0.78);
  const gateArmBar = new Mesh(trackGeo(new BoxGeometry(0.08, 0.11, 1.62)), mats.safetyAmber);
  gateArmBar.position.set(0, 0, -0.81);
  gateArmBar.castShadow = true;
  gateArmPivot.add(gateArmBar);

  const gateBeaconMat = trackMat(
    new MeshStandardMaterial({
      color: "#334155",
      emissive: new Color("#f59e0b"),
      emissiveIntensity: 0.1,
      roughness: 0.2,
      toneMapped: false,
    }),
  );
  const gateBeacon = new Mesh(trackGeo(new CylinderGeometry(0.11, 0.13, 0.22, 12)), gateBeaconMat);
  gateBeacon.position.set(0, 1.82, 0.82);

  gateGroup.add(gateBed, gatePost, gateArmPivot, gateBeacon);
  tagPick(gateGroup, "approval");
  group.add(gateGroup);

  // --- 11. East Glass Showcase Pedestal ---
  const showcaseGroup = new Group();
  showcaseGroup.position.set(LINE_X.showcaseCenter, 0, z0);
  const pedBase = new Mesh(trackGeo(new CylinderGeometry(1.38, 1.46, 0.34, 32)), mats.titaniumDark);
  pedBase.position.y = 0.17;
  pedBase.castShadow = true;
  pedBase.receiveShadow = true;
  const pedMid = new Mesh(trackGeo(new CylinderGeometry(1.16, 1.28, 0.62, 32)), mats.chassisWhite);
  pedMid.position.y = 0.65;
  pedMid.castShadow = true;
  pedMid.receiveShadow = true;
  const pedTop = new Mesh(trackGeo(new CylinderGeometry(1.18, 1.18, 0.08, 32)), mats.darkGlass);
  pedTop.position.y = 1.0;
  const pedRingMat = trackMat(
    new MeshStandardMaterial({
      color: "#38bdf8",
      emissive: new Color("#0ea5e9"),
      emissiveIntensity: 1.4,
      toneMapped: false,
    }),
  );
  const pedRing = new Mesh(trackGeo(new TorusGeometry(1.22, 0.035, 10, 36)), pedRingMat);
  pedRing.rotation.x = Math.PI * 0.5;
  pedRing.position.y = 0.98;
  showcaseGroup.add(pedBase, pedMid, pedTop, pedRing);
  addContactShadow(group, mats, 3.4, 3.4, LINE_X.showcaseCenter, z0, trackGeo);
  tagPick(showcaseGroup, "showcase");
  group.add(showcaseGroup);

  let lastConsoleKey = "";

  return {
    bayIndex,
    group,
    pickables,
    update(line: ProductionLineState, time: number): void {
      // Tag pickables with active order's session_id so clicking any station opens that order.
      const sid = line.sessionId;
      for (const p of pickables) {
        p.userData.orderSessionId = sid;
        p.traverse((n) => { n.userData.orderSessionId = sid; });
      }

      // Scroll conveyor rubber textures synchronized to physical belt travel!
      if (belt1Mat.map) belt1Mat.map.offset.x = -(line.belt1OffsetM * 0.85);
      if (belt1Mat.normalMap) belt1Mat.normalMap.offset.x = -(line.belt1OffsetM * 0.85);
      if (belt2Mat.map) belt2Mat.map.offset.x = -(line.belt2OffsetM * 0.85);
      if (belt3Mat.map) belt3Mat.map.offset.x = -(line.belt3OffsetM * 0.85);

      // Animate CNC Laser Token Printer head + glowing beam
      cncBridge.position.x = line.printer.x;
      laserHead.position.z = line.printer.z;
      const laserOn = line.printer.laserActive && line.sessionId !== null;
      laserBeam.visible = laserOn;
      bedSpot.visible = laserOn;
      laserBeamMat.opacity = laserOn ? 0.55 + 0.4 * Math.abs(Math.sin(time * 24)) : 0;
      pStatusStripMat.emissive.set(
        line.order?.state === "question" ? "#f59e0b" : line.reworkActive ? "#ef4444" : laserOn ? "#06b6d4" : "#334155",
      );
      pStatusStripMat.emissiveIntensity = line.sessionId ? (laserOn ? 1.85 : 0.75) : 0.15;

      // Animate Archive rack LEDs when Scout Drone is fetching files
      for (let i = 0; i < cassetteLeds.length; i += 1) {
        const pulse = line.drone.active ? 0.5 + 0.5 * Math.sin(time * 8 + i * 1.1) : 0.25;
        cassetteLeds[i].emissiveIntensity = line.sessionId ? 0.25 + pulse * 0.9 : 0.08;
      }

      // Animate Compiler Reactor fusion rings
      const compSpin = line.compilerProgress > 0 ? 4.5 : line.sessionId ? 0.6 : 0.08;
      compRing1.rotation.z = time * compSpin;
      compRing2.rotation.z = -time * compSpin * 1.35;
      compRing1.position.y = 1.55 + Math.sin(time * 2.4 + bayIndex) * 0.18;
      compRing2.position.y = 2.15 - Math.sin(time * 2.4 + bayIndex) * 0.18;

      // Animate QA Laser Curtain & 5-Channel Check LEDs
      const scanning = line.qaScanProgress > 0;
      qaLaserBar.visible = scanning || line.reworkActive;
      qaLaserBar.position.x = Math.sin(time * 3.8 + bayIndex) * 1.15;
      qaLaserMat.color.set(line.reworkActive ? new Color(2.5, 0.22, 0.2) : new Color(0.15, 2.3, 1.4));
      for (let i = 0; i < QA_ORDER.length; i += 1) {
        const st = line.qaState[QA_ORDER[i]];
        const mat = qaLedMats[i];
        if (st === "pass") {
          mat.emissive.set("#10b981");
          mat.emissiveIntensity = 1.8;
        } else if (st === "fail") {
          mat.emissive.set("#ef4444");
          mat.emissiveIntensity = 1.4 + 0.8 * Math.abs(Math.sin(time * 7));
        } else if (st === "stale") {
          mat.emissive.set("#f59e0b");
          mat.emissiveIntensity = 1.25;
        } else {
          mat.emissive.set("#1e293b");
          mat.emissiveIntensity = 0.15;
        }
      }

      // Animate Human Approval Gate barrier arm + amber strobe
      gateArmPivot.rotation.x = line.approvalGateAngle;
      const gateAlert = line.approvalGateAngle < 0.7;
      gateBeaconMat.emissive.set(gateAlert ? "#f59e0b" : "#10b981");
      gateBeaconMat.emissiveIntensity = gateAlert ? 1.5 + 0.9 * Math.abs(Math.sin(time * 6)) : line.sessionId ? 0.65 : 0.1;

      // Showcase ring glows emerald when delivered, cyan when active, muted when standby
      pedRingMat.emissive.set(line.delivered ? "#10b981" : line.sessionId ? "#0ea5e9" : "#334155");
      pedRingMat.emissiveIntensity = line.delivered ? 1.75 : line.sessionId ? 0.95 : 0.2;

      // Repaint live order intake console display only when content actually changes
      const consoleKey = `${line.sessionId}|${line.activeStage}|${line.printer.tokensPrinted}|${line.printer.activeTokenText}|${line.currentFile}|${line.order?.state ?? ""}`;
      if (consoleKey !== lastConsoleKey && screenCanvas && screenTex) {
        lastConsoleKey = consoleKey;
        paintConsoleScreen(screenCanvas, line);
        screenTex.needsUpdate = true;
      }
    },
    dispose(): void {
      for (const g of ownedGeos) g.dispose();
      for (const m of ownedMats) m.dispose();
      for (const t of ownedTexs) t.dispose();
      group.clear();
    },
  };
}

/** Build the shared full-span 3-Axis Overhead Bridge Crane riding high on the roof I-beams. */
export function buildOverheadCrane(mats: FactoryPbrMaterials): HallCraneHandle {
  const group = new Group();
  group.name = "overhead-bridge-crane";
  const ownedGeos: BufferGeometry[] = [];
  const trackGeo = <T extends BufferGeometry>(g: T): T => { ownedGeos.push(g); return g; };

  const bridge = new Group();
  bridge.position.y = 10.35;
  const beamGeo = trackGeo(new BoxGeometry(0.62, 0.55, 27.6));
  for (const bx of [-0.55, 0.55]) {
    const beam = new Mesh(beamGeo, mats.safetyAmber);
    beam.position.x = bx;
    beam.castShadow = true;
    bridge.add(beam);
  }
  const endTruckGeo = trackGeo(new BoxGeometry(2.2, 0.65, 0.65));
  for (const ez of [-13.6, 13.6]) {
    const truck = new Mesh(endTruckGeo, mats.titaniumDark);
    truck.position.set(0, 0.2, ez);
    bridge.add(truck);
  }

  const trolley = new Group();
  const trolleyBody = new Mesh(trackGeo(new BoxGeometry(1.5, 0.45, 1.3)), mats.titaniumDark);
  trolleyBody.position.y = -0.35;
  const cableGeo = trackGeo(new CylinderGeometry(0.02, 0.02, 1.0, 6));
  const cableL = new Mesh(cableGeo, mats.chromeRod);
  const cableR = new Mesh(cableGeo, mats.chromeRod);
  const spreader = new Mesh(trackGeo(new BoxGeometry(1.15, 0.16, 1.15)), mats.safetyAmber);
  spreader.castShadow = true;
  trolley.add(trolleyBody, cableL, cableR, spreader);
  bridge.add(trolley);
  group.add(bridge);

  return {
    group,
    update(state: CraneState): void {
      bridge.position.x = state.x;
      trolley.position.z = state.z;
      const drop = Math.max(0.8, 10.0 - state.hoistY);
      cableL.scale.y = drop;
      cableR.scale.y = drop;
      cableL.position.set(-0.38, -0.55 - drop * 0.5, 0);
      cableR.position.set(0.38, -0.55 - drop * 0.5, 0);
      spreader.position.set(0, -0.55 - drop, 0);
    },
    dispose(): void {
      for (const g of ownedGeos) g.dispose();
      group.clear();
    },
  };
}
