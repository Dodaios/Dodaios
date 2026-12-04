import {
  CanvasTexture, Color, DataTexture, Float32BufferAttribute, Group, InstancedMesh,
  LinearFilter, LinearMipmapLinearFilter, Matrix4, Mesh, MeshStandardMaterial, NearestFilter,
  NoColorSpace, RepeatWrapping, RGBAFormat, SRGBColorSpace, UnsignedByteType,
  type BufferAttribute, type BufferGeometry, type Material,
} from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

import catwalkModuleUrl from "@/assets/factory/glb/catwalk_module.glb";
import gantryBeamUrl from "@/assets/factory/glb/gantry_beam.glb";
import insulatorTurquoiseUrl from "@/assets/factory/glb/insulator_turquoise.glb";
import railSledUrl from "@/assets/factory/glb/rail_sled.glb";
import railViaductUrl from "@/assets/factory/glb/rail_viaduct.glb";
import steamPipeKitUrl from "@/assets/factory/glb/steam_pipe_kit.glb";
import worksTramUrl from "@/assets/factory/glb/works_tram.glb";
import w01ClamshellMoldUrl from "@/assets/factory/glb/w01_clamshell_mold.glb";
import w01CurlyBraceUrl from "@/assets/factory/glb/w01_curly_brace.glb";
import w01PincerCraneUrl from "@/assets/factory/glb/w01_pincer_crane.glb";
import w01SyntaxTokensUrl from "@/assets/factory/glb/w01_syntax_tokens.glb";
import w02ChaseRailsUrl from "@/assets/factory/glb/w02_chase_rails.glb";
import w02CodeSlugsUrl from "@/assets/factory/glb/w02_code_slugs.glb";
import w02GripperArmUrl from "@/assets/factory/glb/w02_gripper_arm.glb";
import w02LinotypePressUrl from "@/assets/factory/glb/w02_linotype_press.glb";
import w03AppChassisUrl from "@/assets/factory/glb/w03_app_chassis.glb";
import w03SuctionGantryUrl from "@/assets/factory/glb/w03_suction_gantry.glb";
import w03TealUiPanelUrl from "@/assets/factory/glb/w03_teal_ui_panel.glb";
import w04CrucibleTrioUrl from "@/assets/factory/glb/w04_crucible_trio.glb";
import w04DiamondSawUrl from "@/assets/factory/glb/w04_diamond_saw.glb";
import w04GlassChartUrl from "@/assets/factory/glb/w04_glass_chart.glb";
import w05CopperWaveformUrl from "@/assets/factory/glb/w05_copper_waveform.glb";
import w05RollingMillUrl from "@/assets/factory/glb/w05_rolling_mill.glb";
import w05WaveStamperUrl from "@/assets/factory/glb/w05_wave_stamper.glb";
import w06MosaicPlateUrl from "@/assets/factory/glb/w06_mosaic_plate.glb";
import w06MosaicPressUrl from "@/assets/factory/glb/w06_mosaic_press.glb";
import w06MuseHeadUrl from "@/assets/factory/glb/w06_muse_head.glb";
import w07CinemaReelUrl from "@/assets/factory/glb/w07_cinema_reel.glb";
import w07FilmstripRibbonUrl from "@/assets/factory/glb/w07_filmstrip_ribbon.glb";
import w07ProjectorGateUrl from "@/assets/factory/glb/w07_projector_gate.glb";
import w08LowpolyStagUrl from "@/assets/factory/glb/w08_lowpoly_stag.glb";
import w08RotaryTurntableUrl from "@/assets/factory/glb/w08_rotary_turntable.glb";
import w08WeldingArmUrl from "@/assets/factory/glb/w08_welding_arm.glb";
import w09ClawCraneUrl from "@/assets/factory/glb/w09_claw_crane.glb";
import w09DioramaBaseUrl from "@/assets/factory/glb/w09_diorama_base.glb";
import w09TerrainChunkUrl from "@/assets/factory/glb/w09_terrain_chunk.glb";
import w10HubCraneUrl from "@/assets/factory/glb/w10_hub_crane.glb";
import w10OverseerConsoleUrl from "@/assets/factory/glb/w10_overseer_console.glb";
import w10ProductCubeUrl from "@/assets/factory/glb/w10_product_cube.glb";
import w10RotaryHubUrl from "@/assets/factory/glb/w10_rotary_hub.glb";

import { applyIndustrialSurfaceShader } from "../shaders/industrialPbrPatch";
import { noiseField } from "./textures";

