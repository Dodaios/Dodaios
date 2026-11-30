import { Box3, CanvasTexture, Color, Group, Mesh, MeshBasicMaterial, PlaneGeometry, SRGBColorSpace, Vector3 } from "three";

import { clock, evidenceOf, leadArtifact, pieceKind, revisionDiff, type FactoryOrder, type OrderRevision, type PieceKind } from "../data/orders";
import { Batch, disposeGeometries } from "../world/batch";
import { orderColour, type FactoryMaterials } from "../world/materials";
import { loadModel } from "../world/models";
import { hashUnit } from "../world/textures";
import { toWorld, type Frame, type Walk } from "../world/walk";
import {
  NODES, advance, freshCarrier, progress, settledCarrier, shownCheck, shownStamp, stationOf, type Carrier, type Evidence, type Node, type Operation,
} from "./choreo";
import { consoleFace, faceKey, type Station } from "./faces";
import {
  BED_SHOWN, BELT_TOP, BENCH_X, LEVEL_1, LEVEL_2, LIFT_TRAVEL, LIFT_X, WALK_Z0, beltX, ease, operatorSpot, sledOnBelt, span, walkHeight,
  type SledPose,
} from "./geometry";
import { buildBench, type Bench } from "./machines/bench";
import { buildCaster, type Caster } from "./machines/caster";
import type { Console, MachineContext } from "./machines/common";
import { buildGripper, type Gripper } from "./machines/gripper";
import { buildInspection, type Inspection, type Verdict } from "./machines/inspection";
import { buildLift, type Lift } from "./machines/lift";
import { buildPress, type Press } from "./machines/press";
import { buildOperator, type Operator } from "./operator";
import { paintBench, paintConsole, paintPlate, paintStopSign, paintTag, type ConsoleTone, type Say } from "./plateArt";
import { buildSled, type Sled } from "./sled";
import { buildStop, buildStructure, type Belt } from "./structure";

/**
 * One production line, bound to one order.
 *
 * The line owns the machines and the single carrier that crosses them. Every
 * frame it asks the choreography how far the order's evidence lets the
 * carrier go, moves the machines for the step in hand, and repaints a plate
 * or a console only when what it says has changed.
 */

export interface LineEnv {
  dt: number;
  time: number;
  /** Wall clock, for telling a live fact from a recorded one. */
  now: number;
  still: boolean;
  /** The person, in this line's frame; null when they are far away. */
  person: { x: number; y: number; z: number } | null;
}

const LAMP_TONE: Record<ConsoleTone, Color> = {
  idle: new Color("#2a211b"), work: new Color(1, 0.62, 0.22), ask: new Color(1, 0.6, 0.06), bad: new Color(1, 0.12, 0.05), good: new Color(0.12, 0.92, 0.34),
};
/** A slab is cold this long after the mould lifted. */
const COOLING_S = 50;
const SIGN_PX = { width: 768, height: 260 } as const;
const rank = (node: Node) => NODES.indexOf(node);

export class ProductionLine {
  readonly group = new Group();
  readonly stopGroup = new Group();
  /** World positions of the work lamps, for the lights the engine hands out. */
  readonly lamps: Vector3[] = [];
  readonly hueOf = (order: FactoryOrder) => hashUnit(order.session_id);

  private readonly movers = new Group();
  private readonly belts: Belt[];
  private readonly caster: Caster;
  private readonly press: Press;
  private readonly inspection: Inspection;
  private readonly gripper: Gripper;
  private readonly lift: Lift;
  private readonly bench: Bench;
  private readonly sled: Sled;
  private readonly consoles: Record<Station, Console>;
  private readonly consoleKeys: Partial<Record<Station, string>> = {};
  private readonly sign: { canvas: HTMLCanvasElement; texture: CanvasTexture };
  private readonly pose: SledPose = { x: 0, y: 0, z: 0, pitch: 0 };
  private operator: Operator | null = null;
  private order: FactoryOrder | null = null;
  private carrier: Carrier | null = null;
  private plateKey = "";
  private benchKey = "";
  private signKey = "";
  private tagKey = "";
  private castEndedAt = -1e9;
  private lastSledX = 0;
  private picture: { url: string; image: HTMLImageElement | null } | null = null;
  private modelUrl = "";
  private kind: PieceKind = "code";
  private riderWant: 0 | 1 | null = null;
  private riderDwell = 0;

