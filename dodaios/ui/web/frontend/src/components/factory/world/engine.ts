import {
  ACESFilmicToneMapping, AmbientLight, BackSide, BufferAttribute, Color, DirectionalLight,
  Float32BufferAttribute, FogExp2, HalfFloatType, HemisphereLight, Mesh, MeshBasicMaterial,
  PerspectiveCamera, PMREMGenerator, PointLight, Scene, SphereGeometry, SRGBColorSpace,
  Vector2, Vector3, WebGLRenderer, WebGLRenderTarget, type Object3D, type SkinnedMesh, type Texture,
} from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";

import { releaseWebglContext } from "@/hooks/useWebglSurface";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";

import { recall, remember } from "../data/memory";
import type { FactoryOrder } from "../data/orders";
import {
  aggregateWorkshopActivity, routeOrderToWorkshops, WORKSHOP_IDS,
  type OrderWorkshopRouting, type WorkshopId,
} from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import { FactoryParticleSystem } from "../vfx/particles";
import { WeldingSparksSystem } from "../vfx/weldingSparks";
import type { WorkshopModule } from "../workshops/types";
import { buildW01SyntaxFoundry } from "../workshops/w01SyntaxFoundry";
import { buildW02CodeAssembly } from "../workshops/w02CodeAssembly";
import { buildW03AppSurface } from "../workshops/w03AppSurface";
import { buildW04GlassDiagram } from "../workshops/w04GlassDiagram";
import { buildW05SoundMill } from "../workshops/w05SoundMill";
import { buildW06ImagePrint } from "../workshops/w06ImagePrint";
import { buildW07FilmWorks } from "../workshops/w07FilmWorks";
import { buildW08ModelWorks } from "../workshops/w08ModelWorks";
import { buildW09GameWorld } from "../workshops/w09GameWorld";
import { buildW10FinalAssembly, type W10FinalAssemblyModule } from "../workshops/w10FinalAssembly";
import { CameraRig, type CameraMode } from "./cameraRig";
import { arrivalSpot, buildCatwalkNetwork, type CatwalkNetwork } from "./catwalks";
import { CollisionGrid, walkableReach } from "./collision";
import { buildMegastructureChasm, type ChasmWorld } from "./chasm";
import { batchStaticSceneMeshes, type StaticBatchResult } from "./drawBatcher";
import { GlbKit } from "./glbKit";
import { createMaterials, type FactoryMaterials } from "./materials";
import { OrderFlowSystem } from "./orderFlow";
import { FactoryPicker, type PickHit } from "./picking";
import { Player, type ViewMode } from "./player";
import { buildConvergingRailNetwork, type RailNetwork } from "./railNetwork";
import { FactorySoundscape } from "./soundscape";
import { WORKSHOP_SITES } from "./topology";
import { buildTenWorksTram, type TenWorksTram } from "./tram10";
import { Walk } from "./walk";

export type Quality = "high" | "balanced" | "reduced";
interface QualitySpec {
  lines: number; pixelRatio: number; bloom: boolean; lights: number;
  textures: number; detail: 0 | 1 | 2; antialias: boolean;
}
export const QUALITY: Record<Quality, QualitySpec> = {
  high: { lines: 10, pixelRatio: 1.5, bloom: true, lights: 10, textures: 512, detail: 2, antialias: true },
  balanced: { lines: 10, pixelRatio: 1.25, bloom: true, lights: 6, textures: 512, detail: 1, antialias: true },
  reduced: { lines: 10, pixelRatio: 1, bloom: false, lights: 3, textures: 256, detail: 0, antialias: false },
};

export type PromptAction = "board" | "alight" | "alightNext" | "rideOn" | "call" | "open" | "talk" | "replay";
export interface Prompt { action: PromptAction; key: "E" | "R" | "F"; stop?: number; sessionId?: string }
export interface HudState {
  aboard: boolean; view: ViewMode; cameraMode: CameraMode; activeWorkshop: WorkshopId;
  activeWorkshops: WorkshopId[]; soundEnabled: boolean; ready: boolean; stop: number | null;
  level: 0 | 1 | 2; sessionId: string | null; prompts: Prompt[]; gettingOff: boolean;
  tram: { atStop: number | null; next: number; down: boolean; leavesIn: number | null };
  looking: boolean;
}
export interface EngineCallbacks {
  onHud: (state: HudState) => void;
  onOpen: (sessionId: string) => void;
  onTalk: (sessionId: string) => void;
  onAnswer?: (sessionId: string) => void;
  onHandheld: () => void;
}
export interface EngineOptions { quality: Quality; say: Say; still: boolean; callbacks: EngineCallbacks }
export interface PerfReport {
  frames: number; averageMs: number; p50Ms: number; p95Ms: number; p99Ms: number; maxMs: number;
  drawCalls: number; triangles: number; pixelRatio: number; width: number; height: number; renderer: string;
}