/**
 * Shared Blender GLB Asset Kit for the 10-Workshop Subterranean Mega-Factory.
 *
 * Preloads all 40 hero and modular `.glb` assets concurrently via `GLTFLoader`,
 * clamps PBR environment reflections and HDR emissives to match selective bloom,
 * enforces zero-flicker translucent glass (`opacity <= 0.26`, `depthWrite: false`),
 * and consolidates child meshes per template via `mergeTemplateByMaterial()` so
 * every cloned or instanced GLB renders in minimal draw calls while preserving
 * all workshop-animated and special-shader sub-meshes.
 */

export const GLB_ASSET_URLS = {
  insulator_turquoise: insulatorTurquoiseUrl,
  gantry_beam: gantryBeamUrl,
  rail_viaduct: railViaductUrl,
  rail_sled: railSledUrl,
  catwalk_module: catwalkModuleUrl,
  steam_pipe_kit: steamPipeKitUrl,
  works_tram: worksTramUrl,
  w01_clamshell_mold: w01ClamshellMoldUrl,
  w01_pincer_crane: w01PincerCraneUrl,
  w01_curly_brace: w01CurlyBraceUrl,
  w01_syntax_tokens: w01SyntaxTokensUrl,
  w02_linotype_press: w02LinotypePressUrl,
  w02_chase_rails: w02ChaseRailsUrl,
  w02_gripper_arm: w02GripperArmUrl,
  w02_code_slugs: w02CodeSlugsUrl,
  w03_suction_gantry: w03SuctionGantryUrl,
  w03_app_chassis: w03AppChassisUrl,
  w03_teal_ui_panel: w03TealUiPanelUrl,
  w04_crucible_trio: w04CrucibleTrioUrl,
  w04_diamond_saw: w04DiamondSawUrl,
  w04_glass_chart: w04GlassChartUrl,
  w05_rolling_mill: w05RollingMillUrl,
  w05_wave_stamper: w05WaveStamperUrl,
  w05_copper_waveform: w05CopperWaveformUrl,
  w06_muse_head: w06MuseHeadUrl,
  w06_mosaic_press: w06MosaicPressUrl,
  w06_mosaic_plate: w06MosaicPlateUrl,
  w07_cinema_reel: w07CinemaReelUrl,
  w07_projector_gate: w07ProjectorGateUrl,
  w07_filmstrip_ribbon: w07FilmstripRibbonUrl,
  w08_lowpoly_stag: w08LowpolyStagUrl,
  w08_rotary_turntable: w08RotaryTurntableUrl,
  w08_welding_arm: w08WeldingArmUrl,
  w09_diorama_base: w09DioramaBaseUrl,
  w09_claw_crane: w09ClawCraneUrl,
  w09_terrain_chunk: w09TerrainChunkUrl,
  w10_rotary_hub: w10RotaryHubUrl,
  w10_product_cube: w10ProductCubeUrl,
  w10_hub_crane: w10HubCraneUrl,
  w10_overseer_console: w10OverseerConsoleUrl,
} as const satisfies Record<string, string>;

export type GlbAssetKey = keyof typeof GLB_ASSET_URLS;

export const GLB_ASSET_KEYS: readonly GlbAssetKey[] = Object.keys(GLB_ASSET_URLS) as GlbAssetKey[];

interface BrushedMetalMaps { bumpMap: CanvasTexture; roughnessMap: CanvasTexture }
interface MetalFinishSpec {
  readonly envMapIntensity: number;
  readonly bumpScale: number;
  readonly colorHex?: string;
  readonly roughness?: number;
  readonly metalness?: number;
}
interface ExtractedSubMesh {
  readonly name: string;
  readonly geometry: BufferGeometry;
  readonly material: Material | Material[];
  readonly renderOrder: number;
  readonly castShadow: boolean;
  readonly receiveShadow: boolean;
  readonly ownsGeometry: boolean;
}

interface MergeBucket {
  readonly material: Material;
  readonly meshName: string;
  readonly explicitName: boolean;
  readonly geometries: BufferGeometry[];
  readonly originalNames: string[];
  renderOrder: number;
  castShadow: boolean;
  receiveShadow: boolean;
}

const GLASS_RENDER_ORDER = 4;
const MAX_GLASS_OPACITY = 0.26;
const ENV_INTENSITY_CLAMP = 0.95;
const IDENTITY_EPSILON = 1e-5;
const IDENTITY_ELEMENTS = new Matrix4().elements;
const PALETTE_SLOTS = 64;