  constructor(
    readonly index: number,
    readonly frame: Frame,
    stopFrame: Frame,
    private readonly materials: FactoryMaterials,
    walk: Walk,
    private say: Say,
  ) {
    const tag = `line:${index}`;
    this.group.name = tag;
    this.group.position.set(frame.x, frame.y, frame.z);
    this.group.rotation.y = frame.yaw;
    this.stopGroup.position.set(stopFrame.x, stopFrame.y, stopFrame.z);
    this.stopGroup.rotation.y = stopFrame.yaw;

    const stopBatch = new Batch();
    const stopLamps = buildStop(stopBatch, walk, stopFrame, `stop:${index}`);
    this.stopGroup.add(stopBatch.build(materials, `stop:${index}`));
    for (const [x, y, z] of stopLamps) {
      const at = toWorld(stopFrame, x, y, z);
      this.lamps.push(new Vector3(at.x, at.y, at.z));
    }
    const signCanvas = document.createElement("canvas");
    signCanvas.width = SIGN_PX.width;
    signCanvas.height = SIGN_PX.height;
    const signTexture = new CanvasTexture(signCanvas);
    signTexture.colorSpace = SRGBColorSpace;
    signTexture.anisotropy = 8;
    this.sign = { canvas: signCanvas, texture: signTexture };
    const signMaterial = new MeshBasicMaterial({ map: signTexture, toneMapped: false });
    for (const side of [-1, 1]) {
      const face = new Mesh(new PlaneGeometry(2.2, 0.745), signMaterial);
      face.position.set(-4 + side * 0.075, 3.3, 5.4);
      face.rotation.y = side * (Math.PI / 2);
      this.stopGroup.add(face);
    }

    const batch = new Batch();
    const structure = buildStructure(batch, walk, frame, materials, tag);
    this.belts = structure.belts;
    for (const belt of this.belts) this.movers.add(belt.mesh);
    const context: MachineContext = { batch, movers: this.movers, materials };
    this.caster = buildCaster(context);
    this.press = buildPress(context);
    this.inspection = buildInspection(context);
    this.gripper = buildGripper(context);
    this.lift = buildLift(context, walk, frame, tag);
    this.bench = buildBench(context);
    this.consoles = {
      caster: this.caster.console, press: this.press.console, inspection: this.inspection.console,
      gripper: this.gripper.console, bench: this.bench.console,
    };
    this.group.add(batch.build(materials, `${tag}:static`));
    this.group.add(this.movers);
    for (const [x, y, z] of [...structure.lamps, ...this.lift.lamps]) {
      const at = toWorld(frame, x, y, z);
      this.lamps.push(new Vector3(at.x, at.y, at.z));
    }
    this.sled = buildSled(materials);
    this.sled.group.visible = false;
    this.movers.add(this.sled.group);
  }

  setSay(say: Say): void {
    this.say = say;
    this.repaintAll();
  }

  currentOrder(): FactoryOrder | null {
    return this.order;
  }

  currentCarrier(): Carrier | null {
    return this.carrier;
  }