const FOG = 0x170704;
const MAX_FPS = 60;
const IDLE_ACTIVE_FPS = 20;
const IDLE_SETTLE_MS = 3_000;
const FROZEN_HERO_TIME = 12.4;

function buildEnvironment(renderer: WebGLRenderer): Texture {
  const envScene = new Scene();
  const shell = new Mesh(new SphereGeometry(50, 24, 16), new MeshBasicMaterial({ side: BackSide, vertexColors: true }));
  const position = shell.geometry.getAttribute("position");
  const colours = new Float32Array(position.count * 3);
  const top = new Color(0.14, 0.22, 0.34);
  const middle = new Color(0.14, 0.055, 0.032);
  const bottom = new Color(1.25, 0.36, 0.09);
  const c = new Color();
  for (let i = 0; i < position.count; i += 1) {
    const h = position.getY(i) / 50;
    if (h > 0) c.copy(middle).lerp(top, Math.min(1, h * 1.4));
    else c.copy(middle).lerp(bottom, Math.min(1, -h * 1.2) ** 1.35);
    colours.set([c.r, c.g, c.b], i * 3);
  }
  shell.geometry.setAttribute("color", new BufferAttribute(colours, 3));
  envScene.add(shell);

  const lamps: readonly [number, number, number, number, number, number][] = [
    [10, 28, 22, 2.4, 3.0, 3.8], [-24, 26, -14, 2.4, 3.0, 3.8], [24, 26, -18, 2.4, 3.0, 3.8],
    [22, 14, 12, 1.75, 1.32, 0.84], [-18, 15, -22, 1.65, 1.24, 0.78],
    [0, -24, 0, 1.45, 0.44, 0.12],
  ];
  for (const [x, y, z, r, g, b] of lamps) {
    const orb = new Mesh(new SphereGeometry(2.8, 8, 6), new MeshBasicMaterial({ color: new Color(r, g, b) }));
    orb.position.set(x, y, z);
    envScene.add(orb);
  }
  const gen = new PMREMGenerator(renderer);
  const target = gen.fromScene(envScene, 0.04);
  gen.dispose();
  envScene.traverse((node) => {
    const mesh = node as Mesh;
    mesh.geometry?.dispose();
    if (mesh.material && !Array.isArray(mesh.material)) mesh.material.dispose();
  });
  return target.texture;
}

/**
 * Guarantees every mesh whose material uses `vertexColors: true` (including
 * excluded `OrderFlowSystem` sleds/cargo and custom workshop split meshes) has
 * a matching-count RGB `color` attribute so WebGL2 never reads default black.
 */
function ensureVertexColorAttributes(root: Object3D): void {
  root.traverse((obj) => {
    if (!(obj instanceof Mesh)) return;
    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    if (!mats.some((m) => m && m.vertexColors)) return;
    const pos = obj.geometry.getAttribute("position");
    if (!pos || pos.count === 0) return;
    const col = obj.geometry.getAttribute("color");
    if (!col || col.count !== pos.count) {
      const ones = new Float32Array(pos.count * 3);
      ones.fill(1);
      obj.geometry.setAttribute("color", new Float32BufferAttribute(ones, 3));
    }
  });
}

/**
 * A skinned mesh that is culled works out its bounds on first sight by moving every vertex
 * through its bones, a long stall on the first frame. Its rest pose, with room to move, is
 * as good for culling and costs nothing.
 */
function boundSkinnedMeshes(root: Object3D): void {
  root.traverse((node) => {
    const mesh = node as SkinnedMesh;
    if (!mesh.isSkinnedMesh || !mesh.frustumCulled || mesh.boundingSphere) return;
    if (!mesh.geometry.boundingSphere) mesh.geometry.computeBoundingSphere();
    const rest = mesh.geometry.boundingSphere;
    if (!rest) return;
    mesh.boundingSphere = rest.clone();
    mesh.boundingSphere.radius *= 1.5;
  });
}

export class FactoryEngine {
  private readonly renderer: WebGLRenderer;
  private readonly composer: EffectComposer | null;
  private readonly bloomPass: UnrealBloomPass | null;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(50, 1, 0.25, 420);
  private readonly materials: FactoryMaterials;
  private readonly environment: Texture;
  private readonly kit = new GlbKit();
  private readonly walk = new Walk();
  private readonly player: Player;
  private readonly sound = new FactorySoundscape();
  private readonly lights: PointLight[] = [];
  private readonly lampSpots: Vector3[] = [];
  private readonly spec: QualitySpec;
  private readonly callbacks: EngineCallbacks;
  private readonly resize: ResizeObserver | null = null;
  private readonly frameTimes: number[] = [];
  private readonly keyHandler: (e: KeyboardEvent) => void;
  private readonly pointerActivityHandler: () => void;
  private readonly unsubscribeWindowActivity: () => void;