const METAL_FINISH_SPECS: Readonly<Record<string, MetalFinishSpec>> = {
  M_OiledIron: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.012, colorHex: "#1d2128", roughness: 0.46, metalness: 0.80 },
  M_DarkSteel: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.01, colorHex: "#2a303a", roughness: 0.40, metalness: 0.84 },
  M_PatinatedBrass: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.009, colorHex: "#8e6c38", roughness: 0.38, metalness: 0.86 },
  M_AgedBronze: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.011, colorHex: "#5f4627", roughness: 0.46, metalness: 0.82 },
  M_PolishedCopper: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.007, colorHex: "#9e5530", roughness: 0.30, metalness: 0.88 },
  M_PolishedBrass: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.006, colorHex: "#b28a46", roughness: 0.28, metalness: 0.90 },
  M_MachinedSteel: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.008 },
  M_VerdigrisBronze: { envMapIntensity: ENV_INTENSITY_CLAMP, bumpScale: 0.012, colorHex: "#325d56", roughness: 0.48, metalness: 0.68 },
};

const GLAZED_CERAMIC_NAMES = new Set<string>([
  "M_TurquoiseCeramic", "M_TurquoiseRim", "M_PorcelainIvory",
  "M_CrimsonTile", "M_CobaltTile", "M_WaterfallTeal",
]);

const GLASS_MATERIAL_NAMES = new Set<string>(["M_CoverGlass", "M_EmeraldGlass"]);

const SPECIAL_SHADER_MATERIALS = new Set<string>([
  "M_FilmFrames", "M_WaterfallTeal", "M_CoverGlass", "M_EmeraldGlass",
  "M_MoltenEdge", "M_AmberGlow", "M_TealGlow", "M_CelluloidAmber", "M_WeldArc",
]);

/** Clamped HDR emissive targets tuned for selective bloom (threshold 1.48). */
const EMISSIVE_CLAMP_INTENSITY: Readonly<Record<string, number>> = {
  M_MoltenEdge: 1.85,
  M_AmberGlow: 1.35,
  M_TealGlow: 1.05,
  M_CelluloidAmber: 1.0,
  M_EmeraldGlass: 0.45,
  M_WaterfallTeal: 0.55,
  M_WeldArc: 2.8,
};

const W07_REEL_ROTATING_NODES = new Set<string>([
  "ReelCopperCoil", "ReelBrassFlanges", "ReelPolishedBrass", "ReelBronzeTrim", "ReelSteelAxle",
]);

const W08_ARM_MOVING_NODES = new Set<string>([
  "WeldingBronzeArm", "WeldingPolishedBrassTip", "WeldingIvoryPolygons",
]);

/**
 * Shared 64-slot PBR palette encoding exact linear->sRGB baseColor plus
 * per-material roughness (G) and metalness (B) via standard `uv` lookup.
 * Consolidates all opaque non-emissive sub-meshes in a GLB into one draw call
 * while remaining 100% compatible with geometry splitters that copy `uv`.
 */
class SharedPbrPalette {
  private readonly colorData = new Uint8Array(PALETTE_SLOTS * 4);
  private readonly mrData = new Uint8Array(PALETTE_SLOTS * 4);
  private readonly slots = new Map<string, number>();
  private readonly tmpColor = new Color();
  private nextSlot = 0;

  readonly colorMap: DataTexture;
  readonly mrMap: DataTexture;
  readonly material: MeshStandardMaterial;

  constructor() {
    this.colorMap = new DataTexture(this.colorData, PALETTE_SLOTS, 1, RGBAFormat, UnsignedByteType);
    this.colorMap.colorSpace = SRGBColorSpace;
    this.colorMap.minFilter = NearestFilter;
    this.colorMap.magFilter = NearestFilter;
    this.colorMap.generateMipmaps = false;
    this.colorMap.needsUpdate = true;

    this.mrMap = new DataTexture(this.mrData, PALETTE_SLOTS, 1, RGBAFormat, UnsignedByteType);
    this.mrMap.colorSpace = NoColorSpace;
    this.mrMap.minFilter = NearestFilter;
    this.mrMap.magFilter = NearestFilter;
    this.mrMap.generateMipmaps = false;
    this.mrMap.needsUpdate = true;

    this.material = applyIndustrialSurfaceShader(
      new MeshStandardMaterial({
        name: "M_FactoryPbrPalette",
        color: 0xffffff,
        map: this.colorMap,
        roughness: 1.0,
        metalness: 1.0,
        roughnessMap: this.mrMap,
        metalnessMap: this.mrMap,
        vertexColors: true,
        envMapIntensity: ENV_INTENSITY_CLAMP,
      }),
    );
  }

