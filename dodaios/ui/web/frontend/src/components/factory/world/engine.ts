import {
  ACESFilmicToneMapping,
  HalfFloatType,
  PCFSoftShadowMap,
  PerspectiveCamera,
  Scene,
  SRGBColorSpace,
  Vector2,
  WebGLRenderer,
  WebGLRenderTarget,
} from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { GTAOPass } from "three/examples/jsm/postprocessing/GTAOPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";

import { releaseWebglContext } from "@/hooks/useWebglSurface";

import { recall, remember } from "../data/memory";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";
import type { FactoryOrder } from "../data/orders";
import type { Say } from "../line/plateArt";
import { CollisionWorld, type SpatialAuditReport } from "../physics/collisionWorld";
import { buildDirectorAvatar, type DirectorAvatarHandle } from "../render/avatar";
import { buildGigafactoryHall, type GigafactoryHall } from "../render/hallBuilder";
import { buildBayMachines, buildOverheadCrane, type BayMachineHandles, type HallCraneHandle } from "../render/machinesBuilder";
import { createFactoryPbrMaterials, type FactoryPbrMaterials } from "../render/pbrMaterials";
import { buildRobotFleet, type RobotFleetHandle } from "../render/robotsBuilder";
import { installStudioLighting, type StudioLightingRig } from "../render/studioEnv";
import { FactoryWorkpieceRenderer } from "../render/tokenSlabs";
import { FactoryVfxSystem } from "../render/vfx";
import { FactorySimulation } from "../sim/factorySim";
import { BAY_COUNT, BAY_ZS, LINE_X, SUBAGENT_BAY_COUNT } from "../sim/hallLayout";
import type { LiveFactoryEvent, StationId, Vec3 } from "../sim/types";
import { FactoryCameraRig, type CameraMode } from "./cameraRig";
import { FactoryPicker, type PickHit } from "./picking";
import { FactorySoundscape } from "./soundscape";

/**
 * Dodaios Precision Gigafactory 3D Engine.
 *
 * Wires the pure deterministic 60 Hz `FactorySimulation` and exact solid
 * `CollisionWorld` into a real-time soft-shadowed PBR WebGL2/ACES rendering
 * pipeline with GTAO ambient occlusion, selective bloom, physics sparks,
 * articulated 6-axis IK robots, live printed 3D code slabs, and 4 camera modes.
 */

export type Quality = "high" | "balanced" | "reduced";
export type ViewMode = "first" | "third";

interface QualitySpec {
  readonly pixelRatio: number;
  readonly shadowMap: 0 | 1024 | 2048;
  readonly gtao: boolean;
  readonly bloom: boolean;
  readonly workLights: number;
  readonly texSize: 256 | 512;
  readonly detail: 0 | 1 | 2;
  readonly antialias: boolean;
}

export const QUALITY: Record<Quality, QualitySpec> = {
  high: { pixelRatio: 1.5, shadowMap: 2048, gtao: true, bloom: true, workLights: 6, texSize: 512, detail: 2, antialias: true },
  balanced: { pixelRatio: 1.25, shadowMap: 1024, gtao: false, bloom: true, workLights: 4, texSize: 512, detail: 1, antialias: true },
  reduced: { pixelRatio: 1.0, shadowMap: 0, gtao: false, bloom: false, workLights: 2, texSize: 256, detail: 0, antialias: false },
};

export type PromptAction = "board" | "alight" | "alightNext" | "rideOn" | "call" | "open" | "talk" | "replay";
export interface Prompt { action: PromptAction; key: "E" | "R" | "F"; stop?: number; sessionId?: string }