  private chasm: ChasmWorld | null = null;
  private rails: RailNetwork | null = null;
  private catwalks: CatwalkNetwork | null = null;
  private tram: TenWorksTram | null = null;
  private orderFlow: OrderFlowSystem | null = null;
  private sparks: WeldingSparksSystem | null = null;
  private particles: FactoryParticleSystem | null = null;
  private cameraRig: CameraRig | null = null;
  private picker: FactoryPicker | null = null;
  private collision: CollisionGrid | null = null;
  private staticBatch: StaticBatchResult | null = null;
  private workshops: WorkshopModule[] = [];
  private w10Hub: W10FinalAssemblyModule | null = null;

  private orders: FactoryOrder[] = [];
  private routings: OrderWorkshopRouting[] = [];
  private say: Say;
  private followed: string | null;
  private activeWorkshop: WorkshopId = "w10";
  private ready = false;
  private renderedOnce = false;
  private frozen = false;
  private frame = 0;
  private last = 0;
  private time = 0;
  private awake = true;
  private disposed = false;
  private still: boolean;
  private inputEnabled = true;
  private hudKey = "";
  private hudAt = 0;
  private lightsAt = 0;
  private discard = false;
  private prevOrderCount = 0;
  private prevQuestionCount = 0;
  private pendingOrderBind = false;
  private ordersBoundOnce = false;
  private lastActivityAt = performance.now();
  rate = 1;
  frameCap = MAX_FPS;
  /** Milliseconds from construction to each stage of building the world. */
  readonly timings: Record<string, number> = {};
  private readonly bornAt = performance.now();

  constructor(private readonly host: HTMLElement, options: EngineOptions) {
    this.spec = QUALITY[options.quality];
    this.callbacks = options.callbacks;
    this.still = options.still;
    this.say = options.say;

    this.renderer = new WebGLRenderer({ antialias: this.spec.antialias, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.spec.pixelRatio, 1.5));
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.renderer.info.autoReset = false;
    // Reading back each shader's log stalls the GPU queue; only worth it while developing.
    this.renderer.debug.checkShaderErrors = Boolean(import.meta.env?.DEV);
    Object.assign(this.renderer.domElement.style, { display: "block", width: "100%", height: "100%" });
    host.appendChild(this.renderer.domElement);

    this.scene.background = new Color(FOG);
    this.scene.fog = new FogExp2(FOG, 0.0052);
    this.environment = buildEnvironment(this.renderer);
    this.scene.environment = this.environment;
    this.scene.add(new HemisphereLight(0x7490b5, 0x5c1d09, 0.78));
    this.scene.add(new AmbientLight(0x28262b, 0.24));

    const abyssUp = new DirectionalLight(0xd94b14, 0.82);
    abyssUp.position.set(24, -180, 32);
    const steelRim = new DirectionalLight(0xc8e0ff, 1.48);
    steelRim.position.set(-45, 160, -35);
    this.scene.add(abyssUp, steelRim);

    this.materials = createMaterials(this.spec.textures);
    this.player = new Player(this.materials);
    this.player.figure.visible = false;
    this.scene.add(this.player.figure);

    for (let i = 0; i < this.spec.lights; i += 1) {
      const light = new PointLight(0xffd4a0, 0, 18, 2.0);
      this.lights.push(light);
      this.scene.add(light);
    }

    if (this.spec.bloom) {
      const size = this.renderer.getDrawingBufferSize(new Vector2());
      const target = new WebGLRenderTarget(Math.max(1, size.x), Math.max(1, size.y), {
        type: HalfFloatType, samples: this.spec.antialias ? 4 : 0,
      });
      this.composer = new EffectComposer(this.renderer, target);
      this.composer.addPass(new RenderPass(this.scene, this.camera));
      const halfRes = new Vector2(Math.max(1, Math.floor(size.x / 2)), Math.max(1, Math.floor(size.y / 2)));
      this.bloomPass = new UnrealBloomPass(halfRes, 0.18, 0.26, 1.48);
      this.composer.addPass(this.bloomPass);
      this.composer.addPass(new OutputPass());
    } else {
      this.composer = null;
      this.bloomPass = null;
    }

    this.followed = recall().followed;
    this.keyHandler = (e: KeyboardEvent) => this.onKeyDown(e);
    this.pointerActivityHandler = () => this.bumpActivity();
    window.addEventListener("keydown", this.keyHandler);
    host.addEventListener("pointerdown", this.pointerActivityHandler, { passive: true });
    host.addEventListener("pointermove", this.pointerActivityHandler, { passive: true });
    host.addEventListener("wheel", this.pointerActivityHandler, { passive: true });
    this.unsubscribeWindowActivity = subscribeWindowActivity(() => {
      if (isWindowPaused()) this.stopLoop();
      else this.bumpActivity();
    });
    if (typeof ResizeObserver !== "undefined") {
      this.resize = new ResizeObserver(() => this.fit());
      this.resize.observe(host);
    }
    this.fit();
    this.last = performance.now();
    this.lastActivityAt = this.last;
    this.scheduleFrame();
    void this.initWorld();
  }