  register(mat: MeshStandardMaterial): number {
    this.tmpColor.copy(mat.color).convertLinearToSRGB();
    const r = Math.max(0, Math.min(255, Math.round(this.tmpColor.r * 255)));
    const g = Math.max(0, Math.min(255, Math.round(this.tmpColor.g * 255)));
    const b = Math.max(0, Math.min(255, Math.round(this.tmpColor.b * 255)));
    const rough = Math.max(0, Math.min(255, Math.round(mat.roughness * 255)));
    const metal = Math.max(0, Math.min(255, Math.round(mat.metalness * 255)));
    const key = `${r}:${g}:${b}:${rough}:${metal}`;

    let slot = this.slots.get(key);
    if (slot === undefined) {
      slot = Math.min(this.nextSlot, PALETTE_SLOTS - 1);
      if (this.nextSlot < PALETTE_SLOTS) this.nextSlot += 1;
      const off = slot * 4;
      this.colorData[off] = r;
      this.colorData[off + 1] = g;
      this.colorData[off + 2] = b;
      this.colorData[off + 3] = 255;
      this.mrData[off] = 255;
      this.mrData[off + 1] = rough;
      this.mrData[off + 2] = metal;
      this.mrData[off + 3] = 255;
      this.colorMap.needsUpdate = true;
      this.mrMap.needsUpdate = true;
      this.slots.set(key, slot);
    }
    return (slot + 0.5) / PALETTE_SLOTS;
  }

  dispose(): void {
    this.material.dispose();
    this.colorMap.dispose();
    this.mrMap.dispose();
    this.slots.clear();
  }
}

function configureMicroTexture(canvas: HTMLCanvasElement): CanvasTexture {
  const texture = new CanvasTexture(canvas);
  texture.wrapS = texture.wrapT = RepeatWrapping;
  texture.repeat.set(3, 3);
  texture.colorSpace = NoColorSpace;
  texture.minFilter = LinearMipmapLinearFilter;
  texture.magFilter = LinearFilter;
  texture.anisotropy = 4;
  return texture;
}

/** Synthesize subtle tileable brushed-metal bump and roughness maps once per kit. */
function createBrushedMetalMaps(size = 256): BrushedMetalMaps | null {
  if (typeof document === "undefined") return null;
  const bumpCanvas = document.createElement("canvas");
  const roughCanvas = document.createElement("canvas");
  bumpCanvas.width = bumpCanvas.height = roughCanvas.width = roughCanvas.height = size;
  const bumpCtx = bumpCanvas.getContext("2d");
  const roughCtx = roughCanvas.getContext("2d");
  if (!bumpCtx || !roughCtx) return null;

  const streaks = noiseField(size, 401, 24, 3, 10);
  const grain = noiseField(size, 409, 12, 4, 2);
  const bumpData = bumpCtx.createImageData(size, size);
  const roughData = roughCtx.createImageData(size, size);

  for (let i = 0; i < size * size; i += 1) {
    const height = Math.min(1, Math.max(0, streaks[i] * 0.58 + grain[i] * 0.42));
    const bumpByte = Math.round(height * 255);
    const roughByte = Math.round((0.78 + (1 - height) * 0.22) * 255);
    const offset = i * 4;
    bumpData.data[offset] = bumpData.data[offset + 1] = bumpData.data[offset + 2] = bumpByte;
    bumpData.data[offset + 3] = 255;
    roughData.data[offset] = roughData.data[offset + 1] = roughData.data[offset + 2] = roughByte;
    roughData.data[offset + 3] = 255;
  }

  bumpCtx.putImageData(bumpData, 0, 0);
  roughCtx.putImageData(roughData, 0, 0);
  return { bumpMap: configureMicroTexture(bumpCanvas), roughnessMap: configureMicroTexture(roughCanvas) };
}

function isIdentityMatrix(matrix: Matrix4): boolean {
  const e = matrix.elements;
  for (let i = 0; i < 16; i += 1) {
    if (Math.abs(e[i] - IDENTITY_ELEMENTS[i]) > IDENTITY_EPSILON) return false;
  }
  return true;
}

