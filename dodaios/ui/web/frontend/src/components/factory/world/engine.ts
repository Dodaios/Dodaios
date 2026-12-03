import {
  ACESFilmicToneMapping, AmbientLight, BackSide, BufferAttribute, Color, DirectionalLight, FogExp2, HalfFloatType, HemisphereLight, Mesh, MeshBasicMaterial, PerspectiveCamera,
  PMREMGenerator, PointLight, Scene, SphereGeometry, SRGBColorSpace, Vector2, Vector3, WebGLRenderer, WebGLRenderTarget, type Texture,
} from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";

import { releaseWebglContext } from "@/hooks/useWebglSurface";

import { assignLines } from "../data/assign";
import { recall, remember } from "../data/memory";
import { evidenceOf, type FactoryOrder } from "../data/orders";
import { LEVEL_1, LEVEL_2, NODE_X } from "../line/geometry";
import { ProductionLine } from "../line/line";
import type { Say } from "../line/plateArt";
import { buildCavern, type Cavern } from "./cavern";
import { Controls } from "./controls";
import { lineFrame, planShaft, stopFrame, PLAZA_INSET, type ShaftPlan } from "./layout";
import { createMaterials, type FactoryMaterials } from "./materials";
import { Player, type ViewMode } from "./player";
import { buildTram, type Tram } from "./tram";
import { Walk, toWorld, type Frame } from "./walk";

/**
 * The Factory's world: one renderer, one loop, and everything in the shaft.
 *
 * React mounts it into a host element and hands it the orders; the engine
 * owns the scene, the person, the tram and the lines, and tells React only
 * what the heads-up display needs (where the person is, what they can do).
 */

export type Quality = "high" | "balanced" | "reduced";

interface QualitySpec {
  lines: number;
  pixelRatio: number;
  bloom: boolean;
  lights: number;
  textures: number;
  detail: 0 | 1 | 2;
  antialias: boolean;
}

export const QUALITY: Record<Quality, QualitySpec> = {
  high: { lines: 6, pixelRatio: 1.5, bloom: true, lights: 10, textures: 512, detail: 2, antialias: true },
  balanced: { lines: 4, pixelRatio: 1.25, bloom: true, lights: 6, textures: 512, detail: 1, antialias: true },
  reduced: { lines: 2, pixelRatio: 1, bloom: false, lights: 3, textures: 256, detail: 0, antialias: false },
};

export type PromptAction = "board" | "alight" | "alightNext" | "rideOn" | "call" | "open" | "talk" | "replay";

export interface Prompt {
  action: PromptAction;
  key: "E" | "R" | "F";
  /** The stop or thread the action is about. */
  stop?: number;
  sessionId?: string;
}

export interface HudState {
  aboard: boolean;
  view: ViewMode;
  /** The stop whose platform or line the person is on, or null on the tram between stops. */
  stop: number | null;
  /** The level of the line: 0 platform and first machines, 1 inspection, 2 bench. */
  level: 0 | 1 | 2;
  /** The thread of the line the person is at. */
  sessionId: string | null;
  prompts: Prompt[];
  /** On the tram, the person asked to get off: it happens at the next stop. */
  gettingOff: boolean;
  tram: { atStop: number | null; next: number; down: boolean; leavesIn: number | null };
  /** The pointer is captured for looking around. */
  looking: boolean;
  /** Optional 6-district campus telemetry for Agent Factory 2.0. */
  campus?: {
    preset: string;
    mood: "day" | "night";
    activeDistrict: "spire" | "studio" | "foundry" | "swarm" | "arena" | "dock" | null;
    hoveredLabel: string | null;
    districtCounts: Record<"spire" | "studio" | "foundry" | "swarm" | "arena" | "dock", number>;
    activeOrders: number;
    waitingApprovals: number;
  };
}

export interface EngineCallbacks {
  onHud: (state: HudState) => void;
  onOpen: (sessionId: string) => void;
  onTalk: (sessionId: string) => void;
  onHandheld: () => void;
}