export interface HudState {
  aboard: boolean;
  view: ViewMode;
  cameraMode: CameraMode;
  activeStation: StationId;
  activeBay: number;
  tokensPrinted: number;
  timeScale: number;
  paused: boolean;
  soundEnabled: boolean;
  ready: boolean;
  stop: number | null;
  level: 0 | 1 | 2;
  sessionId: string | null;
  prompts: Prompt[];
  gettingOff: boolean;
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

export interface EngineOptions {
  quality: Quality;
  say: Say;
  still: boolean;
  callbacks: EngineCallbacks;
}

export interface PerfReport {
  frames: number;
  averageMs: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  drawCalls: number;
  triangles: number;
  pixelRatio: number;
  width: number;
  height: number;
  renderer: string;
}

const MAX_FPS = 60;
const CAMERA_CYCLE: readonly CameraMode[] = ["walk", "overview", "follow", "tram"];

export class FactoryEngine {
  private readonly renderer: WebGLRenderer;
  private readonly composer: EffectComposer | null;
  private readonly gtaoPass: GTAOPass | null;
  private readonly bloomPass: UnrealBloomPass | null;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(50, 1, 0.2, 160);
  private readonly lighting: StudioLightingRig;
  private readonly materials: FactoryPbrMaterials;
  private readonly collision = new CollisionWorld();
  private readonly sim = new FactorySimulation();
  private readonly hall: GigafactoryHall;
  private readonly bayMachines: BayMachineHandles[] = [];
  private readonly crane: HallCraneHandle;
  private readonly robots: RobotFleetHandle;
  private readonly workpieces: FactoryWorkpieceRenderer;
  private readonly avatar: DirectorAvatarHandle;
  private readonly vfx: FactoryVfxSystem;
  private readonly cameraRig: FactoryCameraRig;
  private readonly picker: FactoryPicker;
  private readonly sound = new FactorySoundscape();
  private readonly spec: QualitySpec;
  private readonly callbacks: EngineCallbacks;
  private readonly resize: ResizeObserver | null = null;
  private readonly frameTimes: number[] = [];
  private readonly keyHandler: (e: KeyboardEvent) => void;

  private followed: string | null;
  private activeStation: StationId = "printer";
  private activeBay = 0;
  private frame = 0;
  private last = 0;
  private time = 0;
  private awake = true;
  private readonly unsubscribeWindowActivity: () => void;
  private lastActivityAt = performance.now();
  private readonly noteActivity = () => { this.lastActivityAt = performance.now(); };
  private disposed = false;
  private still: boolean;
  private inputEnabled = true;
  private hudKey = "";
  private hudAt = 0;
  private discard = false;
  private prevTokensPrinted = 0;
  private prevQuestions = 0;
  private renderedOnce = false;
  frameCap = MAX_FPS;