function enhanceMaterial(material: Material, maps: BrushedMetalMaps | null): boolean {
  const name = material.name;
  const isGlass = GLASS_MATERIAL_NAMES.has(name) || material.transparent;

  if (material instanceof MeshStandardMaterial) {
    const metalSpec = METAL_FINISH_SPECS[name];
    if (metalSpec) {
      if (metalSpec.colorHex !== undefined) material.color.set(metalSpec.colorHex);
      if (metalSpec.roughness !== undefined) material.roughness = metalSpec.roughness;
      if (metalSpec.metalness !== undefined) material.metalness = metalSpec.metalness;
      material.envMapIntensity = metalSpec.envMapIntensity;
      if (maps) {
        if (!material.roughnessMap) material.roughnessMap = maps.roughnessMap;
        if (!material.bumpMap) {
          material.bumpMap = maps.bumpMap;
          material.bumpScale = metalSpec.bumpScale;
        }
      }
      material.needsUpdate = true;
    } else if (GLAZED_CERAMIC_NAMES.has(name)) {
      if (name === "M_TurquoiseCeramic") {
        material.color.set("#1fa89e");
        material.roughness = 0.20;
        material.metalness = 0.08;
      }
      material.envMapIntensity = ENV_INTENSITY_CLAMP;
      material.needsUpdate = true;
    } else {
      material.envMapIntensity = Math.min(material.envMapIntensity, ENV_INTENSITY_CLAMP);
    }

    const clampedEmissive = EMISSIVE_CLAMP_INTENSITY[name];
    if (clampedEmissive !== undefined) {
      material.emissiveIntensity = clampedEmissive;
      material.needsUpdate = true;
    }

    const isEmissive =
      clampedEmissive !== undefined ||
      (material.emissiveIntensity > 0 &&
        (material.emissive.r + material.emissive.g + material.emissive.b) > 0.001);
    if (!isGlass && !isEmissive && !SPECIAL_SHADER_MATERIALS.has(name)) {
      applyIndustrialSurfaceShader(material);
    }
  }

  if (isGlass) {
    material.transparent = true;
    material.depthWrite = false;
    material.opacity = Math.min(material.opacity, MAX_GLASS_OPACITY);
    if (material instanceof MeshStandardMaterial) {
      material.envMapIntensity = ENV_INTENSITY_CLAMP;
    }
    material.needsUpdate = true;
  }

  return isGlass;
}

function enhanceTemplate(root: Group, maps: BrushedMetalMaps | null): void {
  root.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    const materials = Array.isArray(node.material) ? node.material : [node.material];
    let hasGlass = false;
    for (const mat of materials) {
      if (enhanceMaterial(mat, maps)) hasGlass = true;
    }
    if (hasGlass) node.renderOrder = GLASS_RENDER_ORDER;
  });
}

function isPaletteEligible(mat: Material): mat is MeshStandardMaterial {
  if (!(mat instanceof MeshStandardMaterial)) return false;
  if (mat.transparent || mat.map !== null) return false;
  if (SPECIAL_SHADER_MATERIALS.has(mat.name)) return false;
  if (mat.emissiveIntensity > 0 && (mat.emissive.r + mat.emissive.g + mat.emissive.b) > 0.001) return false;
  return true;
}

function normalizeMeshGeometry(source: BufferGeometry, matrix: Matrix4, paletteU: number | null): BufferGeometry {
  const geo = source.index ? source.toNonIndexed() : source.clone();
  if (!isIdentityMatrix(matrix)) geo.applyMatrix4(matrix);
  if (!geo.getAttribute("normal")) geo.computeVertexNormals();

  const srcColor = geo.getAttribute("color") as BufferAttribute | undefined;
  for (const attr of Object.keys(geo.attributes)) {
    if (attr !== "position" && attr !== "normal" && attr !== "uv" && attr !== "color") geo.deleteAttribute(attr);
  }

  const count = geo.getAttribute("position")?.count ?? 0;
  if (paletteU !== null) {
    const uvs = new Float32Array(count * 2);
    for (let i = 0; i < count; i += 1) {
      uvs[i * 2] = paletteU;
      uvs[i * 2 + 1] = 0.5;
    }
    geo.setAttribute("uv", new Float32BufferAttribute(uvs, 2));
  } else if (!geo.getAttribute("uv")) {
    geo.setAttribute("uv", new Float32BufferAttribute(new Float32Array(count * 2), 2));
  }

  // Always emit normalized Float32 RGB vertex color (preserving Blender-baked COLOR_0 AO or defaulting to white).
  const colors = new Float32Array(count * 3);
  if (srcColor && srcColor.count === count) {
    for (let i = 0; i < count; i += 1) {
      const b = i * 3;
      colors[b] = srcColor.getX(i);
      colors[b + 1] = srcColor.getY(i);
      colors[b + 2] = srcColor.getZ(i);
    }
  } else {
    colors.fill(1);
  }
  geo.setAttribute("color", new Float32BufferAttribute(colors, 3));
  geo.morphAttributes = {};
  return geo;
}