export interface EngineOptions {
  quality: Quality;
  say: Say;
  /** Reduced motion: no staged swaying, no head bob, the tram starts at the first stop. */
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

const FOG = 0x180906;
/** Frames are drawn no faster than this: a shell without vertical sync would otherwise draw hundreds a second. */
const MAX_FPS = 60;

/** What the metal reflects: a dark cavern with a hot floor and a few lamps. */
function buildEnvironment(renderer: WebGLRenderer): Texture {
  const scene = new Scene();
  const shell = new Mesh(new SphereGeometry(50, 24, 16), new MeshBasicMaterial({ side: BackSide, vertexColors: true }));
  const position = shell.geometry.getAttribute("position");
  const colours = new Float32Array(position.count * 3);
  const top = new Color(0.02, 0.012, 0.01);
  const middle = new Color(0.16, 0.06, 0.03);
  const bottom = new Color(1.1, 0.36, 0.1);
  const colour = new Color();
  for (let index = 0; index < position.count; index += 1) {
    const height = position.getY(index) / 50;
    if (height > 0) colour.copy(middle).lerp(top, Math.min(1, height * 1.6));
    else colour.copy(middle).lerp(bottom, Math.min(1, -height * 1.25) ** 1.6);
    colours.set([colour.r, colour.g, colour.b], index * 3);
  }
  shell.geometry.setAttribute("color", new BufferAttribute(colours, 3));
  scene.add(shell);
  for (const [x, y, z] of [[20, 14, 8], [-16, 18, -20], [4, 22, 24]] as const) {
    const lamp = new Mesh(new SphereGeometry(2.4, 8, 6), new MeshBasicMaterial({ color: new Color(2.6, 1.8, 1) }));
    lamp.position.set(x, y, z);
    scene.add(lamp);
  }
  const generator = new PMREMGenerator(renderer);
  const target = generator.fromScene(scene, 0.04);
  generator.dispose();
  scene.traverse((node) => {
    const mesh = node as Mesh;
    if (mesh.geometry) mesh.geometry.dispose();
    if (mesh.material) (mesh.material as MeshBasicMaterial).dispose();
  });
  return target.texture;
}

export class FactoryEngine {
  private readonly renderer: WebGLRenderer;
  private readonly composer: EffectComposer | null;
  private readonly scene = new Scene();
  private readonly camera = new PerspectiveCamera(66, 1, 0.08, 900);
  private readonly materials: FactoryMaterials;
  private readonly environment: Texture;
  private readonly walk = new Walk();
  private readonly plan: ShaftPlan;
  private readonly lines: ProductionLine[] = [];
  private readonly stops: Frame[] = [];
  private readonly cavern: Cavern;
  private readonly tram: Tram;
  private readonly player: Player;
  private readonly controls: Controls;
  private readonly lights: PointLight[] = [];
  private readonly lampSpots: Vector3[] = [];
  private readonly spec: QualitySpec;
  private readonly callbacks: EngineCallbacks;
  private readonly resize: ResizeObserver | null = null;
  private readonly marker: HTMLDivElement;
  private readonly frameTimes: number[] = [];
  private readonly scratch = new Vector3();
  private readonly projected = new Vector3();
  private orders: FactoryOrder[] = [];
  private assignment: (string | null)[];
  private followed: string | null;
  private readonly shown: Set<string>;
  private frame = 0;
  private last = 0;
  private time = 0;
  private awake = true;
  private disposed = false;
  private still: boolean;
  private hudKey = "";
  private hudAt = 0;
  private lightsAt = 0;
  private savedAt = 0;
  private prompts: Prompt[] = [];
  /** On the tram: the person asked to get off at the next stop. */
  private gettingOff = false;
  /** On the tram: the walking keys were let go since boarding, so a held key is no request to get off. */
  private keysFree = false;
  private bound = false;
  private discard = false;
  /** How fast the lines run; above 1 only for checks that cannot wait out a full run. */
  rate = 1;
  /** Frames per second at most. Raised only to measure what one frame really costs. */
  frameCap = MAX_FPS;

