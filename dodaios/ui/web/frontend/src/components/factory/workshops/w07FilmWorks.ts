import {
  AdditiveBlending, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, ClampToEdgeWrapping,
  Color, ConeGeometry, CylinderGeometry, DoubleSide, Group, InstancedMesh, Matrix4, Mesh,
  MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, PointLight, Quaternion, RepeatWrapping,
  ShaderMaterial, SRGBColorSpace, TorusGeometry, Vector3, type Material, type Object3D,
} from "three";

import type { FactoryOrder } from "../data/orders";
import type { OrderWorkshopRouting } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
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

const FILM_TEX_W = 2048;
const FILM_TEX_H = 512;
const FRAME_COUNT = 4;
const FRAME_W = FILM_TEX_W / FRAME_COUNT;
const BORDER_H = 70;
const DIVIDER_PAD = 18;

const BEAM_VERT = `varying vec2 vUv; void main(){ vUv=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0); }`;
const BEAM_FRAG = `
uniform vec3 uColor; uniform float uOpacity; varying vec2 vUv;
void main(){
  float along = smoothstep(0.0,0.16,vUv.y)*smoothstep(1.0,0.12,vUv.y);
  float edge = pow(sin(clamp(vUv.x,0.0,1.0)*3.14159265),0.85);
  gl_FragColor = vec4(uColor*0.78, along*(0.38+0.62*edge)*uOpacity);
}`;

const FILM_RIBBON_FRAG = `
uniform sampler2D uMap;
uniform float uScrollOffset;
uniform float uBacklight;
varying vec2 vUv;
void main() {
  vec2 sampleUv = vec2(fract(vUv.x - uScrollOffset), clamp(vUv.y, 0.001, 0.999));
  vec4 texel = texture2D(uMap, sampleUv);
  float leftPunch = exp(-vUv.x * 2.35) * 0.34;
  float rightGold = exp(-(1.0 - vUv.x) * 2.6) * 0.22;
  vec3 tint = vec3(1.0 + leftPunch * 0.92 + rightGold * 1.15, 1.0 + leftPunch * 0.96 + rightGold * 0.72, 1.0 + leftPunch * 1.12 + rightGold * 0.24);
  gl_FragColor = vec4(texel.rgb * tint * uBacklight, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`;

function detNoise(seed: number): number {
  const s = Math.sin(seed * 127.1 + 311.7) * 43758.5453123;
  return s - Math.floor(s);
}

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