  constructor(private readonly host: HTMLElement, options: EngineOptions) {
    this.spec = QUALITY[options.quality];
    this.callbacks = options.callbacks;
    this.still = options.still;

    this.renderer = new WebGLRenderer({ antialias: this.spec.antialias, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.spec.pixelRatio, 1.5));
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.04;
    this.renderer.shadowMap.enabled = this.spec.shadowMap > 0;
    this.renderer.shadowMap.type = PCFSoftShadowMap;
    this.renderer.info.autoReset = false;
    Object.assign(this.renderer.domElement.style, { display: "block", width: "100%", height: "100%" });
    host.appendChild(this.renderer.domElement);

    this.lighting = installStudioLighting(this.scene, this.renderer, this.spec.shadowMap);
    this.materials = createFactoryPbrMaterials(this.spec.texSize);

    // Build architectural hall, 3 CAD-aligned production bays, crane, robots, code slabs & avatar
    this.hall = buildGigafactoryHall(this.materials, this.spec.detail);
    this.scene.add(this.hall.group);

    for (let bay = 0; bay < BAY_COUNT; bay += 1) {
      const m = buildBayMachines(bay, this.materials);
      this.bayMachines.push(m);
      this.scene.add(m.group);
    }

    this.crane = buildOverheadCrane(this.materials);
    this.robots = buildRobotFleet(this.materials);
    this.workpieces = new FactoryWorkpieceRenderer(this.materials);
    this.avatar = buildDirectorAvatar(this.materials);
    this.vfx = new FactoryVfxSystem(this.spec.workLights);
    this.scene.add(
      this.crane.group,
      this.robots.group,
      this.workpieces.group,
      this.avatar.root,
      this.vfx.group,
    );

    // Post-processing pipeline (MSAA HalfFloat target + GTAO on High + selective HDR Bloom + ACES)
    if (this.spec.bloom || this.spec.gtao) {
      const size = this.renderer.getDrawingBufferSize(new Vector2());
      const w = Math.max(1, size.x);
      const h = Math.max(1, size.y);
      const target = new WebGLRenderTarget(w, h, {
        type: HalfFloatType,
        samples: this.spec.antialias ? 4 : 0,
      });
      this.composer = new EffectComposer(this.renderer, target);
      this.composer.addPass(new RenderPass(this.scene, this.camera));

      if (this.spec.gtao) {
        const gtao = new GTAOPass(this.scene, this.camera, w, h);
        gtao.output = GTAOPass.OUTPUT.Default;
        gtao.updateGtaoMaterial({ radius: 0.42, distanceExponent: 1.5, thickness: 1.2, samples: 12, scale: 1.0 });
        this.gtaoPass = gtao;
        this.composer.addPass(gtao);
      } else {
        this.gtaoPass = null;
      }

      if (this.spec.bloom) {
        this.bloomPass = new UnrealBloomPass(
          new Vector2(Math.max(1, Math.floor(w / 2)), Math.max(1, Math.floor(h / 2))),
          0.14,
          0.28,
          1.65,
        );
        this.composer.addPass(this.bloomPass);
      } else {
        this.bloomPass = null;
      }
      this.composer.addPass(new OutputPass());
    } else {
      this.composer = null;
      this.gtaoPass = null;
      this.bloomPass = null;
    }

    this.cameraRig = new FactoryCameraRig({
      camera: this.camera,
      host: this.host,
      canvas: this.renderer.domElement,
      collision: this.collision,
      initialMode: "walk",
      onModeChange: () => this.emitHud(true),
    });

    this.picker = new FactoryPicker({
      canvas: this.renderer.domElement,
      camera: this.camera,
      onPick: (hit) => this.handlePick(hit),
    });
    this.refreshPickTargets();

    this.followed = recall().followed;
    this.keyHandler = (e: KeyboardEvent) => this.onKeyDown(e);
    window.addEventListener("keydown", this.keyHandler);
    if (typeof ResizeObserver !== "undefined") {
      this.resize = new ResizeObserver(() => this.fit());
      this.resize.observe(host);
    }

    this.fit();
    this.stepAll(0.016);
    this.emitHud(true);
    this.unsubscribeWindowActivity = subscribeWindowActivity(() => this.syncLoop());
    host.addEventListener("pointermove", this.noteActivity);
    host.addEventListener("pointerdown", this.noteActivity);
    host.addEventListener("wheel", this.noteActivity);
    window.addEventListener("keydown", this.noteActivity);
    this.syncLoop();
  }

  // -------------------------------------------------------------- public API

  setOrders(orders: FactoryOrder[]): void {
    this.sim.setOrders(orders);
    if (!this.followed && orders[0]) this.followed = orders[0].session_id;
    const questions = orders.filter((o) => o.question !== null).length;
    if (questions > this.prevQuestions) this.sound.playApprovalPulse();
    this.prevQuestions = questions;
    this.emitHud(true);
  }

  ingestLiveEvent(event: LiveFactoryEvent): void {
    this.sim.ingestLiveEvent(event);
  }

  setAwake(awake: boolean): void {
    this.awake = awake;
    this.syncLoop();
  }

  private syncLoop(): void {
    if (this.disposed || !this.awake || isWindowPaused()) {
      cancelAnimationFrame(this.frame);
      this.frame = 0;
    } else if (!this.frame) {
      this.last = performance.now();
      this.noteActivity();
      this.frame = requestAnimationFrame(this.loop);
    }
  }

  setStill(still: boolean): void {
    this.still = still;
    if (still && this.sound.enabled) this.sound.setEnabled(false);
  }

  setSay(_say: Say): void {
    // Diegetic console badges use universal engineering tokens; HUD strings update reactively.
  }

  setInputEnabled(enabled: boolean): void {
    this.inputEnabled = enabled;
    this.cameraRig.setEnabled(enabled);
    this.picker.setEnabled(enabled);
  }

  followedId(): string | null { return this.followed; }
  getCameraMode(): CameraMode { return this.cameraRig.getMode(); }
  isSoundEnabled(): boolean { return this.sound.enabled; }
  abandon(): void { this.discard = true; }