  constructor(private readonly host: HTMLElement, options: EngineOptions) {
    this.spec = QUALITY[options.quality];
    this.callbacks = options.callbacks;
    this.still = options.still;
    this.renderer = new WebGLRenderer({ antialias: this.spec.antialias, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.spec.pixelRatio));
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.38;
    // Counted per frame by hand: the glow passes would otherwise leave only their own last draw.
    this.renderer.info.autoReset = false;
    this.renderer.domElement.style.display = "block";
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    host.appendChild(this.renderer.domElement);

    this.scene.background = new Color(FOG);
    this.scene.fog = new FogExp2(FOG, 0.0056);
    this.environment = buildEnvironment(this.renderer);
    this.scene.environment = this.environment;
    this.scene.add(new HemisphereLight(0x3a3240, 0xe05d22, 0.92));
    this.scene.add(new AmbientLight(0x443532, 0.28));
    // The furnace lights the shaft from below; a crisp cool fill from above shapes walkways and steel.
    const furnace = new DirectionalLight(0xff7b33, 1.55);
    furnace.position.set(30, -220, 40);
    this.scene.add(furnace);
    const roof = new DirectionalLight(0x9db8dc, 0.72);
    roof.position.set(-40, 200, -30);
    this.scene.add(roof);

    this.materials = createMaterials(this.spec.textures);
    this.plan = planShaft(this.spec.lines);
    const memory = recall();
    this.assignment = Array.from({ length: this.plan.lines }, (_, index) => memory.lines[index] ?? null);
    this.followed = memory.followed;
    this.shown = new Set(memory.shown);

    const lineFrames: Frame[] = [];
    for (let index = 0; index < this.plan.lines; index += 1) {
      const stop = stopFrame(this.plan, index);
      const frame = lineFrame(this.plan, index);
      this.stops.push(stop);
      lineFrames.push(frame);
      const line = new ProductionLine(index, frame, stop, this.materials, this.walk, options.say);
      this.lines.push(line);
      this.scene.add(line.group, line.stopGroup);
      this.lampSpots.push(...line.lamps);
    }
    this.cavern = buildCavern({ materials: this.materials, lineFrames, detail: this.spec.detail });
    this.scene.add(this.cavern.group);
    this.tram = buildTram(this.plan, this.materials);
    this.scene.add(this.tram.group);
    this.player = new Player(this.materials);
    this.scene.add(this.player.figure);

    for (let index = 0; index < this.spec.lights; index += 1) {
      const light = new PointLight(0xffca94, 0, 28, 1.7);
      this.lights.push(light);
      this.scene.add(light);
    }

    if (this.spec.bloom) {
      // The scene is drawn into a multisampled target, so thin railings and grating stay calm in motion.
      const size = this.renderer.getDrawingBufferSize(new Vector2());
      const target = new WebGLRenderTarget(Math.max(1, size.x), Math.max(1, size.y), { type: HalfFloatType, samples: this.spec.antialias ? 4 : 0 });
      this.composer = new EffectComposer(this.renderer, target);
      this.composer.addPass(new RenderPass(this.scene, this.camera));
      this.composer.addPass(new UnrealBloomPass(new Vector2(256, 256), 0.32, 0.45, 1.25));
      this.composer.addPass(new OutputPass());
    } else {
      this.composer = null;
    }

    this.marker = document.createElement("div");
    this.marker.setAttribute("data-testid", "factory-marker");
    this.marker.className = "factory-marker";
    this.marker.style.display = "none";
    host.appendChild(this.marker);

    this.controls = new Controls(host, this.renderer.domElement, {
      interact: () => this.act("E"),
      rideOn: () => this.act("R"),
      replay: () => this.act("F"),
      toggleView: () => { this.player.view = this.player.view === "first" ? "third" : "first"; this.emitHud(true); },
      handheld: () => this.callbacks.onHandheld(),
      lookChanged: () => this.emitHud(true),
    });

    this.startPerson(memory.person, memory.tram);
    if (typeof ResizeObserver !== "undefined") {
      this.resize = new ResizeObserver(() => this.fit());
      this.resize.observe(host);
    }
    this.fit();
    this.last = performance.now();
    this.frame = requestAnimationFrame(this.loop);
  }