interface BucketClassification {
  readonly key: string;
  readonly meshName: string;
  readonly explicitName: boolean;
  readonly usePalette: boolean;
}

function classifyForMerge(assetKey: GlbAssetKey, nodeName: string, mat: Material): BucketClassification {
  const matName = mat.name || mat.uuid;
  if (!isPaletteEligible(mat)) {
    return { key: `mat:${matName}`, meshName: matName, explicitName: false, usePalette: false };
  }

  if (assetKey === "w01_curly_brace" && (nodeName.includes("CurlyBrace_Iron") || nodeName.includes("CurlyBrace_DarkRim"))) {
    return { key: "pin:CurlyBrace_Iron", meshName: "CurlyBrace_Iron", explicitName: true, usePalette: true };
  }
  if (assetKey === "w04_glass_chart") {
    if (nodeName.includes("copper")) return { key: `pin:${nodeName}`, meshName: nodeName, explicitName: true, usePalette: false };
    if (nodeName.includes("brass")) return { key: "pin:w04_glass_chart_brass", meshName: "w04_glass_chart_brass", explicitName: true, usePalette: true };
  }
  if (assetKey === "w04_diamond_saw" && nodeName.includes("steel_bright")) {
    return { key: `pin:${nodeName}`, meshName: nodeName, explicitName: true, usePalette: false };
  }
  if (assetKey === "w05_wave_stamper" && (nodeName.includes("steel_bright") || nodeName.includes("copper"))) {
    return { key: `pin:${nodeName}`, meshName: nodeName, explicitName: true, usePalette: false };
  }
  if (assetKey === "w06_muse_head" && nodeName.startsWith("MuseBeads_")) {
    return { key: `pin:${nodeName}`, meshName: nodeName, explicitName: true, usePalette: false };
  }
  if (assetKey === "w07_cinema_reel" && W07_REEL_ROTATING_NODES.has(nodeName)) {
    return { key: "pin:ReelCopperCoil", meshName: "ReelCopperCoil", explicitName: true, usePalette: true };
  }
  if (assetKey === "w08_welding_arm" && W08_ARM_MOVING_NODES.has(nodeName)) {
    return { key: "pin:WeldingBronzeArm", meshName: "WeldingBronzeArm", explicitName: true, usePalette: true };
  }

  return { key: "palette:opaque", meshName: "M_FactoryPbrPalette", explicitName: false, usePalette: true };
}

/**
 * Bakes local matrices and merges child meshes by PBR palette/material bucket
 * into minimal draw calls while preserving workshop-referenced and special
 * shader sub-meshes (`M_FilmFrames`, `M_WaterfallTeal`, glass, emissives).
 */
