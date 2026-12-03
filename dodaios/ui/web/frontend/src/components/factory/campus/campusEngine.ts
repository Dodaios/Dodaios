import {
  ACESFilmicToneMapping,
  AmbientLight,
  BackSide,
  Color,
  DirectionalLight,
  FogExp2,
  HalfFloatType,
  HemisphereLight,
  Mesh,
  MeshBasicMaterial,
  PCFSoftShadowMap,
  PerspectiveCamera,
  PMREMGenerator,
  PointLight,
  Raycaster,
  Scene,
  ShaderMaterial,
  SphereGeometry,
  SRGBColorSpace,
  Vector2,
  Vector3,
  WebGLRenderer,
  WebGLRenderTarget,
  type Texture,
} from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";

import { releaseWebglContext } from "@/hooks/useWebglSurface";

import type { FactoryOrder } from "../data/orders";
import type { Say } from "../line/plateArt";
import type { EngineCallbacks, EngineOptions, HudState, Prompt, Quality } from "../world/engine";
import { createCampusActors, type CampusActors } from "./agents";
import {
  CAMERA_BOUNDS,
  CAMPUS_RADIUS,
  DISTRICT_ORDER,
  DISTRICTS,
  OVERVIEW_CAMERAS,
  PALETTE,
  STRATA,
  type CameraPreset,
  type CampusSimState,
  type DistrictId,
  type LightingMood,
} from "./contracts";
import { buildCampusWorld, type CampusWorldBuild } from "./districts";
import { createCampusMaterials, type CampusMaterials } from "./materials";
import { CampusSimulation } from "./simulation";
import { auditCameraFrustum, auditSceneGraph, type SceneAuditReport } from "./verify";

/**
 * Agent Factory 2.0 Campus Engine.
 *
 * Replaces the repetitive vertical shaft prototype with a sunlit, zero-flicker,
 * 6-district stylized-AAA interactive simulation campus. Implements the exact
 * public contract of `FactoryEngine` so `FactoryWorld`, `Handheld`, and
 * `BenchViewer` remain 100% compatible, while adding seamless camera presets,
 * orbit/pan/zoom + walk mode, Day/Night shift lighting, 3D raycast selection,
 * and deterministic verification hooks.
 */

interface QualitySpec {
  pixelRatio: number;
  bloom: boolean;
  shadows: boolean;
  shadowSize: number;
  textures: number;
  antialias: boolean;
}

const QUALITY_SPEC: Record<Quality, QualitySpec> = {
  high: { pixelRatio: 1.5, bloom: true, shadows: true, shadowSize: 2048, textures: 512, antialias: true },
  balanced: { pixelRatio: 1.25, bloom: true, shadows: true, shadowSize: 1024, textures: 512, antialias: true },
  reduced: { pixelRatio: 1.0, bloom: false, shadows: false, shadowSize: 512, textures: 256, antialias: false },
};

export interface CampusHudTelemetry {
  preset: CameraPreset;
  mood: LightingMood;
  activeDistrict: DistrictId | null;
  hoveredLabel: string | null;
  districtCounts: Record<DistrictId, number>;
  activeOrders: number;
  waitingApprovals: number;
}

export interface FactoryDebugBridge {
  setShot: (preset: CameraPreset, mood: LightingMood) => void;
  setFrozen: (frozen: boolean) => void;
  advanceSimulation: (seconds: number) => void;
  nudgeCamera: (dYaw: number, dPitch: number) => void;
  renderNow: () => void;
  auditScene: () => SceneAuditReport;
  getState: () => { preset: CameraPreset; mood: LightingMood; agents: number; activeOrders: number };
}

declare global {
  interface Window {
    __FACTORY_DEBUG__?: FactoryDebugBridge;
  }
}

function makeSkyDome(): { mesh: Mesh; uniforms: { top: { value: Color }; horizon: { value: Color }; bottom: { value: Color } } } {
  const uniforms = {
    top: { value: new Color(PALETTE.day.skyTop) },
    horizon: { value: new Color(PALETTE.day.skyHorizon) },
    bottom: { value: new Color(PALETTE.day.skyBottom) },
  };
  const material = new ShaderMaterial({
    side: BackSide,
    depthWrite: false,
    uniforms,
    vertexShader: `
      varying vec3 vDir;
      void main() {
        vDir = normalize(position);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform vec3 top;
      uniform vec3 horizon;
      uniform vec3 bottom;
      varying vec3 vDir;
      void main() {
        float h = clamp(vDir.y, -1.0, 1.0);
        vec3 col = h >= 0.0
          ? mix(horizon, top, pow(h, 0.55))
          : mix(horizon, bottom, pow(-h, 0.7));
        gl_FragColor = vec4(col, 1.0);
      }
    `,
  });
  const mesh = new Mesh(new SphereGeometry(260, 28, 18), material);
  mesh.name = "campus-sky-dome";
  mesh.renderOrder = -10;
  return { mesh, uniforms };
}