  /** Where the person starts: where they left, or in the tram coming out of the portal. */
  private startPerson(saved: ReturnType<typeof recall>["person"], tram: ReturnType<typeof recall>["tram"]): void {
    if (tram) this.tram.restore(tram);
    else if (this.still) this.tram.placeAtStop(0);
    if (saved && !saved.aboard && this.walk.footing(saved.x, saved.y, saved.z)) {
      this.player.place(saved.x, saved.y, saved.z, saved.yaw);
      this.player.pitch = saved.pitch;
      this.player.view = saved.view;
      return;
    }
    this.player.board(this.tram);
    this.tram.setPassenger(true);
    this.keysFree = false;
    if (saved) {
      this.player.view = saved.view;
      this.player.yaw = saved.yaw;
      this.player.pitch = saved.pitch;
      return;
    }
    // A first arrival: look out of the open side, ahead and a little down into the shaft.
    this.player.yaw = this.tram.heading() - Math.PI / 2 - 0.85;
    this.player.pitch = -0.12;
  }

  setAwake(awake: boolean): void {
    this.awake = awake;
    if (awake) this.last = performance.now();
  }

  setStill(still: boolean): void {
    this.still = still;
  }

  setInputEnabled(enabled: boolean): void {
    this.controls.setEnabled(enabled);
  }

  setSay(say: Say): void {
    for (const line of this.lines) line.setSay(say);
  }

  setFollowed(sessionId: string | null): void {
    this.followed = sessionId;
  }

  followedId(): string | null {
    return this.followed;
  }

  /** The stop of a thread's line, for "where is it" on the handheld; null when it has no line. */
  stopOf(sessionId: string): number | null {
    const index = this.assignment.indexOf(sessionId);
    return index < 0 ? null : index;
  }

  callTram(stop: number): void {
    this.tram.callTo(stop);
  }

  replay(sessionId: string): void {
    const index = this.assignment.indexOf(sessionId);
    if (index >= 0) this.lines[index].replay();
  }

  /** New readings of the orders: keep each line's thread, place new ones, drop gone ones. */
  setOrders(orders: FactoryOrder[]): void {
    this.orders = orders;
    const pinned = new Set<number>();
    const here = this.hereStop();
    if (here !== null) pinned.add(here);
    if (this.followed) {
      const followed = this.assignment.indexOf(this.followed);
      if (followed >= 0) pinned.add(followed);
    }
    this.assignment = assignLines(this.assignment, orders, this.lines.length, pinned);
    const byId = new Map(orders.map((order) => [order.session_id, order]));
    const memory = recall();
    const now = Date.now();
    this.lines.forEach((line, index) => {
      const sessionId = this.assignment[index];
      const order = sessionId ? byId.get(sessionId) ?? null : null;
      const evidence = order ? evidenceOf(order) : null;
      const remembered = evidence ? memory.carriers[evidence.orderId] ?? null : null;
      // An order placed moments ago starts at the first machine; an older one is put where its evidence has it.
      const fresh = this.bound && order?.order !== null && order?.order !== undefined && now - order.order.started_ms < 45_000;
      line.bind(order, fresh ? "fresh" : "settle", remembered);
    });
    this.bound = true;
  }

  private hereStop(): number | null {
    const tag = this.player.footing?.tag ?? "";
    const match = /^(?:line|stop):(\d+)/.exec(tag);
    return match ? Number(match[1]) : null;
  }

  private fit(): void {
    const width = Math.max(1, this.host.clientWidth);
    const height = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(width, height, false);
    this.composer?.setSize(width, height);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
  }