  private async initWorld(): Promise<void> {
    const mark = (name: string) => { this.timings[name] = Math.round(performance.now() - this.bornAt); };
    await this.kit.loadAll();
    mark("assets");
    if (this.disposed) return;

    const bgDetail = (this.spec.detail > 0 ? this.spec.detail - 1 : 0) as 0 | 1 | 2;
    this.chasm = buildMegastructureChasm(this.kit, bgDetail);
    this.rails = buildConvergingRailNetwork(this.kit, bgDetail);
    this.catwalks = buildCatwalkNetwork(this.kit, this.walk);
    this.tram = buildTenWorksTram(this.kit);
    if (this.still) this.tram.placeAtStop(0);
    this.scene.add(this.chasm.group, this.rails.group, this.catwalks.group, this.tram.group);
    this.lampSpots.push(...this.chasm.lampSpots, ...this.rails.lampSpots);

    mark("shell");
    const w10 = buildW10FinalAssembly(this.kit, WORKSHOP_SITES.w10, this.spec.detail);
    this.w10Hub = w10;
    this.workshops = [
      buildW01SyntaxFoundry(this.kit, WORKSHOP_SITES.w01, this.spec.detail),
      buildW02CodeAssembly(this.kit, WORKSHOP_SITES.w02, this.spec.detail),
      buildW03AppSurface(this.kit, WORKSHOP_SITES.w03, this.spec.detail),
      buildW04GlassDiagram(this.kit, WORKSHOP_SITES.w04, this.spec.detail),
      buildW05SoundMill(this.kit, WORKSHOP_SITES.w05, this.spec.detail),
      buildW06ImagePrint(this.kit, WORKSHOP_SITES.w06, this.spec.detail),
      buildW07FilmWorks(this.kit, WORKSHOP_SITES.w07, this.spec.detail),
      buildW08ModelWorks(this.kit, WORKSHOP_SITES.w08, this.spec.detail),
      buildW09GameWorld(this.kit, WORKSHOP_SITES.w09, this.spec.detail),
      w10,
    ];

    mark("workshops");
    this.sparks = new WeldingSparksSystem();
    this.particles = new FactoryParticleSystem();
    this.scene.add(this.sparks.group, this.particles.group);

    const pickRoots: Object3D[] = [];
    for (const ws of this.workshops) {
      this.scene.add(ws.group);
      this.lampSpots.push(...ws.lampSpots);
      pickRoots.push(...ws.pickables);
      if (ws.id === "w04" && ws.sparkSpots?.[0]) this.sparks.setDynamicSite("w04_saw", { position: ws.sparkSpots[0], active: true, intensity: 1.0 });
      if (ws.id === "w08" && ws.sparkSpots?.[0]) this.sparks.setDynamicSite("w08_stag", { position: ws.sparkSpots[0], active: true, intensity: 1.15 });
      if (ws.id === "w10" && ws.sparkSpots?.[0]) this.sparks.setDynamicSite("w10_qa_alert", { position: ws.sparkSpots[0], active: false, intensity: 1.2 });
      if (ws.id === "w06" && ws.tileOrigin) {
        this.particles.setW06Origin(ws.tileOrigin, WORKSHOP_SITES.w06.yaw);
        this.particles.setW06Active(true, 1.0);
      }
      if (ws.id === "w01" && ws.steamSpots?.[0]) this.particles.setSteamVent("w01_casting_pit", ws.steamSpots[0], 1.35);
      if (ws.id === "w04" && ws.steamSpots?.[0]) this.particles.setSteamVent("w04_crucibles", ws.steamSpots[1] ?? ws.steamSpots[0], 1.15);
      if (ws.id === "w05" && ws.steamSpots?.[0]) this.particles.setSteamVent("w05_wave_stamper", ws.steamSpots[0], 1.05);
    }

    this.orderFlow = new OrderFlowSystem(this.kit);
    this.scene.add(this.orderFlow.group);
    const flow = this.orderFlow;
    this.player.movers = () => flow.movingBoxes();

    this.cameraRig = new CameraRig({
      camera: this.camera, host: this.host, canvas: this.renderer.domElement,
      walk: this.walk, player: this.player, tram: this.tram, orderFlow: this.orderFlow,
      initialMode: "walk", onModeChange: () => this.emitHud(true),
    });
    const tram = this.tram;
    this.cameraRig.tramStop = () => tram.atStop() ?? tram.nextStop();
    this.cameraRig.setEnabled(this.inputEnabled);
    if (this.followed) this.cameraRig.setFollowedOrder(this.followed);

    this.picker = new FactoryPicker({
      canvas: this.renderer.domElement, camera: this.camera, onPick: (hit) => this.handlePick(hit),
    });
    this.picker.setEnabled(this.inputEnabled);
    this.picker.setTargets([...pickRoots, ...this.orderFlow.getClickableRoots()]);

    const excludeRoots: Object3D[] = [
      this.player.figure, this.tram.car, this.orderFlow.group, this.sparks.group, this.particles.group,
    ];
    for (const name of [
      "w10_approval_beacon_bulb", "w10_delivery_energy_ring",
      "w10_qa_lantern_test", "w10_qa_lantern_types", "w10_qa_lantern_lint", "w10_qa_lantern_build", "w10_qa_lantern_gate",
    ]) {
      const node = w10.group.getObjectByName(name);
      if (node) excludeRoots.push(node);
    }

    mark("systems");
    ensureVertexColorAttributes(this.scene);
    this.staticBatch = batchStaticSceneMeshes(this.scene, (t) => this.stepForBatch(t), excludeRoots);
    this.scene.add(this.staticBatch.group);
    mark("batched");
    boundSkinnedMeshes(this.scene);

    // Hand every shader to the driver now: it compiles them on its own threads (where it can)
    // while the collision is built below, so the first look around never stalls on one.
    // A shader's variant depends on where it draws: compile for the post-processing buffer
    // when there is one, as that is where every frame is drawn.
    const previousTarget = this.renderer.getRenderTarget();
    if (this.composer) this.renderer.setRenderTarget(this.composer.readBuffer);
    const shadersReady = this.renderer.compileAsync(this.scene, this.camera).catch((error: unknown) => {
      console.warn("factory: shader warm-up failed; shaders compile on first use", error);
    });
    this.renderer.setRenderTarget(previousTarget);

    // What the person bumps into: every solid surface at body height over the walkways.
    const grid = CollisionGrid.forPatches(this.walk.all());
    grid.addScene(this.scene, new Set<Object3D>(excludeRoots.concat(this.tram.group)));
    this.collision = grid;
    this.cameraRig.setCollision(grid);
    mark("collision");

    await shadersReady;
    if (this.disposed) return;
    mark("shaders");

    this.ready = true;
    this.bindOrdersToScene();
    const now = performance.now();
    this.stepScene(0, now);
    this.placeLights(now, true);
    this.emitHud(true);
    mark("ready");
    if (this.frozen) this.auditRenderNow();
    else if (!isWindowPaused() && this.awake) {
      this.renderFrame(0);
      this.bumpActivity();
    }
  }