function makeEnvironment(renderer: WebGLRenderer): Texture {
  const pmrem = new PMREMGenerator(renderer);
  const envScene = new Scene();
  const dome = new Mesh(new SphereGeometry(30, 16, 12), new MeshBasicMaterial({ color: 0xd4e2f0, side: BackSide }));
  const sunGlow = new Mesh(new SphereGeometry(6, 12, 8), new MeshBasicMaterial({ color: 0xffe4b3 }));
  sunGlow.position.set(16, 18, 10);
  const cyanGlow = new Mesh(new SphereGeometry(5, 10, 8), new MeshBasicMaterial({ color: 0x5ee0ff }));
  cyanGlow.position.set(-14, 6, -12);
  const warmFloor = new Mesh(new SphereGeometry(9, 10, 8), new MeshBasicMaterial({ color: 0x8f7a62 }));
  warmFloor.position.set(0, -18, 0);
  envScene.add(dome, sunGlow, cyanGlow, warmFloor);
  const target = pmrem.fromScene(envScene, 0.04);
  dome.geometry.dispose();
  (dome.material as MeshBasicMaterial).dispose();
  sunGlow.geometry.dispose();
  (sunGlow.material as MeshBasicMaterial).dispose();
  cyanGlow.geometry.dispose();
  (cyanGlow.material as MeshBasicMaterial).dispose();
  warmFloor.geometry.dispose();
  (warmFloor.material as MeshBasicMaterial).dispose();
  pmrem.dispose();
  return target.texture;
}

export class CampusFactoryEngine {
  private readonly host: HTMLElement;
  private readonly renderer: WebGLRenderer;
  private readonly composer: EffectComposer | null;
  private readonly bloom: UnrealBloomPass | null;
  private readonly envMap: Texture;
  private readonly scene: Scene;
  private readonly fog: FogExp2;
  private readonly camera: PerspectiveCamera;
  private readonly materials: CampusMaterials;
  private readonly world: CampusWorldBuild;
  private readonly actors: CampusActors;
  private readonly sim: CampusSimulation;
  private readonly sky: ReturnType<typeof makeSkyDome>;
  private readonly sunLight: DirectionalLight;
  private readonly hemiLight: HemisphereLight;
  private readonly ambientLight: AmbientLight;
  private readonly districtLights: PointLight[] = [];
  private readonly raycaster = new Raycaster();
  private readonly pointerNdc = new Vector2();

  private readonly callbacks: EngineCallbacks;
  private readonly spec: QualitySpec;
  private still: boolean;
  private awake = true;
  private inputEnabled = true;
  private frozen = false;
  private disposed = false;

  private preset: CameraPreset = "overview";
  private mood: LightingMood = "day";
  private moodBlend = 0; // 0 = day, 1 = night
  private followedSessionId: string | null = null;
  private activeDistrict: DistrictId | null = null;
  private hoveredLabel: string | null = null;

  // Orbit camera state
  private orbitTarget = new Vector3(OVERVIEW_CAMERAS.overview.target.x, OVERVIEW_CAMERAS.overview.target.y, OVERVIEW_CAMERAS.overview.target.z);
  private desiredTarget = new Vector3(OVERVIEW_CAMERAS.overview.target.x, OVERVIEW_CAMERAS.overview.target.y, OVERVIEW_CAMERAS.overview.target.z);
  private orbitYaw = Math.atan2(OVERVIEW_CAMERAS.overview.pos.x, OVERVIEW_CAMERAS.overview.pos.z);
  private desiredYaw = this.orbitYaw;
  private orbitPitch = 0.62;
  private desiredPitch = 0.62;
  private orbitDist = 92;
  private desiredDist = 92;

  // Walk mode state
  private walkPos = new Vector3(0, STRATA.districtDeckY + 2.1, 14.5);
  private walkYaw = 0;
  private walkPitch = -0.06;

  // Input state
  private readonly keys = new Set<string>();
  private dragging = false;
  private dragButton = 0;
  private dragMoved = false;
  private lastPointerX = 0;
  private lastPointerY = 0;

  private simTime = 0;
  private lastFrameMs = 0;
  private lastHudMs = 0;
  private raf = 0;
  private readonly resizeObserver: ResizeObserver;
  private orders: FactoryOrder[] = [];
  private latestSim: CampusSimState;