function mergeTemplateByMaterial(assetKey: GlbAssetKey, root: Group, palette: SharedPbrPalette): void {
  root.updateMatrixWorld(true);
  const invRoot = new Matrix4().copy(root.matrixWorld).invert();
  const localMatrix = new Matrix4();

  const sourceMeshes: Mesh[] = [];
  root.traverse((node) => {
    if (node instanceof Mesh) sourceMeshes.push(node);
  });
  if (sourceMeshes.length === 0) return;

  const buckets = new Map<string, MergeBucket>();
  const oldGeometries = new Set<BufferGeometry>();
  const oldMaterials = new Set<Material>();
  const keptMaterials = new Set<Material>([palette.material]);
  const passthrough: Mesh[] = [];

  for (const mesh of sourceMeshes) {
    oldGeometries.add(mesh.geometry);
    if (Array.isArray(mesh.material)) {
      // Preserve multi-material meshes verbatim to avoid breaking group indices.
      for (const m of mesh.material) keptMaterials.add(m);
      passthrough.push(mesh);
      continue;
    }

    const mat = mesh.material;
    oldMaterials.add(mat);
    const info = classifyForMerge(assetKey, mesh.name, mat);
    localMatrix.multiplyMatrices(invRoot, mesh.matrixWorld);

    const paletteU = info.usePalette && mat instanceof MeshStandardMaterial ? palette.register(mat) : null;
    const targetMat: Material = paletteU !== null ? palette.material : mat;
    keptMaterials.add(targetMat);

    const normalized = normalizeMeshGeometry(mesh.geometry, localMatrix, paletteU);
    let bucket = buckets.get(info.key);
    if (!bucket) {
      bucket = {
        material: targetMat,
        meshName: info.meshName,
        explicitName: info.explicitName,
        geometries: [],
        originalNames: [],
        renderOrder: mesh.renderOrder,
        castShadow: mesh.castShadow,
        receiveShadow: mesh.receiveShadow,
      };
      buckets.set(info.key, bucket);
    }
    bucket.geometries.push(normalized);
    bucket.originalNames.push(mesh.name);
    bucket.renderOrder = Math.max(bucket.renderOrder, mesh.renderOrder);
    bucket.castShadow = bucket.castShadow || mesh.castShadow;
    bucket.receiveShadow = bucket.receiveShadow || mesh.receiveShadow;
  }

  root.clear();
  for (const mesh of passthrough) root.add(mesh);

  for (const bucket of buckets.values()) {
    let merged: BufferGeometry | null;
    if (bucket.geometries.length === 1) {
      merged = bucket.geometries[0];
    } else {
      merged = mergeGeometries(bucket.geometries, false);
      for (const geo of bucket.geometries) geo.dispose();
    }
    if (!merged) continue;
    merged.computeBoundingBox();
    merged.computeBoundingSphere();

    const finalMesh = new Mesh(merged, bucket.material);
    finalMesh.name = bucket.explicitName
      ? bucket.meshName
      : (bucket.originalNames.length === 1 && bucket.originalNames[0] ? bucket.originalNames[0] : bucket.meshName);
    finalMesh.renderOrder = bucket.renderOrder;
    finalMesh.castShadow = bucket.castShadow;
    finalMesh.receiveShadow = bucket.receiveShadow;
    root.add(finalMesh);
  }

  for (const geo of oldGeometries) {
    if (!passthrough.some((m) => m.geometry === geo)) geo.dispose();
  }
  for (const mat of oldMaterials) {
    if (!keptMaterials.has(mat)) mat.dispose();
  }
}

function disposeTemplateGroup(root: Group, sharedMaterial?: Material): void {
  const geometries = new Set<BufferGeometry>();
  const materials = new Set<Material>();
  root.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    geometries.add(node.geometry);
    if (Array.isArray(node.material)) {
      for (const mat of node.material) {
        if (mat !== sharedMaterial) materials.add(mat);
      }
    } else if (node.material !== sharedMaterial) {
      materials.add(node.material);
    }
  });
  for (const geometry of geometries) geometry.dispose();
  for (const material of materials) material.dispose();
}

export class GlbKit {
  private readonly templates = new Map<GlbAssetKey, Group>();
  private readonly partsCache = new Map<GlbAssetKey, ExtractedSubMesh[]>();
  private readonly stamped: InstancedMesh[] = [];
  private readonly palette = new SharedPbrPalette();
  private metalMaps: BrushedMetalMaps | null = null;
  private loadPromise: Promise<void> | null = null;
  private ready = false;
  private disposed = false;

  /**
   * Concurrently load all 40 factory GLB templates, apply PBR/glass/emissive
   * clamping, and merge sub-meshes by material bucket for low draw calls.
   */
  loadAll(onProgress?: (loaded: number, total: number) => void): Promise<void> {
    if (this.disposed) return Promise.resolve();
    if (this.ready) {
      onProgress?.(GLB_ASSET_KEYS.length, GLB_ASSET_KEYS.length);
      return Promise.resolve();
    }
    if (this.loadPromise) return this.loadPromise;

    if (!this.metalMaps) this.metalMaps = createBrushedMetalMaps(256);

    const loader = new GLTFLoader();
    const total = GLB_ASSET_KEYS.length;
    let loaded = 0;

    const tasks = GLB_ASSET_KEYS.map(async (key) => {
      try {
        const gltf = await loader.loadAsync(GLB_ASSET_URLS[key]);
        if (this.disposed) {
          disposeTemplateGroup(gltf.scene, this.palette.material);
          return;
        }
        gltf.scene.name = key;
        enhanceTemplate(gltf.scene, this.metalMaps);
        mergeTemplateByMaterial(key, gltf.scene, this.palette);
        gltf.scene.updateMatrixWorld(true);
        this.templates.set(key, gltf.scene);
      } catch (error) {
        console.warn(`factory: failed to load GLB "${key}"`, error);
      } finally {
        loaded += 1;
        if (!this.disposed) onProgress?.(loaded, total);
      }
    });

    this.loadPromise = Promise.all(tasks).then(() => {
      if (!this.disposed) this.ready = true;
    });
    return this.loadPromise;
  }