  private readonly loop = (now: number): void => {
    if (this.disposed) return;
    this.frame = requestAnimationFrame(this.loop);
    if (!this.awake) {
      this.last = now;
      return;
    }
    const elapsed = now - this.last;
    if (elapsed < 1000 / this.frameCap - 1.5) return;
    this.last = now;
    const dt = Math.min(0.05, elapsed / 1000);
    this.time += dt;
    this.frameTimes.push(elapsed);
    if (this.frameTimes.length > 1800) this.frameTimes.shift();
    this.update(dt, now);
    this.renderer.info.reset();
    if (this.composer) this.composer.render(dt);
    else this.renderer.render(this.scene, this.camera);
  };

  private update(dt: number, now: number): void {
    const input = this.controls.read();
    // On the tram a walking key means "let me off": at once at a stop, else at the next one.
    const walking = input.forward !== 0 || input.strafe !== 0;
    if (this.player.aboard && walking && this.keysFree) this.gettingOff = true;
    if (!walking) this.keysFree = true;
    this.tram.update(dt);
    if (this.player.aboard && this.gettingOff && this.tram.atStop() !== null) this.getOff(this.tram.atStop() ?? 0);
    this.player.update(dt, input, this.walk, this.tram, this.still);
    this.player.applyCamera(this.camera, this.still, (x, y, z) => this.walk.footing(x, y, z, 6)?.y ?? null);
    this.cavern.update(this.time, this.still);

    const feet = this.player.position;
    const wall = Date.now();
    for (const line of this.lines) {
      const local = this.localIn(line.frame, feet);
      const near = Math.abs(local.x - 34) < 70 && Math.abs(local.z) < 40 && Math.abs(local.y - 6) < 22;
      line.update({ dt: dt * this.rate, time: this.time, now: wall, still: this.still, person: near ? { ...local } : null });
    }
    this.findPrompts();
    this.placeLights(now);
    this.placeMarker();
    this.emitHud(false);
    if (!this.discard && now - this.savedAt > 2500) {
      this.savedAt = now;
      this.save();
    }
  }

  private readonly local = { x: 0, y: 0, z: 0 };

  private localIn(frame: Frame, point: Vector3): { x: number; y: number; z: number } {
    const dx = point.x - frame.x;
    const dz = point.z - frame.z;
    const cos = Math.cos(frame.yaw);
    const sin = Math.sin(frame.yaw);
    this.local.x = dx * cos - dz * sin;
    this.local.z = dx * sin + dz * cos;
    this.local.y = point.y - frame.y;
    return this.local;
  }

  /** What the person can do from where they stand. */
  private findPrompts(): void {
    const prompts: Prompt[] = [];
    const docked = this.tram.atStop();
    if (this.player.aboard) {
      if (docked !== null) prompts.push({ action: "alight", key: "E", stop: docked }, { action: "rideOn", key: "R", stop: docked });
      else if (!this.gettingOff) prompts.push({ action: "alightNext", key: "E", stop: this.tram.nextStop() });
      this.prompts = prompts;
      return;
    }
    const feet = this.player.position;
    for (let index = 0; index < this.lines.length; index += 1) {
      const line = this.lines[index];
      const order = line.currentOrder();
      const atStop = this.localIn(this.stops[index], feet);
      if (Math.abs(atStop.y) < 0.8 && atStop.x < -(PLAZA_INSET - 4.2) && Math.abs(atStop.z) < 3.4) {
        prompts.push(docked === index ? { action: "board", key: "E", stop: index } : { action: "call", key: "E", stop: index });
        break;
      }
      const at = this.localIn(line.frame, feet);
      if (Math.abs(at.z) > 9 || at.x < 0 || at.x > 75) continue;
      if (order && line.benchDocked() && Math.abs(at.y - LEVEL_2) < 0.8 && Math.abs(at.x - 60.7) < 2.4) {
        prompts.push({ action: "open", key: "E", sessionId: order.session_id });
      }
      const operator = line.operatorWorld(this.scratch);
      if (order && operator && operator.distanceTo(feet) < 2.8 && !prompts.some((prompt) => prompt.key === "E")) {
        prompts.push({ action: "talk", key: "E", sessionId: order.session_id });
      }
      if (order && Math.abs(at.y) < 0.8 && Math.abs(at.x - (NODE_X.cast + 1.4)) < 2.2) {
        prompts.push({ action: "replay", key: "F", sessionId: order.session_id });
      }
      break;
    }
    this.prompts = prompts;
  }