  /**
   * Give the line an order (or none). A carrier remembered from an earlier
   * visit is taken up where it was; otherwise it is put where the order's
   * evidence has it (`settle`) or at the first machine (`fresh`).
   */
  bind(order: FactoryOrder | null, mode: "settle" | "fresh", remembered: Carrier | null = null): void {
    const previous = this.order;
    this.order = order;
    if (!order) {
      this.carrier = null;
      this.dropOperator();
      this.sled.group.visible = false;
      return;
    }
    if (previous?.session_id === order.session_id && this.carrier) return;
    this.dropOperator();
    const hue = orderColour(this.hueOf(order));
    this.operator = buildOperator(order.agent, hue);
    this.movers.add(this.operator.group);
    this.sled.setHue(hue);
    const evidence = evidenceOf(order);
    if (!evidence) this.carrier = null;
    else if (remembered && remembered.orderId === evidence.orderId) this.carrier = { ...remembered };
    else this.carrier = mode === "settle" ? settledCarrier(evidence) : freshCarrier(evidence);
    this.castEndedAt = -1e9;
    this.settleLift();
    this.plateKey = "";
  }

  /** Run the order's recorded stages again from the first machine. */
  replay(): void {
    const evidence = this.order ? evidenceOf(this.order) : null;
    if (!evidence) return;
    this.carrier = freshCarrier(evidence);
    this.castEndedAt = -1e9;
    this.settleLift();
    this.plateKey = "";
  }

  private settleLift(): void {
    const node = this.carrier?.node;
    this.lift.set(node === "top" || node === "bench" ? 1 : 0);
    this.riderWant = null;
  }

  private dropOperator(): void {
    if (!this.operator) return;
    this.movers.remove(this.operator.group);
    this.operator.dispose();
    this.operator = null;
    this.tagKey = "";
  }

  /** The sled's place in the world, for a marker or a camera. */
  sledWorld(out: Vector3): Vector3 | null {
    if (!this.carrier) return null;
    const at = toWorld(this.frame, this.pose.x, this.pose.y, this.pose.z);
    return out.set(at.x, at.y + 0.9, at.z);
  }

  operatorWorld(out: Vector3): Vector3 | null {
    if (!this.operator) return null;
    const spot = this.operator.position();
    const at = toWorld(this.frame, spot.x, spot.y, spot.z);
    return out.set(at.x, at.y, at.z);
  }

  /** The piece stands at the bench: the person can open the result there. */
  benchDocked(): boolean {
    return this.carrier?.node === "bench" && this.carrier.duration === 0;
  }

  private operationProgress(operation: Operation): number | null {
    return this.carrier?.operation === operation ? progress(this.carrier) : null;
  }

