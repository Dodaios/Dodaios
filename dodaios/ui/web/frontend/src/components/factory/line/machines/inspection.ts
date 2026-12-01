import { AdditiveBlending, Color, Mesh, MeshBasicMaterial, PlaneGeometry, SphereGeometry } from "three";

import { barrel, boltedPlate, column, ibeam } from "../../world/parts";
import { BELT_TOP, LEVEL_1, NODE_X, PLATE, SLED, span } from "../geometry";
import { rollerTable } from "../structure";
import { buildConsole, mover, type Console, type MachineContext } from "./common";

/**
 * The inspection bridge, the first machine of the upper level. Two gauge
 * wheels come down on the slab, a bridge carries a light bar across it, and a
 * marking ram strikes the result into its corner.
 *
 * It works only for a check that was really run: a recorded test, type or
 * lint command and its outcome. A piece without one passes under it untouched.
 */

const X = NODE_X.inspect;
const PLATE_TOP = LEVEL_1 + BELT_TOP + SLED.bed + PLATE.thickness;
const RAIL_Y = LEVEL_1 + 3;
const SWEEP = 0.56;

export type Verdict = "none" | "running" | "passed" | "failed";

export interface Inspection {
  console: Console;
  /**
   * `p` is how far the inspection is, 0 to 1; null at rest. The gauge wheels
   * stay up for a piece that is not a flat plate (`gauges` false).
   */
  animate: (p: number | null, time: number, gauges: boolean) => void;
  /** The signal tower: which lamp is lit. */
  signal: (verdict: Verdict, time: number) => void;
}