function drawRoundedRectPath(
  ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number,
): void {
  const rr = Math.min(r, w * 0.5, h * 0.5);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.lineTo(x + w - rr, y); ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
  ctx.lineTo(x + w, y + h - rr); ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
  ctx.lineTo(x + rr, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
  ctx.lineTo(x, y + rr); ctx.quadraticCurveTo(x, y, x + rr, y);
  ctx.closePath();
}

function fillSoftOval(
  ctx: CanvasRenderingContext2D, cx: number, cy: number, rx: number, ry: number,
  gx: number, gy: number, gr: number, stops: readonly (readonly [number, string])[],
): void {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(1, ry / rx);
  const g = ctx.createRadialGradient(gx, gy, 3, 0, 0, gr);
  for (const [stop, color] of stops) g.addColorStop(stop, color);
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(0, 0, rx, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

function drawDisc(ctx: CanvasRenderingContext2D, x: number, y: number, r: number, fill: string): void {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
}

/** Paints rich cerulean-cobalt sky (#1b529e -> #68a8e8) and sunlit painterly cumulus clouds. */
function paintSkyAndClouds(
  ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, frameIdx: number,
): void {
  const skyGrad = ctx.createLinearGradient(0, y, 0, y + h);
  skyGrad.addColorStop(0.0, "#1b529e");
  skyGrad.addColorStop(0.36, "#2d6ec0");
  skyGrad.addColorStop(0.72, "#5192dc");
  skyGrad.addColorStop(1.0, "#7ab6ee");
  ctx.fillStyle = skyGrad;
  ctx.fillRect(x, y, w, h);

  const drift = frameIdx * 18;
  const cirrusStops: readonly (readonly [number, string])[] = [
    [0.0, "rgba(255,244,224,0.30)"], [0.55, "rgba(204,224,246,0.14)"], [1.0, "rgba(104,168,232,0)"],
  ];
  for (let i = 0; i < 6; i += 1) {
    const cx = x + ((i * 92 + drift * 0.7 + detNoise(i * 13.7 + frameIdx) * 35) % (w + 60)) - 30;
    const cy = y + 48 + detNoise(i * 7.3) * 95;
    const rx = 58 + detNoise(i * 19.1) * 48;
    fillSoftOval(ctx, cx, cy, rx, 14 + detNoise(i * 5.9) * 14, 0, 0, rx, cirrusStops);
  }

  const puffs: readonly [number, number, number, number][] = [
    [0.08, 0.86, 84, 52], [0.24, 0.79, 96, 62], [0.42, 0.88, 92, 56],
    [0.58, 0.80, 102, 64], [0.76, 0.74, 96, 66], [0.92, 0.82, 88, 56],
    [0.16, 0.94, 86, 46], [0.48, 0.95, 98, 48], [0.84, 0.92, 92, 52],
  ];
  const shadowStops: readonly (readonly [number, string])[] = [
    [0.0, "rgba(88,112,152,0.58)"], [0.65, "rgba(108,136,178,0.28)"], [1.0, "rgba(108,136,178,0)"],
  ];
  const crownStops: readonly (readonly [number, string])[] = [
    [0.0, "rgba(255,248,234,0.92)"], [0.45, "rgba(232,235,240,0.72)"],
    [0.78, "rgba(176,194,220,0.28)"], [1.0, "rgba(150,180,220,0)"],
  ];
  for (const [pu, pv, rx, ry] of puffs) {
    const cx = x + ((pu * w + drift * 0.45) % (w + 40)) - 20;
    fillSoftOval(ctx, cx, y + pv * h + 14, rx, ry, 0, 6, rx, shadowStops);
  }
  for (const [pu, pv, rx, ry] of puffs) {
    const cx = x + ((pu * w + drift * 0.45) % (w + 40)) - 20;
    fillSoftOval(ctx, cx, y + pv * h, rx, ry, -rx * 0.14, -rx * 0.24, rx * 0.94, crownStops);
  }
}

/** Draws a single sculpted curved ivory-and-brass feather blade with shaded shaft. */
function drawSculptedFeather(
  ctx: CanvasRenderingContext2D,
  bx: number, by: number, angle: number, length: number, width: number, curve: number, dim: number,
): void {
  ctx.save();
  ctx.translate(bx, by);
  ctx.rotate(angle);
  const grad = ctx.createLinearGradient(0, -width * 0.6, length, width * 0.6);
  const hi = Math.round(248 * dim), mid = Math.round(218 * dim), lo = Math.round(142 * dim);
  grad.addColorStop(0.0, `rgb(${hi},${Math.round(hi * 0.96)},${Math.round(hi * 0.88)})`);
  grad.addColorStop(0.55, `rgb(${mid},${Math.round(mid * 0.95)},${Math.round(mid * 0.84)})`);
  grad.addColorStop(1.0, `rgb(${lo},${Math.round(lo * 0.91)},${Math.round(lo * 0.78)})`);

  ctx.beginPath();
  ctx.moveTo(0, -width * 0.34);
  ctx.bezierCurveTo(length * 0.36, -width * 0.82 + curve * 0.4, length * 0.78, -width * 0.56 + curve, length, curve * 0.9);
  ctx.bezierCurveTo(length * 0.76, width * 0.66 + curve * 0.9, length * 0.34, width * 0.72 + curve * 0.35, 0, width * 0.34);
  ctx.closePath();
  ctx.fillStyle = grad; ctx.fill();
  ctx.strokeStyle = "rgba(44,32,22,0.72)"; ctx.lineWidth = 1.45; ctx.stroke();

  ctx.beginPath();
  ctx.moveTo(3, 0);
  ctx.quadraticCurveTo(length * 0.52, curve * 0.52, length * 0.91, curve * 0.84);
  ctx.strokeStyle = "rgba(164,122,62,0.62)"; ctx.lineWidth = 1.15; ctx.stroke();
  ctx.restore();
}

/** Draws an articulated feathered ivory-and-brass mechanical wing with shoulder & elbow gears. */
function drawFeatheredWing(
  ctx: CanvasRenderingContext2D,
  sx: number, sy: number, baseAngle: number, span: number, sweepSign: number, isFar: boolean,
): void {
  const dim = isFar ? 0.80 : 1.0;
  const elbowX = sx + Math.cos(baseAngle) * (span * 0.44);
  const elbowY = sy + Math.sin(baseAngle) * (span * 0.44);
  const tipAngle = baseAngle + sweepSign * 0.24;
  const wristX = elbowX + Math.cos(tipAngle) * (span * 0.38);
  const wristY = elbowY + Math.sin(tipAngle) * (span * 0.38);

  for (let i = 0; i < 11; i += 1) {
    const t = i / 10;
    const rootX = t < 0.48 ? sx + (elbowX - sx) * (t / 0.48) : elbowX + (wristX - elbowX) * ((t - 0.48) / 0.52);
    const rootY = t < 0.48 ? sy + (elbowY - sy) * (t / 0.48) : elbowY + (wristY - elbowY) * ((t - 0.48) / 0.52);
    const fanAngle = baseAngle + sweepSign * (-0.52 + t * 0.88) + (isFar ? 0.08 : 0.0);
    const fLen = span * (0.42 + 0.40 * Math.sin(t * Math.PI * 0.78 + 0.18));
    drawSculptedFeather(ctx, rootX, rootY, fanAngle, fLen, 14.5 - t * 3.8, sweepSign * (8.5 - t * 4.5), dim * (0.88 + 0.12 * t));
  }
  for (let c = 0; c < 6; c += 1) {
    const t = c / 5;
    drawSculptedFeather(
      ctx, sx + (wristX - sx) * (t * 0.86), sy + (wristY - sy) * (t * 0.86),
      baseAngle + sweepSign * (-0.28 + t * 0.44), span * (0.28 - t * 0.08), 11.5, sweepSign * 3.5, dim * 1.02,
    );
  }

  ctx.save();
  ctx.lineCap = "round";
  ctx.strokeStyle = isFar ? "#6d4d24" : "#9c7032"; ctx.lineWidth = isFar ? 4.5 : 5.8;
  ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(elbowX, elbowY); ctx.lineTo(wristX, wristY); ctx.stroke();
  ctx.strokeStyle = isFar ? "#aa8038" : "#dfb158"; ctx.lineWidth = 2.0;
  ctx.beginPath(); ctx.moveTo(sx, sy - 1); ctx.lineTo(elbowX, elbowY - 1); ctx.lineTo(wristX, wristY - 1); ctx.stroke();

  const drawJoint = (jx: number, jy: number, rad: number): void => {
    drawDisc(ctx, jx, jy, rad, "#4d3518");
    drawDisc(ctx, jx, jy, rad * 0.78, isFar ? "#a87c34" : "#d8a64c");
    drawDisc(ctx, jx, jy, rad * 0.34, "#261c12");
    drawDisc(ctx, jx - rad * 0.25, jy - rad * 0.25, rad * 0.18, "#fff4d8");
  };
  drawJoint(sx, sy, isFar ? 7.5 : 10.5);
  drawJoint(elbowX, elbowY, isFar ? 6.0 : 8.2);
  drawJoint(wristX, wristY, isFar ? 4.6 : 5.8);
  ctx.restore();
}

/** Draws one of the 4 sequential soaring ivory-and-brass mechanical doves from `07-Filmwerk.png`. */
function drawMechanicalDove(ctx: CanvasRenderingContext2D, cx: number, cy: number, frameIdx: number): void {
  const poses: readonly { liftY: number; pitch: number; nearAng: number; farAng: number; sweep: number; tailAng: number }[] = [
    { liftY: 16,  pitch: -0.22, nearAng: 2.38,  farAng: -2.02, sweep: -1, tailAng: 2.86 },
    { liftY: 4,   pitch: -0.26, nearAng: 2.82,  farAng: -1.78, sweep: -1, tailAng: 2.94 },
    { liftY: -10, pitch: -0.30, nearAng: -2.35, farAng: -1.48, sweep: 1,  tailAng: 3.00 },
    { liftY: -18, pitch: -0.32, nearAng: -1.96, farAng: -1.16, sweep: 1,  tailAng: 3.06 },
  ];
  const pose = poses[frameIdx % poses.length];

  ctx.save();
  ctx.translate(cx, cy + pose.liftY);
  ctx.rotate(pose.pitch);

  drawFeatheredWing(ctx, -4, -14, pose.farAng, 142, 1, true);
  for (let i = 0; i < 6; i += 1) {
    const t = i / 5 - 0.5;
    drawSculptedFeather(ctx, -64, 4 + t * 10, pose.tailAng + t * 0.44, 64 - Math.abs(t) * 14, 12.5, t * 6, 0.90);
  }
  ctx.fillStyle = "#9e7232";
  ctx.beginPath(); ctx.ellipse(-62, 4, 7, 13, 0.12, 0, Math.PI * 2); ctx.fill();

  const bodyGrad = ctx.createLinearGradient(-50, -34, 44, 34);
  bodyGrad.addColorStop(0.0, "#fbf6ea"); bodyGrad.addColorStop(0.45, "#e2d7c2");
  bodyGrad.addColorStop(0.82, "#a89d8c"); bodyGrad.addColorStop(1.0, "#6d6968");
  ctx.beginPath();
  ctx.moveTo(-64, 2);
  ctx.bezierCurveTo(-48, -24, -8, -28, 30, -18);
  ctx.bezierCurveTo(48, -14, 58, -26, 74, -24);
  ctx.bezierCurveTo(88, -22, 95, -12, 94, -2);
  ctx.bezierCurveTo(92, 10, 74, 15, 56, 18);
  ctx.bezierCurveTo(30, 32, -26, 30, -64, 8);
  ctx.closePath();
  ctx.fillStyle = bodyGrad; ctx.fill();
  ctx.strokeStyle = "rgba(42,30,20,0.82)"; ctx.lineWidth = 2.0; ctx.stroke();

  ctx.strokeStyle = "rgba(64,46,28,0.52)"; ctx.lineWidth = 1.3;
  for (const sx of [-28, -6, 20, 48]) {
    ctx.beginPath();
    ctx.moveTo(sx, -18 + Math.abs(sx) * 0.14);
    ctx.quadraticCurveTo(sx + 6, 2, sx - 2, 22 - Math.abs(sx) * 0.12);
    ctx.stroke();
  }
  for (const [rx, ry] of [[-18, -4], [8, 6], [34, -2], [58, -8]] as const) drawDisc(ctx, rx, ry, 2.3, "#c99640");

  const beakGrad = ctx.createLinearGradient(91, -12, 118, -4);
  beakGrad.addColorStop(0.0, "#e2b254"); beakGrad.addColorStop(0.6, "#b47c2e"); beakGrad.addColorStop(1.0, "#684418");
  ctx.beginPath();
  ctx.moveTo(90, -13); ctx.quadraticCurveTo(106, -11, 118, -5); ctx.quadraticCurveTo(104, 0, 89, -2);
  ctx.closePath();
  ctx.fillStyle = beakGrad; ctx.fill();
  ctx.strokeStyle = "#3a2612"; ctx.lineWidth = 1.2; ctx.stroke();

  drawDisc(ctx, 79, -12, 6.2, "#b88636");
  drawDisc(ctx, 79, -12, 4.1, "#181412");
  drawDisc(ctx, 77.6, -13.4, 1.5, "#fff8e8");

  ctx.fillStyle = "rgba(38,26,18,0.22)";
  ctx.beginPath(); ctx.ellipse(-6, 4, 24, 12, -0.2, 0, Math.PI * 2); ctx.fill();
  drawFeatheredWing(ctx, 2, -2, pose.nearAng, 162, pose.sweep, false);
  ctx.restore();
}

/**
 * Paints the high-resolution 2048x512 backlit celluloid filmstrip CanvasTexture:
 * 4 sequential sculpted ivory-and-brass mechanical doves soaring across cerulean-cobalt
 * sky & cumulus clouds, framed by warm glowing scratched amber celluloid sprocket borders.
 */
function paintFilmstripTexture(canvas: HTMLCanvasElement): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const ambGrad = ctx.createLinearGradient(0, 0, 0, FILM_TEX_H);
  const ambStops: readonly (readonly [number, string])[] = [
    [0.0, "#692205"], [0.06, "#c65c0e"], [0.125, "#ee9222"], [0.145, "#8f3808"],
    [0.5, "#cc6612"], [0.855, "#8f3808"], [0.875, "#ee9222"], [0.94, "#c65c0e"], [1.0, "#692205"],
  ];
  for (const [s, col] of ambStops) ambGrad.addColorStop(s, col);
  ctx.fillStyle = ambGrad;
  ctx.fillRect(0, 0, FILM_TEX_W, FILM_TEX_H);

  // Translucent backlit amber acetate organic mottling
  for (let i = 0; i < 42; i += 1) {
    const mx = detNoise(i * 19.3) * FILM_TEX_W;
    const my = i % 2 === 0 ? detNoise(i * 7.1) * BORDER_H : FILM_TEX_H - detNoise(i * 11.7) * BORDER_H;
    const mr = 32 + detNoise(i * 23.9) * 58;
    const g = ctx.createRadialGradient(mx, my, 2, mx, my, mr);
    g.addColorStop(0.0, i % 3 !== 0 ? "rgba(255,198,74,0.34)" : "rgba(74,22,4,0.34)");
    g.addColorStop(1.0, "rgba(180,82,12,0)");
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(mx, my, mr, 0, Math.PI * 2); ctx.fill();
  }

  const fillEdgeWash = (x0: number, y0: number, x1: number, y1: number, rx: number, ry: number, rw: number, rh: number, c0: string, c1: string): void => {
    const g = ctx.createLinearGradient(x0, y0, x1, y1);
    g.addColorStop(0.0, c0); g.addColorStop(1.0, c1);
    ctx.fillStyle = g; ctx.fillRect(rx, ry, rw, rh);
  };

  // Render all 4 sequential animated cinema frames + translucent backlit amber edge vignette
  const picY = BORDER_H, picH = FILM_TEX_H - BORDER_H * 2, picW = FRAME_W - DIVIDER_PAD * 2;
  for (let f = 0; f < FRAME_COUNT; f += 1) {
    const picX = f * FRAME_W + DIVIDER_PAD;
    ctx.save();
    drawRoundedRectPath(ctx, picX, picY, picW, picH, 7);
    ctx.clip();
    paintSkyAndClouds(ctx, picX, picY, picW, picH, f);
    drawMechanicalDove(ctx, picX + picW * 0.50, picY + picH * 0.50, f);
    fillEdgeWash(picX, 0, picX + 26, 0, picX, picY, 26, picH, "rgba(196,86,16,0.52)", "rgba(196,86,16,0)");
    fillEdgeWash(picX + picW - 26, 0, picX + picW, 0, picX + picW - 26, picY, 26, picH, "rgba(196,86,16,0)", "rgba(196,86,16,0.52)");
    fillEdgeWash(0, picY, 0, picY + 20, picX, picY, picW, 20, "rgba(218,108,22,0.44)", "rgba(218,108,22,0)");
    fillEdgeWash(0, picY + picH - 22, 0, picY + picH, picX, picY + picH - 22, picW, 22, "rgba(218,108,22,0)", "rgba(218,108,22,0.48)");
    ctx.restore();

    ctx.strokeStyle = "rgba(92,34,6,0.85)"; ctx.lineWidth = 3;
    drawRoundedRectPath(ctx, picX, picY, picW, picH, 7); ctx.stroke();
  }

  // Crisp dark rectangular sprocket perforations + golden backlit bevel rims (28 across 2048 px)
  const holeCount = 28, stepX = FILM_TEX_W / holeCount, holeW = 30, holeH = 36;
  for (let i = 0; i < holeCount; i += 1) {
    const hx = (i + 0.5) * stepX - holeW * 0.5;
    for (const hy of [17, FILM_TEX_H - 17 - holeH]) {
      ctx.fillStyle = "rgba(255,208,92,0.52)"; drawRoundedRectPath(ctx, hx - 3, hy - 3, holeW + 6, holeH + 6, 6); ctx.fill();
      ctx.fillStyle = "#120602"; drawRoundedRectPath(ctx, hx, hy, holeW, holeH, 4); ctx.fill();
      ctx.strokeStyle = "rgba(255,196,74,0.72)"; ctx.lineWidth = 1.6;
      drawRoundedRectPath(ctx, hx + 0.8, hy + 0.8, holeW - 1.6, holeH - 1.6, 3.5); ctx.stroke();
    }
  }

  // Subtle vertical celluloid film scratches & vintage emulsion grain
  for (let s = 0; s < 160; s += 1) {
    const sx = detNoise(s * 37.3 + 4.1) * FILM_TEX_W;
    const isLong = detNoise(s * 13.9) > 0.72;
    const sy0 = isLong ? 0 : detNoise(s * 21.7) * FILM_TEX_H;
    const sy1 = isLong ? FILM_TEX_H : sy0 + 45 + detNoise(s * 9.3) * 140;
    ctx.strokeStyle = detNoise(s * 53.1) > 0.45 ? "rgba(255,222,148,0.14)" : "rgba(48,18,4,0.16)";
    ctx.lineWidth = isLong ? 1.1 : 0.8;
    ctx.beginPath(); ctx.moveTo(sx, sy0); ctx.lineTo(sx + (detNoise(s * 5.7) - 0.5) * 2.2, sy1); ctx.stroke();
  }
}

function createBacklitFilmstripMaterial(map: CanvasTexture | null): ShaderMaterial {
  return new ShaderMaterial({
    name: "W07BacklitFilmstripCanvasShader",
    vertexShader: BEAM_VERT, fragmentShader: FILM_RIBBON_FRAG,
    side: DoubleSide, transparent: false, depthWrite: true, toneMapped: true, fog: false,
    uniforms: { uMap: { value: map }, uScrollOffset: { value: 0 }, uBacklight: { value: 1.05 } },
  });
}

/** Expands `FilmstripFramesWindow` along the exact S-curve from [0.34..1.86] to [0.01..2.19] for single-row sprockets. */
function expandFilmstripWindowToFullHeight(src: BufferGeometry): BufferGeometry {
  const geo = src.clone();
  const pos = geo.getAttribute("position");
  const uv = geo.getAttribute("uv");
  if (pos && uv) {
    for (let i = 0; i < pos.count; i += 1) pos.setY(i, pos.getY(i) + (uv.getY(i) - 0.5) * 0.66);
    pos.needsUpdate = true;
    geo.computeBoundingBox();
    geo.computeBoundingSphere();
  }
  return geo;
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

  // 3. Heavy projector gate on the left + spinning brass sprocket rollers & crisp cool-white aperture glow
  const gateRoot = kit.clone("w07_projector_gate");
  gateRoot.position.copy(GATE_POS);
  gateRoot.traverse((node) => {
    if (!(node instanceof Mesh) || !(node.material instanceof MeshStandardMaterial)) return;
    if (node.name === "GateProjectorApertureGlow" || node.material.name === "M_WeldArc") {
      const toned = node.material.clone();
      toned.color.set("#eaf6ff");
      toned.emissive.set("#a6dcff");
      toned.emissiveIntensity = 1.38; // Crisp cool-white projector aperture glow without white-out wash
      node.material = toned;
      disposableMats.push(toned);
    }
  });
  group.add(gateRoot);

  const apertureGlowTex = createRadialGlowTexture("rgba(236, 248, 255, 0.92)", "rgba(148, 214, 255, 0.42)");
  if (apertureGlowTex) disposableTextures.push(apertureGlowTex);
  const apertureFlareMat = new MeshBasicMaterial({
    map: apertureGlowTex ?? undefined, color: new Color("#ccecff"), transparent: true, opacity: 0.36,
    depthWrite: false, blending: AdditiveBlending, side: DoubleSide, toneMapped: true, fog: false,
  });
  const apertureFlareGeo = new PlaneGeometry(1.38, 1.38);
  disposableMats.push(apertureFlareMat);
  disposableGeos.push(apertureFlareGeo);
  const apertureFlare = new Mesh(apertureFlareGeo, apertureFlareMat);
  apertureFlare.position.set(-3.92, 1.92, 0.68);
  apertureFlare.rotation.y = 0.25;
  apertureFlare.renderOrder = 7;
  group.add(apertureFlare);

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

  // 5. Sweeping S-curved 2048x512 backlit celluloid filmstrip (4 sculpted mechanical doves + single amber sprocket strip)
  let filmstripTex: CanvasTexture | null = null;
  if (typeof document !== "undefined") {
    const filmCanvas = document.createElement("canvas");
    filmCanvas.width = FILM_TEX_W;
    filmCanvas.height = FILM_TEX_H;
    paintFilmstripTexture(filmCanvas);
    filmstripTex = new CanvasTexture(filmCanvas);
    filmstripTex.colorSpace = SRGBColorSpace;
    filmstripTex.wrapS = RepeatWrapping;
    filmstripTex.wrapT = ClampToEdgeWrapping;
    filmstripTex.anisotropy = 8;
    filmstripTex.needsUpdate = true;
    disposableTextures.push(filmstripTex);
  }
  const filmstripShader = filmstripTex ? createBacklitFilmstripMaterial(filmstripTex) : null;
  const filmstripFallbackMat = filmstripShader
    ? null
    : new MeshBasicMaterial({ color: "#4e88d4", side: DoubleSide, toneMapped: true });
  if (filmstripShader) disposableMats.push(filmstripShader);
  if (filmstripFallbackMat) disposableMats.push(filmstripFallbackMat);

  const filmstripRoot = kit.clone("w07_filmstrip_ribbon");
  filmstripRoot.position.set(-0.15, 1.55, 0.06);
  filmstripRoot.rotation.z = 0.14;
  filmstripRoot.scale.set(0.86, 0.96, 1.0);
  filmstripRoot.traverse((node) => {
    if (!(node instanceof Mesh)) return;
    const mat = node.material;
    if (node.name === "FilmstripFramesWindow" || (!Array.isArray(mat) && mat.name === "M_FilmFrames")) {
      const expanded = expandFilmstripWindowToFullHeight(node.geometry);
      disposableGeos.push(expanded);
      node.geometry = expanded;
      node.material = filmstripShader ?? (filmstripFallbackMat as Material);
    } else if (
      node.name === "FilmstripAmberBorders"
      || node.name === "FilmstripAmberEdgeGlow"
      || (mat instanceof MeshStandardMaterial && (mat.name === "M_CelluloidAmber" || mat.name === "M_AmberGlow"))
    ) {
      node.visible = false; // Replaced by single crisp scrolling scratched amber sprocket texture
    }
  });
  group.add(filmstripRoot);

  // 6. Warm golden backlight halo & rim point light behind the colossal spoked copper cinema reel
  const amberGlowTex = createRadialGlowTexture("rgba(255, 198, 84, 0.88)", "rgba(224, 108, 22, 0.38)");
  if (amberGlowTex) disposableTextures.push(amberGlowTex);
  const reelBacklightMat = new MeshBasicMaterial({
    map: amberGlowTex ?? undefined, color: new Color("#f08824"), transparent: true, opacity: 0.34,
    depthWrite: false, blending: AdditiveBlending, side: DoubleSide, toneMapped: true, fog: false,
  });
  const backlightGeo = new PlaneGeometry(5.4, 5.4);
  disposableMats.push(reelBacklightMat);
  disposableGeos.push(backlightGeo);
  const reelBacklight = new Mesh(backlightGeo, reelBacklightMat);
  reelBacklight.position.set(4.55, 3.15, -2.05);
  reelBacklight.rotation.y = -0.32;
  reelBacklight.renderOrder = 5;
  group.add(reelBacklight);

  const reelGoldLight = new PointLight("#ffaa3c", 8.5, 11.5, 2.0);
  reelGoldLight.position.set(4.35, 3.1, -1.75);
  group.add(reelGoldLight);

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

      if (filmstripShader) {
        filmstripShader.uniforms.uScrollOffset.value = ctx.still ? 0 : t * 0.055 * drive;
        filmstripShader.uniforms.uBacklight.value = 1.02 + 0.08 * energy;
      }
      reelWheelPivot.rotation.z = -t * 0.42 * drive;
      upperSprocket.rotation.z = -t * 1.45 * drive;
      lowerSprocket.rotation.z = t * 1.45 * drive;
      frontFlywheel.rotation.z = -t * 0.78 * drive;
      miniReel.rotation.z = -t * 0.65 * drive;

      const pulse = ctx.still ? 0 : Math.sin(t * 3.6) * 0.012;
      beamMatOuter.uniforms.uOpacity.value = Math.min(0.11, 0.075 + 0.025 * energy + pulse);
      beamMatCore.uniforms.uOpacity.value = Math.min(0.14, 0.105 + 0.025 * energy + pulse);
      apertureFlareMat.opacity = 0.34 + 0.05 * energy + (ctx.still ? 0 : Math.sin(t * 4.2) * 0.02);
      reelBacklightMat.opacity = 0.31 + 0.06 * energy + (ctx.still ? 0 : Math.sin(t * 2.1) * 0.02);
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