  update(env: LineEnv): void {
    const { dt, time } = env;
    const order = this.order;
    const evidence = order ? evidenceOf(order) : null;
    const person = env.person;
    const onLift = person !== null && person.x > LIFT_X - 3.1 && person.x < LIFT_X + 2.6 && person.z > WALK_Z0 && person.z < 4.5
      && Math.abs(person.y - (LEVEL_1 + this.lift.travel())) < 0.7;
    const nearLift = person !== null && Math.abs(person.x - LIFT_X) < 26 && person.y > LEVEL_1 - 2;

    if (evidence) {
      const was = this.carrier;
      this.carrier = advance(this.carrier, evidence, dt, { liftReady: onLift || !nearLift, liftHome: this.lift.atBottom() });
      if (was && was.operation === "cast" && this.carrier.operation !== "cast") this.castEndedAt = time;
      if (was && was.orderId !== this.carrier.orderId) this.castEndedAt = -1e9;
    } else {
      this.carrier = null;
    }
    const carrier = this.carrier;

    const cast = this.operationProgress("cast");
    const pressing = this.operationProgress("press");
    const inspecting = this.operationProgress("inspect");
    const gripping = this.operationProgress("grip");
    const lifting = this.operationProgress("lift");
    const docking = this.operationProgress("dock");

    this.caster.animate(cast, time);
    const kind = order ? pieceKind(order) : "code";
    if (kind !== this.kind) {
      this.kind = kind;
      this.press.setKind(kind);
    }
    this.press.animate(pressing, time, dt);
    this.inspection.animate(inspecting, time, kind !== "model");
    this.runLift(dt, lifting, carrier, evidence, onLift, person);
    const held = this.gripper.animate(gripping, this.pose);
    this.bench.animate(docking, carrier?.node === "bench");

    this.sled.group.visible = carrier !== null;
    if (carrier) {
      this.placeSled(carrier, held !== null, gripping, docking);
      // The bed lies flat while a machine works on the piece, and stands between machines.
      let tilt = BED_SHOWN;
      if (cast !== null) tilt = BED_SHOWN * span(cast, 0.9, 1);
      else if (!carrier.cast) tilt = 0;
      else if (pressing !== null) tilt = BED_SHOWN * (1 - span(pressing, 0, 0.08) + span(pressing, 0.88, 1));
      else if (inspecting !== null) tilt = BED_SHOWN * (1 - span(inspecting, 0, 0.08) + span(inspecting, 0.9, 1));
      // A model stands on its pallet, so the bed never tips once it is there.
      if (kind === "model" && shownStamp(carrier)) tilt = 0;
      this.sled.setPose(this.pose, tilt);
      const poured = carrier.cast || (cast !== null && cast > 0.5);
      this.sled.showPlate(poured);
      const heat = cast !== null ? this.caster.heat(cast) : Math.max(0, 1 - (time - this.castEndedAt) / COOLING_S);
      this.sled.setHeat(env.still ? Math.min(heat, 0.25) : heat);
      this.sled.setSignal(order?.state === "question" ? "ask" : order?.state === "failed" ? "bad" : "steady", env.still ? 0 : time);
      // Belts run at the sled's speed, and only while it moves along them.
      const moved = carrier.operation === null && carrier.duration > 0 ? this.pose.x - this.lastSledX : 0;
      if (moved !== 0) for (const belt of this.belts) belt.texture.offset.y -= moved / this.materials.beltTileM;
      this.lastSledX = this.pose.x;
    }

    this.inspection.signal(this.verdict(order, carrier), time);
    if (order && carrier) this.repaintPlate(order, carrier);
    this.repaintConsoles(order, carrier, env.now);
    this.runOperator(env, order, carrier);
  }

  private verdict(order: FactoryOrder | null, carrier: Carrier | null): Verdict {
    if (!order || !carrier) return "none";
    if (carrier.operation === "inspect" && shownCheck(carrier) === null) return "running";
    if (!order.check || carrier.inspected !== order.check.id) return "none";
    // A check whose outcome could not be read lights no lamp: nothing is known.
    return order.check.passed === true ? "passed" : order.check.passed === false ? "failed" : "none";
  }

  private runLift(dt: number, lifting: number | null, carrier: Carrier | null, evidence: Evidence | null, onLift: boolean, person: LineEnv["person"]): void {
    let want: 0 | 1 | null = null;
    const node = carrier?.node;
    const sledNeedsBottom = carrier !== null && evidence !== null && evidence.delivered && rank(carrier.node) >= rank("inspect") && rank(carrier.node) <= rank("cradle");
    const sledOnLift = node === "cradle" || carrier?.operation === "grip" || carrier?.operation === "dock" || node === "top";
    if (lifting === null) {
      if (sledNeedsBottom || carrier?.operation === "grip") want = 0;
      else if (sledOnLift) want = null;
      else {
        // A person riding sends it to the other landing; a person waiting at a landing calls it.
        const idle = !this.lift.moving() && (this.lift.atBottom() || this.lift.atTop());
        this.riderDwell = onLift && idle ? this.riderDwell + dt : 0;
        if (this.riderDwell > 1.6) {
          this.riderWant = this.lift.atBottom() ? 1 : 0;
          this.riderDwell = 0;
        } else if (!onLift && person && idle && Math.abs(person.x - (LIFT_X - 4)) < 1.6 && person.z < 4.6) {
          if (Math.abs(person.y - LEVEL_1) < 0.5 && !this.lift.atBottom()) this.riderWant = 0;
          if (Math.abs(person.y - LEVEL_2) < 0.5 && !this.lift.atTop()) this.riderWant = 1;
        }
        want = this.riderWant;
      }
    }
    this.lift.animate(dt, lifting, want);
  }