  /** Step off the tram onto the platform of a stop. */
  private getOff(stop: number): void {
    this.gettingOff = false;
    const at = toWorld(this.stops[stop], -(PLAZA_INSET - 3.4), 0, 0.4);
    this.player.alight(at.x, at.y, at.z);
    this.player.yaw = this.stops[stop].yaw - Math.PI / 2;
    this.player.pitch = 0;
    this.tram.setPassenger(false);
    this.arriveAt(stop);
  }

  /** Do what a key stands for right now. */
  act(key: "E" | "R" | "F"): void {
    const prompt = this.prompts.find((entry) => entry.key === key);
    if (!prompt) return;
    switch (prompt.action) {
      case "alight":
        this.getOff(prompt.stop ?? 0);
        break;
      case "alightNext":
        this.gettingOff = true;
        break;
      case "board":
        this.player.board(this.tram);
        this.tram.setPassenger(true);
        this.keysFree = false;
        break;
      case "rideOn":
        this.tram.rideOn();
        break;
      case "call":
        this.tram.callTo(prompt.stop ?? 0);
        break;
      case "open":
        if (prompt.sessionId) {
          this.controls.release();
          this.callbacks.onOpen(prompt.sessionId);
        }
        break;
      case "talk":
        if (prompt.sessionId) {
          this.controls.release();
          this.callbacks.onTalk(prompt.sessionId);
        }
        break;
      default:
        if (prompt.sessionId) this.replay(prompt.sessionId);
    }
    this.emitHud(true);
  }

  /** Stepping off at a stop: follow its order, and show its recorded run once. */
  private arriveAt(stop: number): void {
    const line = this.lines[stop];
    const order = line.currentOrder();
    const evidence = order ? evidenceOf(order) : null;
    if (!order || !evidence) return;
    this.followed = order.session_id;
    if (this.shown.has(evidence.orderId)) return;
    this.shown.add(evidence.orderId);
    line.replay();
  }

  private placeLights(now: number): void {
    if (now - this.lightsAt < 350) return;
    this.lightsAt = now;
    const eye = this.camera.position;
    const nearest = [...this.lampSpots].sort((a, b) => a.distanceToSquared(eye) - b.distanceToSquared(eye));
    this.lights.forEach((light, index) => {
      const spot = nearest[index];
      if (!spot) {
        light.intensity = 0;
        return;
      }
      light.position.copy(spot);
      light.intensity = 105;
    });
  }

  /** A marker over the followed order's sled, pinned to the screen's edge when it is out of view. */
  private placeMarker(): void {
    const index = this.followed ? this.assignment.indexOf(this.followed) : -1;
    const at = index >= 0 ? this.lines[index].sledWorld(this.scratch) : null;
    if (!at) {
      this.marker.style.display = "none";
      return;
    }
    const distance = at.distanceTo(this.camera.position);
    this.projected.copy(at).project(this.camera);
    const behind = this.projected.z > 1;
    let x = this.projected.x * (behind ? -1 : 1);
    let y = this.projected.y * (behind ? -1 : 1);
    const edge = behind || Math.abs(x) > 0.94 || Math.abs(y) > 0.9;
    if (edge) {
      const scale = 0.92 / Math.max(Math.abs(x), Math.abs(y), 0.001);
      x *= scale;
      y *= scale;
    }
    // Close by, the sled itself is in view: the marker would only cover its plate.
    this.marker.style.display = distance < 7 ? "none" : "block";
    this.marker.style.left = `${(x * 0.5 + 0.5) * 100}%`;
    this.marker.style.top = `${(-y * 0.5 + 0.5) * 100}%`;
    this.marker.dataset.edge = edge ? "1" : "0";
    this.marker.textContent = `${Math.round(distance)} m`;
    const order = this.lines[index].currentOrder();
    if (order) this.marker.style.setProperty("--factory-hue", String(Math.round(this.lines[index].hueOf(order) * 360)));
  }