  setFollowed(sessionId: string | null): void {
    this.followed = sessionId;
    if (sessionId) {
      const bay = this.sim.getBayOfSession(sessionId);
      if (bay !== null) this.activeBay = bay;
    }
    this.emitHud(true);
  }

  setCameraMode(mode: CameraMode): void {
    this.cameraRig.setMode(mode);
    this.emitHud(true);
  }

  focusStation(station: StationId, bayIndex = this.activeBay): void {
    this.activeStation = station;
    this.activeBay = Math.max(0, Math.min(BAY_COUNT - 1, bayIndex));
    this.cameraRig.focusStation(this.activeBay, station);
    this.emitHud(true);
  }

  setTimeScale(scale: number): void {
    this.sim.setTimeScale(scale);
    this.emitHud(true);
  }

  togglePause(): void {
    const snap = this.sim.snapshot();
    this.sim.setPaused(!snap.paused);
    this.emitHud(true);
  }

  setSoundEnabled(on: boolean): void {
    this.sound.setEnabled(on && !this.still);
    this.emitHud(true);
  }

  stopOf(sessionId: string): number | null {
    return this.sim.getBayOfSession(sessionId);
  }

  callTram(stop: number): void {
    this.focusStation("printer", stop);
  }

  replay(sessionId: string): void {
    if (this.sim.replayOrder(sessionId)) {
      const bay = this.sim.getBayOfSession(sessionId);
      if (bay !== null) this.focusStation("printer", bay);
    }
  }

  // ------------------------------------------------ visual & spatial audit API

  auditReady(): boolean { return this.renderedOnce; }
  auditSpatialReport(): SpatialAuditReport { return this.collision.auditSpatialIntegrity(); }
  auditSetPreset(presetId: string): boolean {
    const ok = this.cameraRig.setAuditPreset(presetId);
    if (ok) {
      this.stepAll(0);
      this.renderFrame(0);
    }
    return ok;
  }
  auditStepSeconds(seconds: number): void {
    const steps = Math.max(1, Math.round(seconds * 30));
    for (let i = 0; i < steps; i += 1) this.stepAll(1 / 30);
    this.renderFrame(0);
  }