export function buildInspection(context: MachineContext): Inspection {
  const { batch, materials } = context;
  rollerTable(batch, X - 1.8, X + 1.8, LEVEL_1);

  // A portal over the table: four columns, two runway rails along the line.
  for (const dz of [-1.12, 1.12]) {
    for (const dx of [-1.55, 1.55]) column(batch, X + dx, dz, LEVEL_1, RAIL_Y - 0.1, 0.18);
    ibeam(batch, "bronze", [X - 1.75, RAIL_Y, dz], [X + 1.75, RAIL_Y, dz], 0.24, 0.16);
    batch.box("steel", 3.3, 0.03, 0.05, X, RAIL_Y + 0.135, dz);
  }
  for (const dx of [-1.55, 1.55]) ibeam(batch, "bronzeDark", [X + dx, RAIL_Y - 0.35, -1.12], [X + dx, RAIL_Y - 0.35, 1.12], 0.2, 0.12);
  boltedPlate(batch, "bronze", 1.3, 0.34, X, RAIL_Y - 0.36, 1.2, "z");
  // The marking ram's fixed barrel, on an arm from the back rail.
  const markX = X - PLATE.width / 2 + 0.2;
  const markZ = PLATE.height / 2 - 0.16;
  ibeam(batch, "bronzeDark", [markX, RAIL_Y - 0.5, -1.12], [markX, RAIL_Y - 0.5, markZ + 0.1], 0.16, 0.1);
  barrel(batch, markX, RAIL_Y - 0.58, markZ, -0.6, 0.06, "y");
  // The signal tower beside the console.
  batch.cyl("iron", 0.035, 2.3, X + 2.7, LEVEL_1 + 1.15, 1.2, "y", 8);
  batch.cyl("bronzeDark", 0.09, 0.62, X + 2.7, LEVEL_1 + 2.45, 1.2, "y", 10);

  const lamps = (["failed", "running", "passed"] as const).map((verdict, index) => {
    const material = new MeshBasicMaterial({ color: "#1c1512", toneMapped: false });
    const lamp = new Mesh(new SphereGeometry(0.075, 12, 8), material);
    lamp.position.set(X + 2.7, LEVEL_1 + 2.62 - index * 0.17, 1.2);
    lamp.scale.set(1.25, 0.9, 1.25);
    context.movers.add(lamp);
    return { verdict, material };
  });
  const lit: Record<"failed" | "running" | "passed", Color> = {
    failed: new Color(1, 0.12, 0.05), running: new Color(1, 0.6, 0.06), passed: new Color(0.12, 0.92, 0.34),
  };
  const dark = new Color("#1c1512");

  // The bridge: a beam on four wheels with the scanner head under it.
  const bridge = mover(context, "inspect-bridge", (part) => {
    ibeam(part, "bronze", [0, 0.3, -1.25], [0, 0.3, 1.25], 0.24, 0.3);
    for (const dz of [-1.12, 1.12]) {
      part.box("bronzeDark", 0.5, 0.2, 0.2, 0, 0.26, dz);
      for (const dx of [-0.17, 0.17]) part.cyl("steel", 0.07, 0.06, dx, 0.21, dz, "z", 12);
    }
    part.box("iron", 0.3, 0.3, 0.44, 0.3, 0.55, -0.5);
    part.box("bronzeDark", 0.2, 1.1, 0.2, 0, -0.35, 0);
    part.box("iron", 0.16, 0.12, PLATE.height + 0.1, 0, -0.9, 0);
    part.box("glassDark", 0.1, 0.03, PLATE.height, 0, -0.97, 0);
  });
  const bar = new Mesh(
    new PlaneGeometry(0.05, PLATE.height),
    new MeshBasicMaterial({ color: new Color(0.6, 2.6, 3.2), transparent: true, opacity: 0, blending: AdditiveBlending, depthWrite: false, toneMapped: false }),
  );
  bar.rotation.x = -Math.PI / 2;
  bar.name = "scan-line";
  context.movers.add(bar);
  const beam = new Mesh(
    new PlaneGeometry(0.03, 1),
    new MeshBasicMaterial({ map: materials.glowTexture, color: new Color(0.4, 1.8, 2.4), transparent: true, opacity: 0, blending: AdditiveBlending, depthWrite: false, toneMapped: false }),
  );
  beam.name = "scan-beam";
  context.movers.add(beam);

  // Two gauge arms that swing down from the bridge until their wheels ride the slab.
  const gauges = mover(context, "inspect-gauges", (part) => {
    for (const dz of [-0.24, 0.24]) {
      part.box("steel", 0.05, 0.8, 0.04, -0.34, 0.46, dz);
      part.cyl("brass", 0.06, 0.05, -0.34, 0.06, dz, "z", 14);
      part.cyl("iron", 0.02, 0.09, -0.34, 0.06, dz, "z", 6);
      part.box("iron", 0.26, 0.04, 0.04, -0.22, 0.84, dz);
    }
  });
  bridge.add(gauges);

  // The marking ram: a rod with a hardened tip that strikes the slab's corner.
  const marker = mover(context, "inspect-marker", (part) => {
    part.cyl("chrome", 0.03, 0.75, 0, 0.42, 0, "y", 8);
    part.cyl("steel", 0.045, 0.09, 0, 0.045, 0, "y", 8);
  });

  const console = buildConsole(context, X + 2.1, LEVEL_1);
  // The bridge rests with its wheels on the rail strip.
  const railTop = RAIL_Y + 0.01;

  return {
    console,
    signal: (verdict, time) => {
      for (const lamp of lamps) {
        const on = lamp.verdict === verdict && (verdict !== "running" || Math.sin(time * 5) > -0.3);
        lamp.material.color.copy(on ? lit[lamp.verdict] : dark);
      }
    },
    animate: (p, time, gaugesDown) => {
      const sweep = p === null ? -1 : -1 + 2 * span(p, 0.2, 0.58) - 2 * span(p, 0.6, 0.68);
      const x = X + sweep * SWEEP;
      bridge.position.set(x, railTop, 0);
      const down = p === null || !gaugesDown ? 0 : span(p, 0.1, 0.2) - span(p, 0.8, 0.88);
      // Wheel radius 0.06: the wheels' underside meets the slab's top when fully down.
      gauges.position.y = PLATE_TOP - railTop + 0.34 * (1 - down);
      const scanning = p !== null && p > 0.2 && p < 0.6;
      const barMaterial = bar.material as MeshBasicMaterial;
      const beamMaterial = beam.material as MeshBasicMaterial;
      barMaterial.opacity = scanning ? 0.8 + Math.sin(time * 40) * 0.15 : 0;
      beamMaterial.opacity = scanning ? 0.5 : 0;
      bar.position.set(x, PLATE_TOP + 0.004, 0);
      const drop = railTop - 0.97 - PLATE_TOP;
      beam.position.set(x, PLATE_TOP + drop / 2, 0);
      beam.scale.set(1, drop, 1);
      beam.rotation.y = Math.PI / 2;
      const strike = p === null ? 0 : span(p, 0.66, 0.72) - span(p, 0.72, 0.8);
      marker.position.set(markX, PLATE_TOP + 0.5 * (1 - strike), markZ);
    },
  };
}
