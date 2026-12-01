import {
  AdditiveBlending, Color, DoubleSide, MeshBasicMaterial, MeshStandardMaterial, Vector2,
  type CanvasTexture, type Material, type Texture,
} from "three";

import { paintBelt, paintGlow, paintGrating, paintHaze, paintHazard, paintMolten, paintSurface, type SurfaceMaps } from "./textures";

/**
 * Every material of the Factory, made once and shared by all machines.
 *
 * The palette is the art direction's: soot-dark bronze and black iron lit warm
 * from below, rust in the hollows, and hot metal as the only bright colour.
 * Signal colours (an order's own hue, pass and fail lamps) are unlit, so they
 * read the same in haze and in shadow.
 */

export type MaterialKey =
  | "bronze" | "bronzeDark" | "brass" | "iron" | "steel" | "chrome" | "rust" | "rock"
  | "grate" | "hazard" | "belt" | "molten" | "lamp" | "glassDark";

export interface FactoryMaterials {
  solid: Record<MaterialKey, Material>;
  /** One tile of belt in metres, for matching a belt's scroll to its speed. */
  beltTileM: number;
  beltTexture: CanvasTexture;
  moltenTexture: CanvasTexture;
  glowTexture: CanvasTexture;
  hazeTextures: CanvasTexture[];
  dispose: () => void;
}

/** Surface texture repeats once per this many metres. */
export const TEXTURE_TILE_M = 2.4;

function metal(maps: SurfaceMaps, metalness: number, roughness: number, relief: number, tint = "#ffffff"): MeshStandardMaterial {
  return new MeshStandardMaterial({
    map: maps.map,
    roughnessMap: maps.roughnessMap,
    metalnessMap: maps.roughnessMap,
    normalMap: maps.normalMap,
    normalScale: new Vector2(relief, relief),
    metalness,
    roughness,
    color: new Color(tint),
    envMapIntensity: 0.9,
  });
}

export function createMaterials(textureSize: number): FactoryMaterials {
  const made: Texture[] = [];
  const keep = (maps: SurfaceMaps) => { made.push(maps.map, maps.roughnessMap, maps.normalMap); return maps; };

  const bronzeMaps = keep(paintSurface({
    seed: 11, dark: [30, 22, 16], light: [132, 94, 56], stain: [18, 15, 13], stainAmount: 0.3,
    roughLow: 0.34, roughHigh: 0.8, relief: 2.6, cells: 10, streak: 9,
  }, textureSize));
  const ironMaps = keep(paintSurface({
    seed: 29, dark: [12, 11, 11], light: [62, 56, 52], stain: [74, 34, 16], stainAmount: 0.3,
    roughLow: 0.5, roughHigh: 0.95, relief: 3.8, cells: 6, streak: 5,
  }, textureSize));
  const steelMaps = keep(paintSurface({
    seed: 37, dark: [58, 56, 55], light: [170, 164, 156], stain: [40, 30, 24], stainAmount: 0.22,
    roughLow: 0.18, roughHigh: 0.55, relief: 1.6, cells: 9, streak: 10,
  }, textureSize));
  const rustMaps = keep(paintSurface({
    seed: 53, dark: [44, 18, 9], light: [140, 62, 26], stain: [20, 14, 12], stainAmount: 0.35,
    roughLow: 0.75, roughHigh: 1, relief: 4.5, cells: 7,
  }, textureSize));
  const rockMaps = keep(paintSurface({
    seed: 71, dark: [14, 9, 8], light: [70, 44, 34], stain: [8, 6, 6], stainAmount: 0.4,
    roughLow: 0.85, roughHigh: 1, relief: 6, cells: 3,
  }, textureSize));

  const grating = paintGrating(textureSize / 2);
  const hazard = paintHazard(textureSize / 2);
  const belt = paintBelt(textureSize / 2);
  const molten = paintMolten(textureSize / 2);
  const glow = paintGlow(128);
  const hazes = [paintHaze(256, 3), paintHaze(256, 19), paintHaze(256, 31)];
  made.push(grating, hazard, belt, molten, glow, ...hazes);

  const solid: Record<MaterialKey, Material> = {
    bronze: metal(bronzeMaps, 0.9, 0.9, 0.9),
    bronzeDark: metal(bronzeMaps, 0.85, 1, 1.1, "#8a7460"),
    brass: metal(steelMaps, 1, 0.75, 0.5, "#d9a04a"),
    iron: metal(ironMaps, 0.7, 1, 1.1),
    steel: metal(steelMaps, 0.95, 0.9, 0.6),
    chrome: metal(steelMaps, 0.95, 0.78, 0.25, "#b9b1a4"),
    rust: metal(rustMaps, 0.35, 1, 1.2),
    rock: new MeshStandardMaterial({
      map: rockMaps.map, normalMap: rockMaps.normalMap, normalScale: new Vector2(1.6, 1.6),
      roughness: 1, metalness: 0, envMapIntensity: 0.15,
    }),
    grate: new MeshStandardMaterial({
      map: grating, alphaTest: 0.5, side: DoubleSide, metalness: 0.6, roughness: 0.75, envMapIntensity: 0.35,
    }),
    hazard: new MeshStandardMaterial({ map: hazard, metalness: 0.4, roughness: 0.7 }),
    belt: new MeshStandardMaterial({ map: belt, metalness: 0.05, roughness: 0.9 }),
    molten: new MeshBasicMaterial({ map: molten, color: new Color(2.1, 1.2, 0.65), toneMapped: false }),
    lamp: new MeshBasicMaterial({ color: new Color(1.9, 1.25, 0.6), toneMapped: false }),
    glassDark: new MeshStandardMaterial({ color: "#0b0908", metalness: 0.2, roughness: 0.15, envMapIntensity: 1.2 }),
  };

  return {
    solid,
    beltTileM: 1,
    beltTexture: belt,
    moltenTexture: molten,
    glowTexture: glow,
    hazeTextures: hazes,
    dispose: () => {
      for (const texture of made) texture.dispose();
      for (const material of Object.values(solid)) material.dispose();
    },
  };
}

/** An unlit signal colour that blooms: lamps, an order's stripe, a console's light. */
export function signalMaterial(colour: Color | string, strength = 1.6): MeshBasicMaterial {
  const base = new Color(colour);
  return new MeshBasicMaterial({ color: base.multiplyScalar(strength), toneMapped: false });
}

/** A see-through glow sheet (pour stream halo, lamp cone, haze). */
export function glowSheetMaterial(texture: Texture, colour: string, opacity: number): MeshBasicMaterial {
  return new MeshBasicMaterial({
    map: texture, color: new Color(colour), transparent: true, opacity, depthWrite: false,
    blending: AdditiveBlending, side: DoubleSide, toneMapped: false, fog: false,
  });
}

/** An order's own colour from its place on the colour wheel: bright enough to read in haze. */
export function orderColour(hue: number): Color {
  return new Color().setHSL(hue, 0.82, 0.58);
}