  constructor(host: HTMLElement, options: EngineOptions) {
    this.host = host;
    this.spec = QUALITY_SPEC[options.quality];
    this.still = options.still;
    this.callbacks = options.callbacks;

    const width = Math.max(1, host.clientWidth || 1280);
    const height = Math.max(1, host.clientHeight || 720);

    this.renderer = new WebGLRenderer({
      antialias: this.spec.antialias,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.spec.pixelRatio));
    this.renderer.setSize(width, height, false);
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 0.94;
    this.renderer.shadowMap.enabled = this.spec.shadows;
    this.renderer.shadowMap.type = PCFSoftShadowMap;
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.renderer.domElement.style.display = "block";
    host.appendChild(this.renderer.domElement);

    this.scene = new Scene();
    this.fog = new FogExp2(PALETTE.day.fog, PALETTE.day.fogDensity);
    this.scene.fog = this.fog;

    this.camera = new PerspectiveCamera(CAMERA_BOUNDS.fov, width / height, CAMERA_BOUNDS.near, CAMERA_BOUNDS.far);
    this.envMap = makeEnvironment(this.renderer);
    this.scene.environment = this.envMap;
    this.scene.environmentIntensity = 0.68;

    this.sky = makeSkyDome();
    this.scene.add(this.sky.mesh);

    this.ambientLight = new AmbientLight(0xffffff, PALETTE.day.ambientIntensity);
    this.hemiLight = new HemisphereLight(PALETTE.day.hemiSky, PALETTE.day.hemiGround, PALETTE.day.hemiIntensity);
    this.sunLight = new DirectionalLight(PALETTE.day.sunColor, PALETTE.day.sunIntensity);
    this.sunLight.position.set(62, 78, 48);
    if (this.spec.shadows) {
      this.sunLight.castShadow = true;
      this.sunLight.shadow.mapSize.set(this.spec.shadowSize, this.spec.shadowSize);
      this.sunLight.shadow.camera.near = 10;
      this.sunLight.shadow.camera.far = 230;
      const d = 76;
      this.sunLight.shadow.camera.left = -d;
      this.sunLight.shadow.camera.right = d;
      this.sunLight.shadow.camera.top = d;
      this.sunLight.shadow.camera.bottom = -d;
      this.sunLight.shadow.bias = -0.0005;
      this.sunLight.shadow.normalBias = 0.04;
    }
    this.scene.add(this.ambientLight, this.hemiLight, this.sunLight);

    const lightSpecs: [DistrictId, number, number][] = [
      ["spire", 0xffcf70, 11],
      ["studio", 0x45e0ff, 6.5],
      ["foundry", 0xff9a2e, 7.5],
      ["swarm", 0x42b8ff, 7.5],
      ["arena", 0x32f09a, 7.0],
      ["dock", 0xff7a4d, 10.5],
    ];
    for (const [id, colorHex, heightY] of lightSpecs) {
      const c = DISTRICTS[id].center;
      const pl = new PointLight(colorHex, 2.0, 46, 1.5);
      pl.position.set(c.x, heightY, c.z);
      this.scene.add(pl);
      this.districtLights.push(pl);
    }

    this.materials = createCampusMaterials(this.spec.textures);
    this.sim = new CampusSimulation();
    this.world = buildCampusWorld(this.materials);
    this.actors = createCampusActors(this.materials);
    this.scene.add(this.world.group, this.actors.group);

    if (this.spec.bloom) {
      const renderTarget = new WebGLRenderTarget(width, height, { type: HalfFloatType });
      this.composer = new EffectComposer(this.renderer, renderTarget);
      this.composer.addPass(new RenderPass(this.scene, this.camera));
      this.bloom = new UnrealBloomPass(new Vector2(width, height), 0.12, 0.45, 1.06);
      this.composer.addPass(this.bloom);
      this.composer.addPass(new OutputPass());
    } else {
      this.composer = null;
      this.bloom = null;
    }

    this.latestSim = this.sim.step(0, this.still);
    this.applyPreset("overview", true);
    this.updateCameraTransform(1);
    this.world.update(0, this.latestSim, this.still);
    this.actors.update(0, this.latestSim, this.still, this.followedSessionId);

    this.bindEvents();
    this.resizeObserver = new ResizeObserver(() => this.handleResize());
    this.resizeObserver.observe(host);

    this.registerDebugBridge();
    this.emitHud();
    this.lastFrameMs = performance.now();
    this.raf = requestAnimationFrame(this.loop);
  }