  private emitHud(force: boolean): void {
    const now = performance.now();
    if (!force && now - this.hudAt < 180) return;
    this.hudAt = now;
    const stop = this.player.aboard ? this.tram.atStop() : this.hereStop();
    const order = stop !== null ? this.lines[stop]?.currentOrder() ?? null : null;
    const height = stop !== null && !this.player.aboard ? this.player.position.y - this.stops[stop].y : 0;
    const level: 0 | 1 | 2 = height > (LEVEL_1 + LEVEL_2) / 2 ? 2 : height > LEVEL_1 / 2 ? 1 : 0;
    const leaves = this.tram.leavesIn();
    const state: HudState = {
      aboard: this.player.aboard,
      view: this.player.view,
      stop,
      level,
      sessionId: order?.session_id ?? null,
      prompts: this.prompts,
      gettingOff: this.player.aboard && this.gettingOff,
      tram: { atStop: this.tram.atStop(), next: this.tram.nextStop(), down: this.tram.headingDown(), leavesIn: leaves === null ? null : Math.ceil(leaves) },
      looking: this.controls.looking(),
    };
    const key = JSON.stringify(state);
    if (key === this.hudKey) return;
    this.hudKey = key;
    this.callbacks.onHud(state);
  }

  private save(): void {
    const memory = recall();
    const carriers = { ...memory.carriers };
    for (const line of this.lines) {
      const carrier = line.currentCarrier();
      if (carrier) carriers[carrier.orderId] = { ...carrier };
    }
    const feet = this.player.position;
    const person = this.player.grounded || this.player.aboard
      ? {
          x: feet.x, y: feet.y, z: feet.z, yaw: this.player.yaw, pitch: this.player.pitch, view: this.player.view,
          aboard: this.player.aboard,
        }
      : memory.person;
    remember({
      lines: [...this.assignment],
      carriers,
      shown: [...this.shown],
      followed: this.followed,
      person,
      tram: this.tram.snapshot(),
    });
  }

  /** Frame times since the world started (or since the last call with `reset`). */
  perf(reset = false): PerfReport {
    const sorted = [...this.frameTimes].sort((a, b) => a - b);
    const at = (share: number) => sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * share))] ?? 0;
    const sum = sorted.reduce((total, value) => total + value, 0);
    const gl = this.renderer.getContext();
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    const report: PerfReport = {
      frames: sorted.length,
      averageMs: sorted.length ? sum / sorted.length : 0,
      p50Ms: at(0.5), p95Ms: at(0.95), p99Ms: at(0.99), maxMs: sorted[sorted.length - 1] ?? 0,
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

  /** The orders as the lines hold them now, for checks from outside. */
  describe(): { stop: number; sessionId: string | null; node: string | null; operation: string | null }[] {
    return this.lines.map((line, index) => ({
      stop: index,
      sessionId: line.currentOrder()?.session_id ?? null,
      node: line.currentCarrier()?.node ?? null,
      operation: line.currentCarrier()?.operation ?? null,
    }));
  }

  ordersNow(): FactoryOrder[] {
    return this.orders;
  }

  /** Leave without remembering anything: the person asked to start over. */
  abandon(): void {
    this.discard = true;
  }

  dispose(): void {
    if (this.disposed) return;
    if (!this.discard) this.save();
    this.disposed = true;
    cancelAnimationFrame(this.frame);
    this.resize?.disconnect();
    this.controls.dispose();
    for (const line of this.lines) line.dispose();
    this.cavern.dispose();
    this.tram.dispose();
    this.player.dispose();
    this.materials.dispose();
    this.environment.dispose();
    this.composer?.dispose();
    this.renderer.dispose();
    // Hand the context back: a page has few, and the canvas leaves with this world.
    releaseWebglContext(this.renderer.domElement);
    this.marker.remove();
    this.renderer.domElement.remove();
  }
}