  private handlePick(hit: PickHit): void {
    if (hit.kind === "approval") {
      const asking = this.orders.find((o) => o.question !== null);
      if (asking && this.callbacks.onAnswer) this.callbacks.onAnswer(asking.session_id);
      else this.callbacks.onHandheld();
      return;
    }
    if (hit.kind === "order" && hit.sessionId) { this.callbacks.onOpen(hit.sessionId); return; }
    if (hit.kind === "hub_cube") {
      const first = this.orders.find((o) => o.state === "delivered") ?? this.orders[0];
      if (first) this.callbacks.onOpen(first.session_id);
      return;
    }
    if (hit.workshopId) this.focusWorkshop(hit.workshopId);
  }

  private onKeyDown(e: KeyboardEvent): void {
    if (!this.inputEnabled || this.disposed) return;
    this.bumpActivity();
    const el = e.target as HTMLElement | null;
    if (el && typeof el.closest === "function" && el.closest("input, textarea, select, [contenteditable]")) return;
    if (e.code === "Tab") { e.preventDefault(); this.callbacks.onHandheld(); return; }
    if (e.code === "KeyM" && !e.repeat) this.setSoundEnabled(!this.sound.enabled);
  }

  private scheduleFrame(): void {
    if (this.disposed || this.frame !== 0 || !this.awake || this.frozen || isWindowPaused()) return;
    this.last = performance.now();
    this.frame = requestAnimationFrame(this.loop);
  }

  private stopLoop(): void {
    if (this.frame !== 0) {
      cancelAnimationFrame(this.frame);
      this.frame = 0;
    }
  }

  private bumpActivity(): void {
    this.lastActivityAt = performance.now();
    this.scheduleFrame();
  }

  setAwake(awake: boolean): void {
    this.awake = awake;
    if (awake) this.bumpActivity();
    else this.stopLoop();
  }
  setStill(still: boolean): void {
    this.still = still;
    if (still && this.sound.enabled) this.sound.setEnabled(false);
    this.bumpActivity();
  }
  setSay(say: Say): void { this.say = say; this.bindOrdersToScene(); this.bumpActivity(); }
  followedId(): string | null { return this.followed; }
  getCameraMode(): CameraMode { return this.cameraRig?.getMode() ?? "walk"; }
  isSoundEnabled(): boolean { return this.sound.enabled; }
  callTram(stop: number): void { this.tram?.callTo(stop); this.bumpActivity(); }
  ordersNow(): FactoryOrder[] { return this.orders; }
  abandon(): void { this.discard = true; }

  setInputEnabled(enabled: boolean): void {
    this.inputEnabled = enabled;
    this.cameraRig?.setEnabled(enabled);
    this.picker?.setEnabled(enabled);
    if (enabled) this.bumpActivity();
  }

  setFollowed(sessionId: string | null): void {
    this.followed = sessionId;
    this.cameraRig?.setFollowedOrder(sessionId);
    if (sessionId && this.cameraRig?.getMode() === "follow") this.cameraRig.followOrder(sessionId);
    this.bumpActivity();
  }