  private registerDebugBridge(): void {
    window.__FACTORY_DEBUG__ = {
      setShot: (preset, mood) => {
        this.mood = mood;
        this.moodBlend = mood === "night" ? 1 : 0;
        this.applyLightingBlend(this.moodBlend);
        this.applyPreset(preset, true);
        this.updateCameraTransform(1);
        this.emitHud();
      },
      setFrozen: (frozen) => {
        this.frozen = frozen;
      },
      advanceSimulation: (seconds) => {
        const steps = Math.max(1, Math.round(seconds / 0.1));
        for (let i = 0; i < steps; i += 1) {
          this.simTime += 0.1;
          this.latestSim = this.sim.step(0.1, false);
        }
        this.world.update(this.simTime, this.latestSim, false);
        this.actors.update(this.simTime, this.latestSim, false, this.followedSessionId);
      },
      nudgeCamera: (dYaw, dPitch) => {
        this.orbitYaw += dYaw;
        this.desiredYaw = this.orbitYaw;
        this.orbitPitch = Math.max(0.18, Math.min(1.38, this.orbitPitch + dPitch));
        this.desiredPitch = this.orbitPitch;
        this.updateCameraTransform(1);
      },
      renderNow: () => {
        this.renderFrame();
      },
      auditScene: () => {
        const report = auditSceneGraph(this.scene);
        const frustumIssues = auditCameraFrustum(this.camera);
        return {
          ...report,
          ok: report.ok && frustumIssues.every((i) => i.severity !== "error"),
          issues: [...report.issues, ...frustumIssues],
        };
      },
      getState: () => ({
        preset: this.preset,
        mood: this.mood,
        agents: this.latestSim.agents.length,
        activeOrders: this.orders.filter((o) => o.state === "working" || o.state === "question").length,
      }),
    };
  }

  private bindEvents(): void {
    const dom = this.renderer.domElement;
    dom.addEventListener("pointerdown", this.onPointerDown);
    window.addEventListener("pointermove", this.onPointerMove);
    window.addEventListener("pointerup", this.onPointerUp);
    dom.addEventListener("wheel", this.onWheel, { passive: false });
    dom.addEventListener("contextmenu", this.onContextMenu);
    window.addEventListener("keydown", this.onKeyDown);
    window.addEventListener("keyup", this.onKeyUp);
  }

  private unbindEvents(): void {
    const dom = this.renderer.domElement;
    dom.removeEventListener("pointerdown", this.onPointerDown);
    window.removeEventListener("pointermove", this.onPointerMove);
    window.removeEventListener("pointerup", this.onPointerUp);
    dom.removeEventListener("wheel", this.onWheel);
    dom.removeEventListener("contextmenu", this.onContextMenu);
    window.removeEventListener("keydown", this.onKeyDown);
    window.removeEventListener("keyup", this.onKeyUp);
  }

  private onContextMenu = (e: MouseEvent) => {
    e.preventDefault();
  };

  private onPointerDown = (e: PointerEvent) => {
    if (!this.inputEnabled) return;
    this.dragging = true;
    this.dragButton = e.button;
    this.dragMoved = false;
    this.lastPointerX = e.clientX;
    this.lastPointerY = e.clientY;
  };

  private onPointerMove = (e: PointerEvent) => {
    if (!this.inputEnabled) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      this.pointerNdc.set(
        ((e.clientX - rect.left) / rect.width) * 2 - 1,
        -((e.clientY - rect.top) / rect.height) * 2 + 1,
      );
    }

    if (!this.dragging) {
      this.updateHover();
      return;
    }

    const dx = e.clientX - this.lastPointerX;
    const dy = e.clientY - this.lastPointerY;
    this.lastPointerX = e.clientX;
    this.lastPointerY = e.clientY;
    if (Math.hypot(dx, dy) > 2) this.dragMoved = true;

    if (this.preset === "walk") {
      this.walkYaw -= dx * 0.0045;
      this.walkPitch = Math.max(-0.65, Math.min(0.65, this.walkPitch - dy * 0.0038));
      return;
    }

