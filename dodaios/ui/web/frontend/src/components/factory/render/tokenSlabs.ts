import {
  Box3,
  BoxGeometry,
  CanvasTexture,
  Color,
  CylinderGeometry,
  Group,
  LinearFilter,
  Mesh,
  MeshStandardMaterial,
  Object3D,
  PlaneGeometry,
  SRGBColorSpace,
  TextureLoader,
  Vector3,
  type Texture,
} from "three";

import {
  BAY_COUNT,
  SLAB_HEIGHT,
  SLAB_LENGTH,
  SLAB_WIDTH,
  showcasePedestalWorld,
} from "../sim/hallLayout";
import type { FileChassis, ProductionLineState, TokenSlab, TokenSlabKind } from "../sim/types";
import { loadModel } from "../world/models";
import type { FactoryPbrMaterials } from "./pbrMaterials";

/**
 * Physical 3D Printed Code / Word Slab Pool, File PCB Chassis Visuals &
 * Real Delivered Artifact Showcase Renderer.
 *
 * Every real streamed token, word, or diff line gets its own crisp,
 * syntax-colored laser-etched 3D metallic-PCB slab riding Belt 1, lifted by
 * the 6-Axis IK Robot Arm, and welded onto the File PCB Chassis.
 */

const MAX_SLAB_SLOTS = 64;
const MAX_CHASSIS_SLOTS = 12;

interface SlabVisual {
  readonly root: Group;
  readonly canvas: HTMLCanvasElement | null;
  readonly texture: CanvasTexture | null;
  readonly faceMat: MeshStandardMaterial;
  readonly edgeMat: MeshStandardMaterial;
  boundId: string | null;
  boundText: string;
}

interface ChassisVisual {
  readonly root: Group;
  readonly statusMat: MeshStandardMaterial;
  readonly coreMesh: Mesh;
}

interface ShowcaseArtifactSlot {
  readonly root: Group;
  loadedUrl: string | null;
  loadedNode: Object3D | null;
  loadedTex: Texture | null;
  readonly fallbackCore: Group;
}

const KIND_ACCENT: Record<TokenSlabKind, { bar: string; fg: string; badge: string }> = {
  add: { bar: "#10b981", fg: "#a7f3d0", badge: "+ CODE" },
  del: { bar: "#ef4444", fg: "#fecaca", badge: "- CUT" },
  token: { bar: "#06b6d4", fg: "#cffafe", badge: "TOKEN" },
  doc: { bar: "#f59e0b", fg: "#fef3c7", badge: "DOC" },
  file: { bar: "#38bdf8", fg: "#e0f2fe", badge: "FILE" },
};

function paintTokenSlab(canvas: HTMLCanvasElement, slab: TokenSlab): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const { width: w, height: h } = canvas;
  const style = KIND_ACCENT[slab.kind];

  // Dark laser-etched silicon/PCB top surface
  ctx.fillStyle = "#0b141c";
  ctx.fillRect(0, 0, w, h);

  // Subtle etched copper border & corner fiducials
  ctx.strokeStyle = style.bar;
  ctx.lineWidth = 6;
  ctx.strokeRect(8, 8, w - 16, h - 16);

  // Badge strip along left side
  ctx.fillStyle = style.bar;
  ctx.fillRect(14, 14, 118, 42);
  ctx.fillStyle = "#051018";
  ctx.font = '800 22px "JetBrains Mono", ui-monospace, monospace';
  ctx.textBaseline = "middle";
  ctx.fillText(style.badge, 24, 36);

  // File tag top right
  const shortFile = slab.filePath.split(/[\\/]/).slice(-1)[0] || "stream";
  ctx.fillStyle = "#7dd3fc";
  ctx.font = '600 20px "JetBrains Mono", ui-monospace, monospace';
  ctx.textAlign = "right";
  ctx.fillText(shortFile.slice(0, 18), w - 22, 36);
  ctx.textAlign = "left";

  // Crisp laser-etched REAL code/word line!
  ctx.fillStyle = style.fg;
  ctx.font = '700 34px "JetBrains Mono", ui-monospace, monospace';
  const prefix = slab.kind === "add" ? "+ " : slab.kind === "del" ? "- " : "";
  const shown = `${prefix}${slab.text}`.slice(0, 22);
  ctx.fillText(shown, 22, h * 0.67);
}