  setCameraMode(mode: CameraMode): void {
    if (!this.cameraRig) return;
    if (mode === "follow" && !this.followed && this.orders[0]) {
      this.followed = this.orders[0].session_id;
      this.cameraRig.setFollowedOrder(this.followed);
    }
    this.cameraRig.setMode(mode);
    this.tram?.setPassenger(mode === "tram");
    this.emitHud(true);
    this.bumpActivity();
  }

  /** Take the person to a workshop: they stand on its deck, looking in. */
  focusWorkshop(id: WorkshopId): void {
    this.activeWorkshop = id;
    this.tram?.setPassenger(false);
    this.cameraRig?.travelTo(id);
    this.emitHud(true);
    this.bumpActivity();
  }

  /** Switch between seeing the figure from behind and through its eyes. */
  toggleView(): void {
    this.cameraRig?.toggleWalkView();
    this.emitHud(true);
    this.bumpActivity();
  }

  setSoundEnabled(on: boolean): void {
    this.sound.setEnabled(on && !this.still);
    this.emitHud(true);
  }

  stopOf(sessionId: string): number | null {
    const routing = this.routings.find((r) => r.sessionId === sessionId);
    return routing ? WORKSHOP_IDS.indexOf(routing.primaryWorkshop) : null;
  }

  replay(sessionId: string): void {
    const routing = this.routings.find((r) => r.sessionId === sessionId);
    if (routing) this.focusWorkshop(routing.primaryWorkshop);
  }

  setOrders(orders: FactoryOrder[]): void {
    this.orders = orders;
    this.routings = orders.map((o) => routeOrderToWorkshops(o));
    if (!this.followed && orders[0]) {
      this.followed = orders[0].session_id;
      this.cameraRig?.setFollowedOrder(this.followed);
    }
    const questions = orders.filter((o) => o.question !== null).length;
    if (questions > this.prevQuestionCount) this.sound.playApprovalPulse();
    else if (orders.length > this.prevOrderCount) this.sound.playForgePour();
    this.prevOrderCount = orders.length;
    this.prevQuestionCount = questions;
    if (this.frozen && this.ordersBoundOnce) {
      this.pendingOrderBind = true;
    } else {
      this.bindOrdersToScene();
    }
    if (!this.frozen) {
      this.emitHud(true);
      this.bumpActivity();
    }
  }

  private matchWorkshopOrders(wsId: WorkshopId, byId: Map<string, FactoryOrder>) {
    const routings = wsId === "w10" ? this.routings : this.routings.filter((r) => r.activeWorkshops.includes(wsId));
    const orders = routings.map((r) => byId.get(r.sessionId)).filter((o): o is FactoryOrder => o !== undefined);
    return { orders, routings };
  }

  private bindOrdersToScene(): void {
    if (!this.ready) return;
    if (this.orders.length > 0) this.ordersBoundOnce = true;
    this.pendingOrderBind = false;
    this.orderFlow?.setOrders(this.orders);
    const byId = new Map(this.orders.map((o) => [o.session_id, o]));
    for (const ws of this.workshops) {
      const matched = this.matchWorkshopOrders(ws.id, byId);
      ws.bindOrders(matched.orders, matched.routings, this.say);
    }
    if (this.w10Hub && this.sparks) {
      const hasFail = Object.values(this.w10Hub.getQaState()).includes("fail");
      this.sparks.setSiteActive("w10_qa_alert", hasFail, hasFail ? 1.35 : 0);
    }
    if (this.picker && this.orderFlow) {
      const roots: Object3D[] = [];
      for (const ws of this.workshops) roots.push(...ws.pickables);
      roots.push(...this.orderFlow.getClickableRoots());
      this.picker.setTargets(roots);
    }
  }

  private fit(): void {
    const width = Math.max(1, this.host.clientWidth);
    const height = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(width, height, false);
    this.composer?.setSize(width, height);
    if (this.bloomPass) {
      const buf = this.renderer.getDrawingBufferSize(new Vector2());
      this.bloomPass.setSize(Math.max(1, Math.floor(buf.x / 2)), Math.max(1, Math.floor(buf.y / 2)));
    }
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.bumpActivity();
  }

  private hasActiveMotion(): boolean {
    if (this.cameraRig?.isLooking()) return true;
    const mode = this.getCameraMode();
    if (mode === "tram" || mode === "follow") return true;
    return this.orders.some((o) => o.state === "working" || o.state === "question");
  }