    if (this.dragButton === 2 || e.shiftKey) {
      // Right-drag or Shift+drag pans across campus ground
      const panScale = this.desiredDist * 0.0014;
      const forwardX = -Math.sin(this.orbitYaw);
      const forwardZ = -Math.cos(this.orbitYaw);
      const rightX = Math.cos(this.orbitYaw);
      const rightZ = -Math.sin(this.orbitYaw);
      this.desiredTarget.x = Math.max(-CAMPUS_RADIUS * 0.75, Math.min(CAMPUS_RADIUS * 0.75, this.desiredTarget.x - (rightX * dx - forwardX * dy) * panScale));
      this.desiredTarget.z = Math.max(-CAMPUS_RADIUS * 0.75, Math.min(CAMPUS_RADIUS * 0.75, this.desiredTarget.z - (rightZ * dx - forwardZ * dy) * panScale));
    } else {
      // Left-drag smoothly orbits camera
      this.desiredYaw -= dx * 0.0055;
      this.desiredPitch = Math.max(0.22, Math.min(1.36, this.desiredPitch + dy * 0.0048));
    }
  };

  private onPointerUp = (e: PointerEvent) => {
    if (!this.dragging) return;
    this.dragging = false;
    if (!this.dragMoved && e.button === 0 && this.inputEnabled) {
      this.handleClick();
    }
  };

  private onWheel = (e: WheelEvent) => {
    if (!this.inputEnabled) return;
    e.preventDefault();
    if (this.preset === "walk") return;
    const factor = 1 + Math.sign(e.deltaY) * 0.12;
    this.desiredDist = Math.max(CAMERA_BOUNDS.minDistance, Math.min(CAMERA_BOUNDS.maxDistance, this.desiredDist * factor));
  };

  private onKeyDown = (e: KeyboardEvent) => {
    if (!this.inputEnabled) return;
    const tag = (e.target as HTMLElement | null)?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

    const code = e.code;
    this.keys.add(code);

    if (code === "Tab") {
      e.preventDefault();
      this.callbacks.onHandheld();
      return;
    }
    if (code === "KeyV") {
      this.cycleCameraMode();
      return;
    }
    if (code === "KeyN") {
      this.toggleMood();
      return;
    }
    if (code === "Digit0" || code === "Home") {
      this.setPreset("overview");
      return;
    }
    if (code === "Digit1") this.setPreset("spire");
    else if (code === "Digit2") this.setPreset("studio");
    else if (code === "Digit3") this.setPreset("foundry");
    else if (code === "Digit4") this.setPreset("swarm");
    else if (code === "Digit5") this.setPreset("arena");
    else if (code === "Digit6") this.setPreset("dock");
    else if (code === "KeyE" && this.followedSessionId) {
      this.callbacks.onOpen(this.followedSessionId);
    } else if (code === "KeyF" && this.followedSessionId) {
      this.callbacks.onTalk(this.followedSessionId);
    }
  };

  private onKeyUp = (e: KeyboardEvent) => {
    this.keys.delete(e.code);
  };

  private updateHover(): void {
    this.raycaster.setFromCamera(this.pointerNdc, this.camera);
    const agentHits = this.raycaster.intersectObjects(this.actors.interactiveMeshes, false);
    if (agentHits.length > 0) {
      const sid = agentHits[0].object.userData.sessionId as string | undefined;
      const agent = this.latestSim.agents.find((a) => a.sessionId === sid);
      this.hoveredLabel = agent ? `#${agent.code} · ${agent.agentLabel}` : null;
      this.renderer.domElement.style.cursor = "pointer";
      return;
    }
    const distHits = this.raycaster.intersectObjects(this.world.interactiveMeshes, false);
    if (distHits.length > 0) {
      const did = distHits[0].object.userData.districtId as DistrictId | undefined;
      this.hoveredLabel = did ?? null;
      this.renderer.domElement.style.cursor = "pointer";
      return;
    }
    this.hoveredLabel = null;
    this.renderer.domElement.style.cursor = this.dragging ? "grabbing" : "grab";
  }

  private handleClick(): void {
    this.raycaster.setFromCamera(this.pointerNdc, this.camera);
    const agentHits = this.raycaster.intersectObjects(this.actors.interactiveMeshes, false);
    if (agentHits.length > 0) {
      const sid = agentHits[0].object.userData.sessionId as string | undefined;
      if (sid) {
        const order = this.orders.find((o) => o.session_id === sid);
        this.followedSessionId = sid;
        this.setPreset("follow");
        if (order?.question) {
          this.callbacks.onTalk(sid);
        }
        this.emitHud();
        return;
      }
    }

    const distHits = this.raycaster.intersectObjects(this.world.interactiveMeshes, false);
    if (distHits.length > 0) {
      const did = distHits[0].object.userData.districtId as DistrictId | undefined;
      if (did) {
        // Clicking Approval Beacon district when an order needs approval opens Handheld directly.
        if (did === "dock" && this.latestSim.approvalSessionId && this.activeDistrict === "dock") {
          this.callbacks.onTalk(this.latestSim.approvalSessionId);
          return;
        }
        this.setPreset(did);
      }
    }
  }

  public setPreset(preset: CameraPreset): void {
    this.applyPreset(preset, false);
    this.emitHud();
  }

  public getPreset(): CameraPreset {
    return this.preset;
  }

  public toggleMood(): void {
    this.mood = this.mood === "day" ? "night" : "day";
    this.emitHud();
  }

  public getMood(): LightingMood {
    return this.mood;
  }

  public cycleCameraMode(): void {
    if (this.preset === "overview") this.setPreset("tactical");
    else if (this.preset === "tactical") this.setPreset("walk");
    else this.setPreset("overview");
  }

  private applyPreset(preset: CameraPreset, immediate: boolean): void {
    this.preset = preset;
    if (preset === "walk") {
      const focus = this.activeDistrict ? DISTRICTS[this.activeDistrict].dockPoint : DISTRICTS.spire.dockPoint;
      this.walkPos.set(focus.x, focus.y + 2.2, focus.z + 3.0);
      this.walkYaw = Math.atan2(-focus.x, -focus.z);
      this.walkPitch = -0.05;
      return;
    }

    let pos: { x: number; y: number; z: number };
    let target: { x: number; y: number; z: number };

    if (preset === "overview" || preset === "tactical") {
      this.activeDistrict = null;
      pos = OVERVIEW_CAMERAS[preset].pos;
      target = OVERVIEW_CAMERAS[preset].target;
    } else if (preset === "follow") {
      const agentPos = this.followedSessionId ? this.sim.agentPosition(this.followedSessionId) : null;
      if (agentPos) {
        target = { x: agentPos.x, y: agentPos.y + 1.4, z: agentPos.z };
        pos = { x: agentPos.x + 14, y: agentPos.y + 13, z: agentPos.z + 16 };
      } else {
        pos = OVERVIEW_CAMERAS.overview.pos;
        target = OVERVIEW_CAMERAS.overview.target;
      }
    } else {
      this.activeDistrict = preset;
      pos = DISTRICTS[preset].cameraPos;
      target = DISTRICTS[preset].cameraTarget;
    }

    this.desiredTarget.set(target.x, target.y, target.z);
    const dx = pos.x - target.x;
    const dy = pos.y - target.y;
    const dz = pos.z - target.z;
    const horiz = Math.hypot(dx, dz);
    this.desiredDist = Math.hypot(horiz, dy);
    this.desiredYaw = Math.atan2(dx, dz);
    this.desiredPitch = Math.atan2(dy, Math.max(0.1, horiz));

    if (immediate) {
      this.orbitTarget.copy(this.desiredTarget);
      this.orbitDist = this.desiredDist;
      this.orbitYaw = this.desiredYaw;
      this.orbitPitch = this.desiredPitch;
    }
  }

  private applyLightingBlend(blend: number): void {
    const lerpColor = (a: number, b: number) => new Color(a).lerp(new Color(b), blend);
    this.sky.uniforms.top.value.copy(lerpColor(PALETTE.day.skyTop, PALETTE.night.skyTop));
    this.sky.uniforms.horizon.value.copy(lerpColor(PALETTE.day.skyHorizon, PALETTE.night.skyHorizon));
    this.sky.uniforms.bottom.value.copy(lerpColor(PALETTE.day.skyBottom, PALETTE.night.skyBottom));

    this.fog.color.copy(lerpColor(PALETTE.day.fog, PALETTE.night.fog));
    this.fog.density = PALETTE.day.fogDensity + (PALETTE.night.fogDensity - PALETTE.day.fogDensity) * blend;

    this.sunLight.color.copy(lerpColor(PALETTE.day.sunColor, PALETTE.night.sunColor));
    this.sunLight.intensity = PALETTE.day.sunIntensity + (PALETTE.night.sunIntensity - PALETTE.day.sunIntensity) * blend;
    this.hemiLight.color.copy(lerpColor(PALETTE.day.hemiSky, PALETTE.night.hemiSky));
    this.hemiLight.groundColor.copy(lerpColor(PALETTE.day.hemiGround, PALETTE.night.hemiGround));
    this.hemiLight.intensity = PALETTE.day.hemiIntensity + (PALETTE.night.hemiIntensity - PALETTE.day.hemiIntensity) * blend;
    this.ambientLight.intensity = PALETTE.day.ambientIntensity + (PALETTE.night.ambientIntensity - PALETTE.day.ambientIntensity) * blend;
    this.materials.water.color.copy(lerpColor(PALETTE.day.water, PALETTE.night.water));
    this.scene.environmentIntensity = 0.68 * (1 - blend) + 0.14 * blend;

    const districtIntensity = 2.0 + blend * 38.0;
    for (const light of this.districtLights) {
      light.intensity = districtIntensity;
    }

    if (this.bloom) {
      this.bloom.strength = 0.12 + blend * 0.24;
    }
  }

  private updateCameraTransform(alpha: number): void {
    if (this.preset === "walk") {
      this.camera.position.copy(this.walkPos);
      const lookX = this.walkPos.x - Math.sin(this.walkYaw) * Math.cos(this.walkPitch) * 10;
      const lookY = this.walkPos.y + Math.sin(this.walkPitch) * 10;
      const lookZ = this.walkPos.z - Math.cos(this.walkYaw) * Math.cos(this.walkPitch) * 10;
      this.camera.lookAt(lookX, lookY, lookZ);
      return;
    }

    if (this.preset === "follow" && this.followedSessionId) {
      const p = this.sim.agentPosition(this.followedSessionId);
      if (p) this.desiredTarget.set(p.x, p.y + 1.4, p.z);
    }

    this.orbitTarget.lerp(this.desiredTarget, alpha);
    // Shortest-angle yaw lerp
    let dYaw = this.desiredYaw - this.orbitYaw;
    while (dYaw > Math.PI) dYaw -= Math.PI * 2;
    while (dYaw < -Math.PI) dYaw += Math.PI * 2;
    this.orbitYaw += dYaw * alpha;
    this.orbitPitch += (this.desiredPitch - this.orbitPitch) * alpha;
    this.orbitDist += (this.desiredDist - this.orbitDist) * alpha;

    const cosP = Math.cos(this.orbitPitch);
    const x = this.orbitTarget.x + Math.sin(this.orbitYaw) * cosP * this.orbitDist;
    const y = this.orbitTarget.y + Math.sin(this.orbitPitch) * this.orbitDist;
    const z = this.orbitTarget.z + Math.cos(this.orbitYaw) * cosP * this.orbitDist;
    this.camera.position.set(x, Math.max(2.0, y), z);
    this.camera.lookAt(this.orbitTarget);
    this.sky.mesh.position.copy(this.camera.position);
  }

  private updateKeyboardPan(dt: number): void {
    if (!this.inputEnabled || this.keys.size === 0) return;
    const speed = (this.keys.has("ShiftLeft") || this.keys.has("ShiftRight") ? 28 : 16) * dt;
    let forward = 0;
    let right = 0;
    if (this.keys.has("KeyW") || this.keys.has("ArrowUp")) forward += 1;
    if (this.keys.has("KeyS") || this.keys.has("ArrowDown")) forward -= 1;
    if (this.keys.has("KeyD") || this.keys.has("ArrowRight")) right += 1;
    if (this.keys.has("KeyA") || this.keys.has("ArrowLeft")) right -= 1;
    if (forward === 0 && right === 0) return;

    if (this.preset === "walk") {
      const fx = -Math.sin(this.walkYaw);
      const fz = -Math.cos(this.walkYaw);
      const rx = Math.cos(this.walkYaw);
      const rz = -Math.sin(this.walkYaw);
      this.walkPos.x = Math.max(-CAMPUS_RADIUS * 0.78, Math.min(CAMPUS_RADIUS * 0.78, this.walkPos.x + (fx * forward + rx * right) * speed));
      this.walkPos.z = Math.max(-CAMPUS_RADIUS * 0.78, Math.min(CAMPUS_RADIUS * 0.78, this.walkPos.z + (fz * forward + rz * right) * speed));
      return;
    }

    const fx = -Math.sin(this.orbitYaw);
    const fz = -Math.cos(this.orbitYaw);
    const rx = Math.cos(this.orbitYaw);
    const rz = -Math.sin(this.orbitYaw);
    this.desiredTarget.x = Math.max(-CAMPUS_RADIUS * 0.78, Math.min(CAMPUS_RADIUS * 0.78, this.desiredTarget.x + (fx * forward + rx * right) * speed * 1.4));
    this.desiredTarget.z = Math.max(-CAMPUS_RADIUS * 0.78, Math.min(CAMPUS_RADIUS * 0.78, this.desiredTarget.z + (fz * forward + rz * right) * speed * 1.4));
  }

  private renderFrame(): void {
    if (this.composer) this.composer.render();
    else this.renderer.render(this.scene, this.camera);
  }

  private loop = (nowMs: number) => {
    if (this.disposed) return;
    this.raf = requestAnimationFrame(this.loop);
    if (!this.awake) {
      this.lastFrameMs = nowMs;
      return;
    }

    const dt = Math.min(0.05, Math.max(0.001, (nowMs - this.lastFrameMs) / 1000));
    this.lastFrameMs = nowMs;

    const targetBlend = this.mood === "night" ? 1 : 0;
    if (Math.abs(this.moodBlend - targetBlend) > 0.001) {
      this.moodBlend += (targetBlend - this.moodBlend) * Math.min(1, dt * 4.5);
      this.applyLightingBlend(this.moodBlend);
    }

    this.updateKeyboardPan(dt);
    this.updateCameraTransform(Math.min(1, dt * 8.0));

    if (!this.frozen) {
      this.simTime += dt;
      this.latestSim = this.sim.step(dt, this.still);
      this.world.update(this.simTime, this.latestSim, this.still);
      this.actors.update(this.simTime, this.latestSim, this.still, this.followedSessionId);
      this.renderFrame();
    }

    if (nowMs - this.lastHudMs > 280) {
      this.lastHudMs = nowMs;
      this.emitHud();
    }
  };

  private handleResize(): void {
    const width = Math.max(1, this.host.clientWidth);
    const height = Math.max(1, this.host.clientHeight);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height, false);
    this.composer?.setSize(width, height);
    this.bloom?.setSize(width, height);
  }

  private emitHud(): void {
    const followedOrder = this.followedSessionId
      ? this.orders.find((o) => o.session_id === this.followedSessionId) ?? null
      : null;

    const prompts: Prompt[] = [];
    if (followedOrder) {
      prompts.push({ action: "open", key: "E", sessionId: followedOrder.session_id });
      prompts.push({ action: "talk", key: "F", sessionId: followedOrder.session_id });
    }

    const districtCounts: Record<DistrictId, number> = {
      spire: this.latestSim.districts.spire.count,
      studio: this.latestSim.districts.studio.count,
      foundry: this.latestSim.districts.foundry.count,
      swarm: this.latestSim.districts.swarm.count,
      arena: this.latestSim.districts.arena.count,
      dock: this.latestSim.districts.dock.count,
    };

    const stopIdx = this.activeDistrict ? DISTRICT_ORDER.indexOf(this.activeDistrict) : null;
    const hud: HudState = {
      aboard: false,
      view: this.preset === "walk" ? "first" : "third",
      stop: stopIdx !== null && stopIdx >= 0 ? stopIdx : null,
      level: 0,
      sessionId: followedOrder?.session_id ?? null,
      prompts,
      gettingOff: false,
      tram: { atStop: null, next: 0, down: false, leavesIn: null },
      looking: this.preset === "walk",
      campus: {
        preset: this.preset,
        mood: this.mood,
        activeDistrict: this.activeDistrict,
        hoveredLabel: this.hoveredLabel,
        districtCounts,
        activeOrders: this.orders.filter((o) => o.state === "working" || o.state === "question").length,
        waitingApprovals: this.orders.filter((o) => o.question !== null).length,
      },
    };
    this.callbacks.onHud(hud);
  }

  // --- Backwards-compatible FactoryEngine public API ---

  public setOrders(orders: FactoryOrder[]): void {
    this.orders = orders;
    this.sim.setOrders(orders);
    if (this.followedSessionId && !orders.some((o) => o.session_id === this.followedSessionId)) {
      this.followedSessionId = null;
    }
    this.emitHud();
  }

  public setSay(_say: Say): void {
    // Campus uses clean diegetic lighting & HUD i18n directly.
  }

  public setStill(still: boolean): void {
    this.still = still;
  }

  public setAwake(awake: boolean): void {
    this.awake = awake;
  }

  public setInputEnabled(enabled: boolean): void {
    this.inputEnabled = enabled;
    if (!enabled) {
      this.keys.clear();
      this.dragging = false;
    }
  }

  public followedId(): string | null {
    return this.followedSessionId;
  }

  public stopOf(sessionId: string): number | null {
    const dist = this.sim.districtOf(sessionId);
    return dist ? DISTRICT_ORDER.indexOf(dist) : null;
  }

  public setFollowed(sessionId: string | null): void {
    this.followedSessionId = sessionId;
    if (sessionId) this.setPreset("follow");
    else this.emitHud();
  }

  public callTram(stop: number): void {
    const id = DISTRICT_ORDER[Math.max(0, Math.min(DISTRICT_ORDER.length - 1, stop))];
    if (id) this.setPreset(id);
  }

  public replay(sessionId: string): void {
    this.followedSessionId = sessionId;
    this.setPreset("follow");
  }

  public abandon(): void {
    this.followedSessionId = null;
    this.setPreset("overview");
  }

  public dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    this.resizeObserver.disconnect();
    this.unbindEvents();
    if (window.__FACTORY_DEBUG__) delete window.__FACTORY_DEBUG__;
    this.world.dispose();
    this.actors.dispose();
    this.materials.dispose();
    this.sky.mesh.geometry.dispose();
    (this.sky.mesh.material as ShaderMaterial).dispose();
    this.envMap.dispose();
    this.composer?.dispose();
    const canvas = this.renderer.domElement;
    this.renderer.dispose();
    releaseWebglContext(canvas);
    canvas.remove();
  }
}