export class FactoryWorkpieceRenderer {
  readonly group = new Group();
  private readonly slabGeo: BoxGeometry;
  private readonly faceGeo: PlaneGeometry;
  private readonly edgeGeo: BoxGeometry;
  private readonly chassisGeo: BoxGeometry;
  private readonly coreGeo: BoxGeometry;
  private readonly slabs: SlabVisual[] = [];
  private readonly chassisPool: ChassisVisual[] = [];
  private readonly showcaseSlots: ShowcaseArtifactSlot[] = [];
  private readonly texLoader = new TextureLoader();
  private readonly ownedMats: MeshStandardMaterial[] = [];
  private readonly ownedGeos: (BoxGeometry | PlaneGeometry | CylinderGeometry)[] = [];
  private disposed = false;

  constructor(mats: FactoryPbrMaterials) {
    this.group.name = "factory-workpieces";
    this.slabGeo = new BoxGeometry(SLAB_LENGTH, SLAB_HEIGHT, SLAB_WIDTH);
    this.faceGeo = new PlaneGeometry(SLAB_LENGTH - 0.05, SLAB_WIDTH - 0.06);
    this.faceGeo.rotateX(-Math.PI * 0.5);
    this.edgeGeo = new BoxGeometry(SLAB_LENGTH + 0.01, 0.025, SLAB_WIDTH + 0.01);
    this.chassisGeo = new BoxGeometry(1.38, 0.09, 0.96);
    this.coreGeo = new BoxGeometry(0.68, 0.42, 0.68);
    this.ownedGeos.push(this.slabGeo, this.faceGeo, this.edgeGeo, this.chassisGeo, this.coreGeo);

    // Pre-allocate clean physical Token Slab pool
    for (let i = 0; i < MAX_SLAB_SLOTS; i += 1) {
      const root = new Group();
      root.visible = false;
      const body = new Mesh(this.slabGeo, mats.aluminumBrushed);
      body.castShadow = true;
      body.receiveShadow = true;

      let canvas: HTMLCanvasElement | null = null;
      let texture: CanvasTexture | null = null;
      if (typeof document !== "undefined") {
        canvas = document.createElement("canvas");
        canvas.width = 512;
        canvas.height = 192;
        texture = new CanvasTexture(canvas);
        texture.colorSpace = SRGBColorSpace;
        texture.minFilter = LinearFilter;
        texture.magFilter = LinearFilter;
        texture.anisotropy = 4;
      }

      const faceMat = new MeshStandardMaterial({
        map: texture,
        color: "#ffffff",
        emissive: new Color("#ffffff"),
        emissiveMap: texture,
        emissiveIntensity: 0.72,
        roughness: 0.28,
        metalness: 0.15,
      });
      const face = new Mesh(this.faceGeo, faceMat);
      face.position.y = SLAB_HEIGHT * 0.5 + 0.004;

      const edgeMat = new MeshStandardMaterial({
        color: "#06b6d4",
        emissive: new Color("#06b6d4"),
        emissiveIntensity: 1.4,
        roughness: 0.25,
        toneMapped: false,
      });
      const edge = new Mesh(this.edgeGeo, edgeMat);
      edge.position.y = -0.01;

      root.add(body, face, edge);
      this.group.add(root);
      this.ownedMats.push(faceMat, edgeMat);
      this.slabs.push({ root, canvas, texture, faceMat, edgeMat, boundId: null, boundText: "" });
    }

    // Pre-allocate downstream File PCB Chassis visuals
    const chassisFrameGeo = new BoxGeometry(1.44, 0.05, 1.02);
    this.ownedGeos.push(chassisFrameGeo);
    for (let i = 0; i < MAX_CHASSIS_SLOTS; i += 1) {
      const root = new Group();
      root.visible = false;
      const board = new Mesh(this.chassisGeo, mats.pcbSubstrate);
      board.castShadow = true;
      board.receiveShadow = true;
      const frame = new Mesh(chassisFrameGeo, mats.aluminumBrushed);
      frame.position.y = -0.025;
      const statusMat = new MeshStandardMaterial({
        color: "#38bdf8",
        emissive: new Color("#0ea5e9"),
        emissiveIntensity: 1.35,
        roughness: 0.2,
        toneMapped: false,
      });
      const coreMesh = new Mesh(this.coreGeo, statusMat);
      coreMesh.position.y = 0.26;
      coreMesh.castShadow = true;
      root.add(board, frame, coreMesh);
      this.group.add(root);
      this.ownedMats.push(statusMat);
      this.chassisPool.push({ root, statusMat, coreMesh });
    }

    // 3 East Showcase Pedestal display mounts (real images / 3D models / holographic code core)
    const holoGeo = new BoxGeometry(0.95, 0.95, 0.95);
    const ringGeo = new CylinderGeometry(0.68, 0.68, 0.05, 24);
    const outerGlassGeo = new BoxGeometry(1.12, 1.12, 1.12);
    this.ownedGeos.push(holoGeo, ringGeo, outerGlassGeo);
    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const root = new Group();
      const p = showcasePedestalWorld(bay);
      root.position.set(p.x, p.y, p.z);
      root.visible = false;

      const fallbackCore = new Group();
      const baseDisc = new Mesh(ringGeo, mats.aluminumBrushed);
      baseDisc.position.y = 0.04;
      const innerCube = new Mesh(holoGeo, mats.pcbSubstrate);
      innerCube.position.y = 0.62;
      innerCube.castShadow = true;
      const outerGlass = new Mesh(outerGlassGeo, mats.cleanGlass);
      outerGlass.position.y = 0.62;
      fallbackCore.add(baseDisc, innerCube, outerGlass);
      root.add(fallbackCore);

      this.group.add(root);
      this.showcaseSlots.push({ root, loadedUrl: null, loadedNode: null, loadedTex: null, fallbackCore });
    }
  }

  getPickables(): Object3D[] {
    const out: Object3D[] = [];
    for (const s of this.slabs) if (s.root.visible) out.push(s.root);
    for (const c of this.chassisPool) if (c.root.visible) out.push(c.root);
    for (const sh of this.showcaseSlots) if (sh.root.visible) out.push(sh.root);
    return out;
  }

  sync(lines: readonly ProductionLineState[], time: number): void {
    // 1. Sync every physical Token Slab on Belt 1, in IK gripper, or welded onto Assembly PCB
    const activeSlabs: TokenSlab[] = [];
    for (const line of lines) {
      for (const s of line.activeSlabs) activeSlabs.push(s);
    }

    for (let i = 0; i < this.slabs.length; i += 1) {
      const slot = this.slabs[i];
      const slab = activeSlabs[i];
      if (!slab) {
        slot.root.visible = false;
        slot.boundId = null;
        continue;
      }
      slot.root.visible = true;
      slot.root.position.set(slab.pos.x, slab.pos.y, slab.pos.z);
      slot.root.scale.setScalar(slab.stage === "assembled" ? 0.72 : 1.0);
      slot.root.userData.orderSessionId = slab.sessionId;
      slot.root.userData.bayIndex = slab.bayIndex;
      slot.root.userData.station = slab.stage === "assembled" ? "assembly" : "printer";

      if (slot.boundId !== slab.id || slot.boundText !== slab.text) {
        slot.boundId = slab.id;
        slot.boundText = slab.text;
        const accent = KIND_ACCENT[slab.kind];
        slot.edgeMat.color.set(accent.bar);
        slot.edgeMat.emissive.set(accent.bar);
        if (slot.canvas && slot.texture) {
          paintTokenSlab(slot.canvas, slab);
          slot.texture.needsUpdate = true;
        }
      }
      // Fresh laser-printed thermal glow smoothly cools as slab moves along Belt 1
      slot.faceMat.emissiveIntensity = 0.62 + slab.heat * 0.95;
      slot.edgeMat.emissiveIntensity = 0.85 + slab.heat * 1.4;
    }

    // 2. Sync downstream File PCB Chassis (Belts 2/3, Compiler, QA, Rework, AGV)
    const traveling: FileChassis[] = [];
    for (const line of lines) {
      for (const ch of line.chassis) {
        if (ch.stage !== "assembly" && ch.stage !== "showcase") traveling.push(ch);
      }
    }
    for (let i = 0; i < this.chassisPool.length; i += 1) {
      const vis = this.chassisPool[i];
      const ch = traveling[i];
      if (!ch) {
        vis.root.visible = false;
        continue;
      }
      vis.root.visible = true;
      vis.root.position.set(ch.pos.x, ch.pos.y, ch.pos.z);
      vis.root.userData.orderSessionId = ch.sessionId;
      vis.root.userData.bayIndex = ch.bayIndex;
      vis.root.userData.station = ch.stage === "qa_scan" ? "qa" : "compiler";

      const isCompiled = ch.stage === "belt_qa" || ch.stage === "qa_scan" || ch.stage === "gate" || ch.stage === "agv";
      vis.coreMesh.visible = isCompiled || ch.stage === "rework";
      if (ch.stage === "rework" || ch.passed === false) {
        vis.statusMat.color.set("#ef4444");
        vis.statusMat.emissive.set("#ef4444");
      } else if (ch.passed === true) {
        vis.statusMat.color.set("#10b981");
        vis.statusMat.emissive.set("#10b981");
      } else {
        vis.statusMat.color.set("#38bdf8");
        vis.statusMat.emissive.set("#0ea5e9");
      }
    }

    // 3. Sync East Showcase Pedestals (real generated model/image or illuminated code architecture core!)
    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const line = lines[bay];
      const slot = this.showcaseSlots[bay];
      if (!line || !line.delivered || !line.order) {
        slot.root.visible = false;
        continue;
      }
      slot.root.visible = true;
      slot.root.rotation.y = time * 0.45 + bay;
      slot.root.userData.orderSessionId = line.sessionId;
      slot.root.userData.bayIndex = bay;
      slot.root.userData.station = "showcase";

      const modelArt = line.order.artifacts.find((a) => a.kind === "model");
      const imgArt = line.order.artifacts.find((a) => a.kind === "image");
      const targetUrl = modelArt?.url ?? imgArt?.url ?? null;

      if (targetUrl !== slot.loadedUrl) {
        this.clearShowcaseArtifact(slot);
        slot.loadedUrl = targetUrl;
        if (modelArt) {
          this.loadShowcaseModel(slot, modelArt.name, modelArt.url);
        } else if (imgArt) {
          this.loadShowcaseImage(slot, imgArt.url);
        }
      }
      slot.fallbackCore.visible = slot.loadedNode === null;
    }
  }

  private clearShowcaseArtifact(slot: ShowcaseArtifactSlot): void {
    if (slot.loadedNode) {
      slot.root.remove(slot.loadedNode);
      slot.loadedNode = null;
    }
    if (slot.loadedTex) {
      slot.loadedTex.dispose();
      slot.loadedTex = null;
    }
  }

  private loadShowcaseModel(slot: ShowcaseArtifactSlot, name: string, url: string): void {
    void loadModel(url, name).then((loaded) => {
      if (this.disposed || slot.loadedUrl !== url || !loaded) return;
      const box = new Box3().setFromObject(loaded);
      const size = box.getSize(new Vector3());
      const center = box.getCenter(new Vector3());
      const maxDim = Math.max(size.x, size.y, size.z, 0.001);
      const scale = 1.15 / maxDim;
      loaded.scale.setScalar(scale);
      loaded.position.set(-center.x * scale, 0.14 - box.min.y * scale, -center.z * scale);
      loaded.traverse((n) => {
        if (n instanceof Mesh) {
          n.castShadow = true;
          n.receiveShadow = true;
        }
      });
      slot.loadedNode = loaded;
      slot.root.add(loaded);
    }).catch(() => {
      // Fall back to the illuminated code core if a model format cannot be decoded in this browser.
    });
  }

  private loadShowcaseImage(slot: ShowcaseArtifactSlot, url: string): void {
    this.texLoader.load(
      url,
      (tex) => {
        if (this.disposed || slot.loadedUrl !== url) {
          tex.dispose();
          return;
        }
        tex.colorSpace = SRGBColorSpace;
        slot.loadedTex = tex;
        const frame = new Group();
        const backing = new Mesh(new BoxGeometry(1.52, 1.02, 0.08), new MeshStandardMaterial({ color: "#1e293b", metalness: 0.8, roughness: 0.3 }));
        const imgMat = new MeshStandardMaterial({
          map: tex,
          emissive: new Color("#ffffff"),
          emissiveMap: tex,
          emissiveIntensity: 0.45,
          roughness: 0.2,
        });
        const front = new Mesh(new PlaneGeometry(1.42, 0.92), imgMat);
        front.position.z = 0.045;
        const back = new Mesh(new PlaneGeometry(1.42, 0.92), imgMat);
        back.position.z = -0.045;
        back.rotation.y = Math.PI;
        frame.add(backing, front, back);
        frame.position.y = 0.68;
        slot.loadedNode = frame;
        slot.root.add(frame);
      },
      undefined,
      () => {
        // Leave fallback core visible if image fails to load.
      },
    );
  }

  dispose(): void {
    this.disposed = true;
    for (const s of this.slabs) s.texture?.dispose();
    for (const sh of this.showcaseSlots) this.clearShowcaseArtifact(sh);
    for (const m of this.ownedMats) m.dispose();
    for (const g of this.ownedGeos) g.dispose();
    this.group.clear();
  }
}