  private readonly loop = (now: number): void => {
    this.frame = 0;
    if (this.disposed || !this.awake || this.frozen || isWindowPaused()) {
      this.last = now;
      return;
    }
    const idleForMs = now - this.lastActivityAt;
    const settled = this.ready && this.renderedOnce && idleForMs > IDLE_SETTLE_MS;
    if (settled && (this.still || !this.hasActiveMotion())) {
      this.last = now;
      return;
    }
    const effectiveCap = settled ? Math.min(this.frameCap, IDLE_ACTIVE_FPS) : this.frameCap;
    const elapsed = now - this.last;
    if (elapsed < 1000 / effectiveCap - 1.5) {
      this.frame = requestAnimationFrame(this.loop);
      return;
    }
    this.last = now;
    const dt = Math.min(0.05, elapsed / 1000);
    this.time += dt;
    this.frameTimes.push(elapsed);
    if (this.frameTimes.length > 1800) this.frameTimes.shift();
    this.stepScene(dt, now);
    this.renderFrame(dt);
    this.frame = requestAnimationFrame(this.loop);
  };

  private stepForBatch(time: number): void {
    for (const ws of this.workshops) {
      ws.update({ time, dt: 0.016, still: false, activity: 0.85, orders: [], routings: [] });
    }
  }

  private stepScene(dt: number, now: number): void {
    const simTime = this.frozen ? FROZEN_HERO_TIME : this.time;
    const isStill = this.still || this.frozen;
    this.tram?.update(dt, isStill);
    this.cameraRig?.update(dt, isStill);
    this.chasm?.update(simTime, isStill);
    // Sleds give way to a person on foot; aboard the tram nobody stands on the rails.
    this.orderFlow?.setPerson(this.getCameraMode() === "walk" ? this.player.position : null);
    this.orderFlow?.update(simTime, isStill);
    this.sparks?.update(simTime);
    this.particles?.update(simTime);

    const activityMap = aggregateWorkshopActivity(this.orders);
    const byId = new Map(this.orders.map((o) => [o.session_id, o]));
    for (const ws of this.workshops) {
      const matched = this.matchWorkshopOrders(ws.id, byId);
      ws.update({
        time: simTime, dt: dt * this.rate, still: isStill,
        activity: Math.max(0.25, activityMap[ws.id].intensity),
        orders: matched.orders, routings: matched.routings,
      });
    }
    this.staticBatch?.syncDynamic();
    if (!this.frozen) {
      this.placeLights(now, false);
      this.emitHud(false);
    }
  }

  private renderFrame(dt: number): void {
    this.renderer.info.reset();
    if (this.composer) this.composer.render(dt);
    else this.renderer.render(this.scene, this.camera);
    this.renderedOnce = true;
  }

  private placeLights(now: number, force: boolean): void {
    if (!force && now - this.lightsAt < 250) return;
    this.lightsAt = now;
    const eye = this.camera.position;
    const nearest = [...this.lampSpots].sort((a, b) => a.distanceToSquared(eye) - b.distanceToSquared(eye));
    this.lights.forEach((light, i) => {
      const spot = nearest[i];
      if (!spot) { light.intensity = 0; return; }
      light.position.copy(spot);
      light.intensity = 12;
    });
  }

  private emitHud(force: boolean): void {
    const now = performance.now();
    if (!force && now - this.hudAt < 180) return;
    this.hudAt = now;
    const activity = aggregateWorkshopActivity(this.orders);
    const activeWorkshops = WORKSHOP_IDS.filter((id) => activity[id].orders.length > 0);
    const mode = this.getCameraMode();
    if (this.cameraRig && mode === "walk") this.activeWorkshop = this.cameraRig.whereabouts();
    const tramState = this.tram
      ? {
          atStop: this.tram.atStop(), next: this.tram.nextStop(), down: this.tram.headingDown(),
          leavesIn: this.tram.leavesIn() === null ? null : Math.ceil(this.tram.leavesIn() as number),
        }
      : { atStop: null, next: 0, down: false, leavesIn: null };
    const state: HudState = {
      aboard: mode === "tram", view: this.player.view, cameraMode: mode,
      activeWorkshop: this.activeWorkshop, activeWorkshops, soundEnabled: this.sound.enabled,
      ready: this.ready, stop: tramState.atStop, level: 0, sessionId: this.followed,
      prompts: [], gettingOff: false, tram: tramState, looking: this.cameraRig?.isLooking() ?? false,
    };
    const key = JSON.stringify(state);
    if (key === this.hudKey) return;
    this.hudKey = key;
    this.callbacks.onHud(state);
  }

  // === Playwright Audit & Automated Verification API ===

  auditReady(): boolean { return this.ready && this.renderedOnce; }
  auditNudgeCamera(dYaw: number, dPitch: number): void { this.cameraRig?.auditNudgeCamera(dYaw, dPitch); }
  auditSetFrozen(frozen: boolean): void {
    this.frozen = frozen;
    this.last = performance.now();
    if (frozen) {
      this.stopLoop();
      this.time = FROZEN_HERO_TIME;
    } else {
      if (this.pendingOrderBind) this.bindOrdersToScene();
      this.bumpActivity();
    }
    this.stepScene(0, this.last);
  }
  auditSetAngle(presetId: string): boolean {
    if (!this.cameraRig) return false;
    const ok = this.cameraRig.auditSetAngle(presetId);
    if (ok) {
      const now = performance.now();
      this.stepScene(0, now);
      this.placeLights(now, true);
    }
    return ok;
  }
  auditRenderNow(): void { this.stepScene(0, performance.now()); this.renderFrame(0); }