  /** True once `loadAll()` has completed and the kit has not been disposed. */
  isReady(): boolean {
    return this.ready && !this.disposed;
  }

  /** True if a specific GLB template was loaded successfully. */
  has(key: GlbAssetKey): boolean {
    return this.templates.has(key);
  }

  /**
   * Return a clean deep hierarchy clone of the template sharing base GPU
   * geometries and materials. Returns an empty named `Group` if unavailable.
   */
  clone(key: GlbAssetKey): Group {
    const template = this.templates.get(key);
    if (!template) {
      const fallback = new Group();
      fallback.name = key;
      return fallback;
    }
    const copy = template.clone(true);
    copy.name = key;
    return copy;
  }

  /**
   * Stamp a template GLB across `matrices` using one `InstancedMesh` per unique
   * merged sub-mesh (with each sub-mesh's local node transform baked cleanly).
   */
  stampInstanced(
    key: GlbAssetKey,
    matrices: readonly Matrix4[],
    parent: Group,
    name?: string,
  ): InstancedMesh[] {
    if (matrices.length === 0 || this.disposed) return [];
    const parts = this.getExtractedParts(key);
    if (parts.length === 0) return [];

    const prefix = name ?? key;
    const created: InstancedMesh[] = [];
    const count = matrices.length;

    for (let p = 0; p < parts.length; p += 1) {
      const part = parts[p];
      const instanced = new InstancedMesh(part.geometry, part.material, count);
      instanced.name = `${prefix}:${part.name}`;
      instanced.renderOrder = part.renderOrder;
      instanced.castShadow = part.castShadow;
      instanced.receiveShadow = part.receiveShadow;
      for (let i = 0; i < count; i += 1) instanced.setMatrixAt(i, matrices[i]);
      instanced.instanceMatrix.needsUpdate = true;
      instanced.computeBoundingBox();
      instanced.computeBoundingSphere();
      parent.add(instanced);
      created.push(instanced);
      this.stamped.push(instanced);
    }
    return created;
  }

  /** Release all cached template geometries, baked buffers, materials, and maps. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.ready = false;

    for (const instanced of this.stamped) instanced.dispose();
    this.stamped.length = 0;

    for (const parts of this.partsCache.values()) {
      for (const part of parts) {
        if (part.ownsGeometry) part.geometry.dispose();
      }
    }
    this.partsCache.clear();

    for (const template of this.templates.values()) disposeTemplateGroup(template, this.palette.material);
    this.templates.clear();

    this.palette.dispose();
    if (this.metalMaps) {
      this.metalMaps.bumpMap.dispose();
      this.metalMaps.roughnessMap.dispose();
      this.metalMaps = null;
    }
    this.loadPromise = null;
  }

  private getExtractedParts(key: GlbAssetKey): ExtractedSubMesh[] {
    const cached = this.partsCache.get(key);
    if (cached) return cached;
    const template = this.templates.get(key);
    if (!template) return [];

    template.updateMatrixWorld(true);
    const invRoot = new Matrix4().copy(template.matrixWorld).invert();
    const localMatrix = new Matrix4();
    const parts: ExtractedSubMesh[] = [];
    let index = 0;

    template.traverse((node) => {
      if (!(node instanceof Mesh)) return;
      localMatrix.multiplyMatrices(invRoot, node.matrixWorld);
      let geometry = node.geometry;
      let ownsGeometry = false;
      if (!isIdentityMatrix(localMatrix)) {
        geometry = node.geometry.clone();
        geometry.applyMatrix4(localMatrix);
        geometry.computeBoundingBox();
        geometry.computeBoundingSphere();
        ownsGeometry = true;
      }
      parts.push({
        name: node.name || `part_${index}`,
        geometry,
        material: node.material,
        renderOrder: node.renderOrder,
        castShadow: node.castShadow,
        receiveShadow: node.receiveShadow,
        ownsGeometry,
      });
      index += 1;
    });

    this.partsCache.set(key, parts);
    return parts;
  }
}