  perf(reset = false): PerfReport {
    const sorted = [...this.frameTimes].sort((a, b) => a - b);
    const at = (share: number) => sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * share))] ?? 0;
    const sum = sorted.reduce((acc, v) => acc + v, 0);
    const gl = this.renderer.getContext();
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const report: PerfReport = {
      frames: sorted.length,
      averageMs: sorted.length ? sum / sorted.length : 0,
      p50Ms: at(0.5),
      p95Ms: at(0.95),
      p99Ms: at(0.99),
      maxMs: sorted[sorted.length - 1] ?? 0,
      drawCalls: this.renderer.info.render.calls,
      triangles: this.renderer.info.render.triangles,
      pixelRatio: this.renderer.getPixelRatio(),
      width: this.host.clientWidth,
      height: this.host.clientHeight,
      renderer: info ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)) : "",
    };
    if (reset) this.frameTimes.length = 0;
    return report;
  }

  // --------------------------------------------------------------- internals

  private handlePick(hit: PickHit): void {
    if (hit.kind === "approval" && hit.sessionId) {
      if (this.callbacks.onAnswer) this.callbacks.onAnswer(hit.sessionId);
      else this.callbacks.onHandheld();
      return;
    }
    if (hit.kind === "order" && hit.sessionId) {
      this.setFollowed(hit.sessionId);
      this.callbacks.onOpen(hit.sessionId);
      return;
    }
    if (hit.station) {
      this.focusStation(hit.station, hit.bayIndex ?? this.activeBay);
    }
  }

  private onKeyDown(e: KeyboardEvent): void {
    if (!this.inputEnabled || this.disposed) return;
    const el = e.target as HTMLElement | null;
    if (el && typeof el.closest === "function" && el.closest("input, textarea, select, [contenteditable]")) return;
    if (e.code === "Tab") {
      e.preventDefault();
      this.callbacks.onHandheld();
      return;
    }
    if (e.code === "KeyV" && !e.repeat) {
      e.preventDefault();
      const idx = CAMERA_CYCLE.indexOf(this.cameraRig.getMode());
      this.setCameraMode(CAMERA_CYCLE[(idx + 1) % CAMERA_CYCLE.length]);
      return;
    }
    if (e.code === "KeyP" && !e.repeat) {
      e.preventDefault();
      this.togglePause();
      return;
    }
    if (e.code === "KeyM" && !e.repeat) {
      this.setSoundEnabled(!this.sound.enabled);
    }
  }

  private refreshPickTargets(): void {
    const roots = [
      ...this.bayMachines.flatMap((m) => m.pickables),
      ...this.robots.pickables,
      ...this.workpieces.getPickables(),
    ];
    this.picker.setTargets(roots);
  }

  private fit(): void {
    const w = Math.max(1, this.host.clientWidth);
    const h = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(w, h, false);
    this.composer?.setSize(w, h);
    this.gtaoPass?.setSize(w, h);
    if (this.bloomPass) {
      const buf = this.renderer.getDrawingBufferSize(new Vector2());
      this.bloomPass.setSize(Math.max(1, Math.floor(buf.x / 2)), Math.max(1, Math.floor(buf.y / 2)));
    }
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  private readonly loop = (now: number): void => {
    this.frame = 0;
    if (this.disposed || !this.awake || isWindowPaused()) return;
    this.frame = requestAnimationFrame(this.loop);
    const elapsed = now - this.last;
    const cap = now - this.lastActivityAt > 3000 ? Math.min(this.frameCap, 20) : this.frameCap;
    if (elapsed < 1000 / cap - 1.5) return;
    this.last = now;
    const dt = Math.min(0.05, elapsed / 1000);
    this.frameTimes.push(elapsed);
    if (this.frameTimes.length > 1800) this.frameTimes.shift();

    this.stepAll(dt);
    this.renderFrame(dt);
  };

  private stepAll(dt: number): void {
    this.time += dt;

    // 1. Feed player position into sim (so AGVs yield!) & dynamic robot obstacles into collision
    const p = this.cameraRig.getPlayerPosition();
    this.sim.setPlayerPosition(p.x, p.y, p.z);
    if (!this.still && dt > 0) this.sim.step(dt);
    this.collision.setDynamicObstacles(this.sim.getDynamicObstacles());

    const snap = this.sim.snapshot();

    // 2. Sync follow-target (tracks newest live token slab or active assembly chassis!)
    const followedLine =
      snap.lines.find((l) => l.sessionId === this.followed) ??
      snap.lines.find((l) => l.sessionId !== null) ??
      null;
    let followTarget: Vec3 | null = null;
    if (followedLine) {
      const leadSlab = followedLine.activeSlabs.find((s) => s.stage === "picked") ?? followedLine.activeSlabs[0];
      const movingCh = followedLine.chassis.find((c) => c.stage !== "assembly");
      followTarget = leadSlab?.pos ?? movingCh?.pos ?? { x: LINE_X.printerCenter + 3, y: 1.1, z: BAY_ZS[followedLine.bayIndex] };
    }

    // 3. Step camera rig & sync articulated third-person Director Avatar
    this.cameraRig.update(dt, this.still, followTarget);
    const dir = this.cameraRig.getDirectorState();
    this.avatar.root.visible = dir.showAvatar;
    if (dir.showAvatar) {
      this.avatar.update(dir.x, dir.y, dir.z, dir.yaw, dir.stride, dir.moving01, dir.grounded, this.still);
    }

    // 4. Sync Hall Sub-Agent Doors, Bay Machines, Crane, Articulated Robots, and 3D Code Slabs
    for (let slot = 0; slot < SUBAGENT_BAY_COUNT; slot += 1) {
      const sub = snap.subAgents.find((s) => s.baySlot === slot);
      this.hall.setSubAgentDoor(slot, sub?.doorOpen ?? 0);
    }
    for (let i = 0; i < BAY_COUNT; i += 1) {
      this.bayMachines[i].update(snap.lines[i], snap.time);
    }
    this.crane.update(snap.crane);
    this.robots.sync(snap.lines, snap.subAgents, snap.time);
    this.workpieces.sync(snap.lines, snap.time);

    // 5. Emit real physics welding & laser sparks + position dynamic station PointLights
    const dynamicLights: { pos: Vec3; color: string; intensity: number; distance: number }[] = [];
    for (const line of snap.lines) {
      const z0 = BAY_ZS[line.bayIndex];
      if (line.arm.welding) {
        if (!this.still) this.vfx.emitBurst(line.arm.target, 3, false);
        dynamicLights.push({ pos: { x: line.arm.target.x, y: line.arm.target.y + 0.2, z: line.arm.target.z }, color: "#ff9d3b", intensity: 7.5, distance: 7.5 });
      }
      if (line.printer.laserActive && line.sessionId) {
        const lx = LINE_X.printerCenter + line.printer.x;
        const lz = z0 + line.printer.z;
        if (!this.still && Math.sin(this.time * 40 + line.bayIndex) > 0.4) {
          this.vfx.emitBurst({ x: lx, y: 1.08, z: lz }, 2, true);
        }
        dynamicLights.push({ pos: { x: lx, y: 1.35, z: lz }, color: "#22d3ee", intensity: 5.5, distance: 7.0 });
      }
      if (line.delivered) {
        dynamicLights.push({ pos: { x: LINE_X.showcaseCenter, y: 2.8, z: z0 }, color: "#38bdf8", intensity: 4.2, distance: 8.0 });
      }
    }
    this.vfx.setDynamicLights(dynamicLights);
    this.vfx.update(dt, this.still);

    // Subtle token-print audio feedback when sound is enabled
    if (snap.totalTokensPrinted > this.prevTokensPrinted) {
      this.prevTokensPrinted = snap.totalTokensPrinted;
      this.sound.playForgePour();
    }

    this.refreshPickTargets();
    this.emitHud(false);
  }

  private renderFrame(dt: number): void {
    this.renderer.info.reset();
    if (this.composer) this.composer.render(dt);
    else this.renderer.render(this.scene, this.camera);
    this.renderedOnce = true;
  }

  private emitHud(force: boolean): void {
    const now = performance.now();
    if (!force && now - this.hudAt < 180) return;
    this.hudAt = now;
    const snap = this.sim.snapshot();
    const dir = this.cameraRig.getDirectorState();
    const state: HudState = {
      aboard: this.cameraRig.getMode() === "tram",
      view: dir.showAvatar ? "third" : "first",
      cameraMode: this.cameraRig.getMode(),
      activeStation: this.activeStation,
      activeBay: this.activeBay,
      tokensPrinted: snap.totalTokensPrinted,
      timeScale: snap.timeScale,
      paused: snap.paused,
      soundEnabled: this.sound.enabled,
      ready: true,
      stop: this.activeBay,
      level: 0,
      sessionId: this.followed,
      prompts: [],
      gettingOff: false,
      tram: { atStop: this.activeBay, next: (this.activeBay + 1) % BAY_COUNT, down: false, leavesIn: null },
      looking: false,
    };
    const key = JSON.stringify(state);
    if (key === this.hudKey) return;
    this.hudKey = key;
    this.callbacks.onHud(state);
  }

  dispose(): void {
    if (this.disposed) return;
    if (!this.discard) remember({ ...recall(), followed: this.followed });
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.unsubscribeWindowActivity();
    this.host.removeEventListener("pointermove", this.noteActivity);
    this.host.removeEventListener("pointerdown", this.noteActivity);
    this.host.removeEventListener("wheel", this.noteActivity);
    window.removeEventListener("keydown", this.noteActivity);
    window.removeEventListener("keydown", this.keyHandler);
    this.resize?.disconnect();
    this.picker.dispose();
    this.cameraRig.dispose();
    this.sound.dispose();
    this.vfx.dispose();
    this.avatar.dispose();
    this.workpieces.dispose();
    this.robots.dispose();
    this.crane.dispose();
    for (const m of this.bayMachines) m.dispose();
    this.hall.dispose();
    this.materials.dispose();
    this.lighting.dispose();
    this.composer?.dispose();
    this.renderer.dispose();
    releaseWebglContext(this.renderer.domElement);
    this.renderer.domElement.remove();
  }
}