  auditCoplanarCollisions(): number {
    let collisions = 0;
    const planes = new Map<string, number>();
    this.scene.traverse((obj) => {
      const mesh = obj as Mesh;
      if (!mesh.isMesh || !mesh.visible || mesh.name.startsWith("instanced")) return;
      const mat = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material;
      if (!mat || mat.transparent) return;
      const geo = mesh.geometry;
      if (!geo.boundingBox) geo.computeBoundingBox();
      const bb = geo.boundingBox;
      if (!bb || (bb.max.y - bb.min.y > 0.01 && bb.max.x - bb.min.x > 0.01 && bb.max.z - bb.min.z > 0.01)) return;
      const wp = mesh.getWorldPosition(new Vector3());
      const key = `${Math.round(wp.x * 20)}:${Math.round(wp.y * 200)}:${Math.round(wp.z * 20)}`;
      const seen = planes.get(key) ?? 0;
      if (seen > 0) collisions += 1;
      planes.set(key, seen + 1);
    });
    return collisions;
  }

  auditWalkCheck(): boolean {
    this.setCameraMode("walk");
    const footing = this.walk.groundBelow(0, 3.0, 15.2, 6.0);
    return footing ? this.walk.step(0, footing.y, 15.2, 0.8, 15.2, footing.patch) !== null : false;
  }

  /** For checks: whether each workshop can be reached on foot from the start, past every machine. */
  auditReach(): Record<string, boolean> {
    if (!this.collision) return {};
    const start = arrivalSpot("w10");
    const spots = WORKSHOP_IDS.map((id) => arrivalSpot(id));
    const reached = walkableReach(this.walk, this.collision, this.player.position.clone().set(start.x, 0, start.z), spots);
    return Object.fromEntries(WORKSHOP_IDS.map((id, n) => [id, reached[n]]));
  }

  /** For checks: the smallest centre distance between two sleds on the rails this frame. */
  auditSledGap(): number { return this.orderFlow?.auditMinSledGap() ?? Infinity; }

  /** For checks: how many solid samples the collision holds. */
  auditCollisionSamples(): number { return this.collision?.samples ?? 0; }

  auditOpenFirstOrder(): boolean {
    const target = this.orders[0];
    if (!target) return false;
    this.callbacks.onOpen(target.session_id);
    return true;
  }

  perf(reset = false): PerfReport {
    const sorted = [...this.frameTimes].sort((a, b) => a - b);
    const at = (share: number) => sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * share))] ?? 0;
    const sum = sorted.reduce((total, value) => total + value, 0);
    const gl = this.renderer.getContext();
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const report: PerfReport = {
      frames: sorted.length, averageMs: sorted.length ? sum / sorted.length : 0,
      p50Ms: at(0.5), p95Ms: at(0.95), p99Ms: at(0.99), maxMs: sorted[sorted.length - 1] ?? 0,
      drawCalls: this.renderer.info.render.calls, triangles: this.renderer.info.render.triangles,
      pixelRatio: this.renderer.getPixelRatio(), width: this.host.clientWidth, height: this.host.clientHeight,
      renderer: info ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)) : "",
    };
    if (reset) this.frameTimes.length = 0;
    return report;
  }

  describe(): { stop: number; sessionId: string | null; node: string | null; operation: string | null }[] {
    return WORKSHOP_IDS.map((id, index) => {
      const r = this.routings.find((entry) => entry.primaryWorkshop === id) ?? null;
      return { stop: index, sessionId: r?.sessionId ?? null, node: id, operation: r?.deliverableKind ?? null };
    });
  }

  dispose(): void {
    if (this.disposed) return;
    if (!this.discard) remember({ ...recall(), followed: this.followed });
    this.disposed = true;
    this.stopLoop();
    this.unsubscribeWindowActivity();
    window.removeEventListener("keydown", this.keyHandler);
    this.host.removeEventListener("pointerdown", this.pointerActivityHandler);
    this.host.removeEventListener("pointermove", this.pointerActivityHandler);
    this.host.removeEventListener("wheel", this.pointerActivityHandler);
    this.resize?.disconnect();
    this.picker?.dispose();
    this.cameraRig?.dispose();
    this.sound.dispose();
    this.staticBatch?.dispose();
    this.staticBatch = null;
    for (const ws of this.workshops) ws.dispose();
    this.orderFlow?.dispose();
    this.sparks?.dispose();
    this.particles?.dispose();
    this.tram?.dispose();
    this.catwalks?.dispose();
    this.rails?.dispose();
    this.chasm?.dispose();
    this.player.dispose();
    this.kit.dispose();
    this.materials.dispose();
    this.environment.dispose();
    this.composer?.dispose();
    this.renderer.dispose();
    releaseWebglContext(this.renderer.domElement);
    this.renderer.domElement.remove();
  }
}