  private placeSled(carrier: Carrier, held: boolean, gripping: number | null, docking: number | null): void {
    if (held) return;
    const cradleY = LEVEL_1 + this.lift.travel() + BELT_TOP;
    if (gripping !== null) {
      if (gripping < 0.5) sledOnBelt(beltX("pick") ?? 0, this.pose);
      else this.setPose(LIFT_X, cradleY);
      return;
    }
    if (docking !== null) {
      this.setPose(this.bench.sledX(docking), LEVEL_2 + BELT_TOP);
      return;
    }
    const from = beltX(carrier.node);
    const to = beltX(carrier.to);
    if (from !== null && to !== null) {
      sledOnBelt(from + (to - from) * ease(progress(carrier)), this.pose);
      return;
    }
    if (carrier.node === "bench") this.setPose(BENCH_X, LEVEL_2 + BELT_TOP);
    else this.setPose(LIFT_X, cradleY);
  }

  private setPose(x: number, y: number): void {
    this.pose.x = x;
    this.pose.y = y;
    this.pose.z = 0;
    this.pose.pitch = 0;
  }

  private stampedRevision(order: FactoryOrder, stampId: string | null): OrderRevision | null {
    if (!stampId) return null;
    return order.changed.find((revision) => revision.id === stampId) ?? (order.revision?.id === stampId ? order.revision : null) ?? order.revision;
  }

  private repaintPlate(order: FactoryOrder, carrier: Carrier): void {
    const stampId = shownStamp(carrier);
    const checkId = shownCheck(carrier);
    const lead = leadArtifact(order);
    if (lead?.kind === "image" && this.picture?.url !== lead.url) {
      const entry: { url: string; image: HTMLImageElement | null } = { url: lead.url, image: null };
      this.picture = entry;
      const image = new Image();
      image.onload = () => {
        entry.image = image;
        this.plateKey = "";
      };
      image.src = lead.url;
    }
    const picture = stampId && lead?.kind === "image" ? this.picture?.image ?? null : null;
    this.showModel(stampId && lead?.kind === "model" ? lead : null);
    const key = `${order.session_id}|${order.order?.turn_id}|${stampId}|${checkId}|${order.title}|${order.files}|${picture ? 1 : 0}`;
    if (key === this.plateKey) return;
    this.plateKey = key;
    const revision = lead ? null : this.stampedRevision(order, stampId);
    paintPlate(this.sled.canvas, {
      order,
      hue: this.hueOf(order),
      diff: revision ? revisionDiff(revision) : null,
      revision: revision?.number ?? order.revisions,
      picture,
      pictureName: lead?.name ?? "",
      model: stampId && lead?.kind === "model"
        ? { name: lead.name, note: this.say("plate.model_note", { kb: Math.max(1, Math.round(lead.size / 1024)), time: clock(lead.modified_ms) }) }
        : null,
      check: checkId && order.check?.id === checkId ? order.check : null,
    }, this.say);
    this.sled.texture.needsUpdate = true;
  }

  /** Stand the order's exported model on the bed, or clear it. Only a file that exists gets here. */
  private showModel(artifact: { url: string; name: string } | null): void {
    const url = artifact?.url ?? "";
    if (url === this.modelUrl) return;
    this.modelUrl = url;
    this.sled.modelSlot.clear();
    if (!artifact) return;
    loadModel(artifact.url, artifact.name).then((model) => {
      if (this.modelUrl !== url) return;
      // Bring it to the pallet's size: the largest side fills the bed, the model stands on it.
      const box = new Box3().setFromObject(model);
      const size = box.getSize(new Vector3());
      const scale = Math.min(0.9 / Math.max(size.x, 1e-6), 0.56 / Math.max(size.y, 1e-6), 0.62 / Math.max(size.z, 1e-6));
      const centre = box.getCenter(new Vector3());
      model.position.set(-centre.x * scale, -box.min.y * scale + 0.075, -centre.z * scale);
      model.scale.setScalar(scale);
      this.sled.modelSlot.add(model);
    }, () => {
      // The file could not be read as a model: the pallet keeps its name, and the bench says so.
      if (this.modelUrl === url) this.modelUrl = "";
    });
  }

  private repaintConsoles(order: FactoryOrder | null, carrier: Carrier | null, now: number): void {
    const hue = order ? this.hueOf(order) : 0;
    for (const station of Object.keys(this.consoles) as Station[]) {
      const face = consoleFace(station, order, carrier, hue, now, this.say);
      const key = faceKey(face);
      const board = this.consoles[station];
      board.lamp.color.copy(LAMP_TONE[face.tone]);
      if (this.consoleKeys[station] === key) continue;
      this.consoleKeys[station] = key;
      paintConsole(board.canvas, face);
      board.texture.needsUpdate = true;
    }
    const docked = carrier?.node === "bench";
    const lead = order ? leadArtifact(order) : null;
    const benchKey = `${order?.session_id}|${order?.order?.turn_id}|${order?.state}|${docked}|${order?.revision?.id}|${order?.check?.id}|${lead?.id}`;
    if (benchKey !== this.benchKey) {
      this.benchKey = benchKey;
      paintBench(this.bench.canvas, {
        order, hue, docked: Boolean(docked), diff: order?.revision ? revisionDiff(order.revision) : null, produced: lead?.name ?? "",
      }, this.say);
      this.bench.texture.needsUpdate = true;
    }
    const signKey = `${order?.session_id}|${order?.title}|${order?.agent_label}`;
    if (signKey !== this.signKey) {
      this.signKey = signKey;
      paintStopSign(this.sign.canvas, this.index, order, hue, this.say);
      this.sign.texture.needsUpdate = true;
    }
  }

  private repaintAll(): void {
    this.plateKey = "";
    this.benchKey = "";
    this.signKey = "";
    this.tagKey = "";
    for (const station of Object.keys(this.consoleKeys) as Station[]) delete this.consoleKeys[station];
  }

  private runOperator(env: LineEnv, order: FactoryOrder | null, carrier: Carrier | null): void {
    const operator = this.operator;
    if (!operator || !order) return;
    operator.group.visible = carrier !== null;
    if (!carrier) return;
    const station = stationOf(carrier);
    const spot = operatorSpot(station);
    // On the lift it rides with the platform.
    const riding = station === "cradle" || station === "top";
    const target = { x: spot.x, y: riding ? LEVEL_1 + this.lift.travel() : spot.y, z: spot.z };
    const upstairs = operator.position().y > LEVEL_1 + LIFT_TRAVEL / 2;
    const ground = (x: number) => (upstairs ? LEVEL_2 : walkHeight(x));
    const near = env.person && Math.hypot(env.person.x - target.x, env.person.z - target.z) < 9 ? env.person : null;
    operator.update(env.dt, env.time, target, ground, order.state, near, env.still);
    // A name tag an arm's length from the eyes would fill the view: it is read from a few steps away.
    const stands = operator.position();
    operator.showTag(!env.person || Math.hypot(env.person.x - stands.x, env.person.z - stands.z, env.person.y - stands.y) > 2.4);
    const tagKey = `${order.agent_label}|${order.code}|${order.state}`;
    if (tagKey !== this.tagKey) {
      this.tagKey = tagKey;
      paintTag(operator.tagCanvas, order, this.hueOf(order), this.say);
      operator.tagTexture.needsUpdate = true;
    }
  }

  dispose(): void {
    this.dropOperator();
    this.sled.dispose();
    this.sign.texture.dispose();
    this.bench.texture.dispose();
    for (const board of Object.values(this.consoles)) {
      board.texture.dispose();
      board.lamp.dispose();
    }
    for (const belt of this.belts) belt.texture.dispose();
    disposeGeometries(this.group);
    disposeGeometries(this.stopGroup);
  }
}
