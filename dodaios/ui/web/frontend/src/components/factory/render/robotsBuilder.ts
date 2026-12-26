import {
  AdditiveBlending,
  BoxGeometry,
  CanvasTexture,
  Color,
  CylinderGeometry,
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  PlaneGeometry,
  SphereGeometry,
  SRGBColorSpace,
  TorusGeometry,
  type BufferGeometry,
  type Material,
  type Texture,
} from "three";

import { agentLogoAsset } from "@/components/agentic/AgentMark";
import { mascotSolidFor } from "@/components/agentic/sidePanel/sim/mascotGeometry";
import { mascotSpecFor } from "@/components/agentic/sidePanel/sim/mascotSpecs";

import {
  BAY_COUNT,
  robotBaseWorld,
  SUBAGENT_BAY_COUNT,
  SUBAGENT_BAY_XS,
  SUBAGENT_BAY_Z,
} from "../sim/hallLayout";
import { ASSEMBLER_ARM_DIMS, solveArmIK } from "../sim/ik";
import type {
  AgvShuttleState,
  AssemblerArmState,
  LeadRobotState,
  ProductionLineState,
  ScoutDroneState,
  SubAgentRobotState,
  Vec3,
} from "../sim/types";
import type { FactoryPbrMaterials } from "./pbrMaterials";

/**
 * Articulated 3D Robot Fleet for the Precision Gigafactory:
 * - 6-Axis Articulated Industrial Assembly Robot Arms (exact IK joints + gripper jaws + weld arc)
 * - Lead Architect Commander Robots (carrying each coding agent's real 3D emblem/mascot)
 * - Quad-Ducted Repo Archive Scout Drones (spinning rotors + file-cassette claw)
 * - Autonomous Yielding Logistics AGV Shuttles (LiDAR fan + yield strobe)
 * - 4 North-Bay Specialist Sub-Agent Robots.
 */

const pictureCache = new Map<string, CanvasTexture>();

function loadAgentPicture(url: string, onReady: (tex: Texture) => void): void {
  const cached = pictureCache.get(url);
  if (cached) {
    onReady(cached);
    return;
  }
  if (typeof Image === "undefined" || typeof document === "undefined") return;
  const img = new Image();
  img.onload = () => {
    const c = document.createElement("canvas");
    c.width = c.height = 256;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(img, 0, 0, 256, 256);
    const tex = new CanvasTexture(c);
    tex.colorSpace = SRGBColorSpace;
    tex.needsUpdate = true;
    pictureCache.set(url, tex);
    onReady(tex);
  };
  img.src = url;
}

interface AssemblerArmRig {
  readonly root: Group;
  readonly basePos: Vec3;
  readonly waist: Group;
  readonly shoulder: Group;
  readonly elbow: Group;
  readonly wrist: Group;
  readonly jawL: Mesh;
  readonly jawR: Mesh;
  readonly weldFlash: Mesh;
  update(state: AssemblerArmState, time: number): void;
}

interface LeadArchitectRig {
  readonly root: Group;
  readonly armL: Group;
  readonly armR: Group;
  readonly headPivot: Group;
  readonly emblemMount: Group;
  readonly ringMat: MeshStandardMaterial;
  readonly visorMat: MeshStandardMaterial;
  boundAgent: string;
  update(state: LeadRobotState, agent: string, hue: number, sessionId: string | null, time: number): void;
}

interface ScoutDroneRig {
  readonly root: Group;
  readonly rotors: Mesh[];
  readonly cassette: Mesh;
  readonly beam: Mesh;
  update(state: ScoutDroneState, time: number): void;
}

interface AgvShuttleRig {
  readonly root: Group;
  readonly lidarMat: MeshBasicMaterial;
  readonly beaconMat: MeshStandardMaterial;
  update(state: AgvShuttleState, time: number): void;
}

interface SubAgentRig {
  readonly root: Group;
  readonly armL: Group;
  readonly armR: Group;
  readonly radar: Mesh;
  readonly visorMat: MeshStandardMaterial;
  update(state: SubAgentRobotState | null, slot: number, time: number): void;
}

export interface RobotFleetHandle {
  readonly group: Group;
  readonly pickables: Object3D[];
  sync(lines: readonly ProductionLineState[], subAgents: readonly SubAgentRobotState[], time: number): void;
  dispose(): void;
}

export function buildRobotFleet(mats: FactoryPbrMaterials): RobotFleetHandle {
  const group = new Group();
  group.name = "factory-robot-fleet";
  const ownedGeos: BufferGeometry[] = [];
  const ownedMats: Material[] = [];
  const pickables: Object3D[] = [];
  const trackGeo = <T extends BufferGeometry>(g: T): T => { ownedGeos.push(g); return g; };
  const trackMat = <T extends Material>(m: T): T => { ownedMats.push(m); return m; };

  const armRigs: AssemblerArmRig[] = [];
  const leadRigs: LeadArchitectRig[] = [];
  const droneRigs: ScoutDroneRig[] = [];
  const agvRigs: AgvShuttleRig[] = [];
  const subRigs: SubAgentRig[] = [];

  // Shared geometries across all 3 bays
  const pedGeo = trackGeo(new CylinderGeometry(0.46, 0.56, 0.85, 20));
  const collarGeo = trackGeo(new CylinderGeometry(0.49, 0.49, 0.1, 20));
  const turretGeo = trackGeo(new CylinderGeometry(0.36, 0.42, 0.44, 20));
  const drumGeo = trackGeo(new CylinderGeometry(0.22, 0.22, 0.34, 18));
  drumGeo.rotateX(Math.PI * 0.5);
  const upperGeo = trackGeo(new BoxGeometry(0.24, ASSEMBLER_ARM_DIMS.upperLen, 0.24));
  const pistonGeo = trackGeo(new CylinderGeometry(0.055, 0.055, ASSEMBLER_ARM_DIMS.upperLen * 0.72, 10));
  const forearmGeo = trackGeo(new BoxGeometry(0.18, ASSEMBLER_ARM_DIMS.forearmLen, 0.18));
  const wristHubGeo = trackGeo(new CylinderGeometry(0.11, 0.13, 0.2, 14));
  const jawGeo = trackGeo(new BoxGeometry(0.05, 0.18, 0.14));
  const flashGeo = trackGeo(new SphereGeometry(0.11, 10, 8));

  for (let bay = 0; bay < BAY_COUNT; bay += 1) {
    // --- 1. 6-Axis Articulated Industrial Assembly Robot Arm ---
    const basePos = robotBaseWorld(bay);
    const armRoot = new Group();
    armRoot.name = `bay-${bay}-assembler-arm`;
    armRoot.position.set(basePos.x, 0, basePos.z);

    const ped = new Mesh(pedGeo, mats.titaniumDark);
    ped.position.y = basePos.y * 0.5;
    ped.castShadow = true;
    ped.receiveShadow = true;
    const collar = new Mesh(collarGeo, mats.safetyAmber);
    collar.position.y = basePos.y - 0.05;
    const pedShadow = new Mesh(trackGeo(new PlaneGeometry(1.6, 1.6)).rotateX(-Math.PI * 0.5), mats.contactShadow);
    pedShadow.position.y = 0.008;
    armRoot.add(ped, collar, pedShadow);

    const waist = new Group();
    waist.position.y = basePos.y;
    const turret = new Mesh(turretGeo, mats.chassisWhite);
    turret.position.y = 0.22;
    turret.castShadow = true;
    const shoulderDrum = new Mesh(drumGeo, mats.titaniumDark);
    shoulderDrum.position.set(ASSEMBLER_ARM_DIMS.shoulderOffset, ASSEMBLER_ARM_DIMS.shoulderHeight, 0);
    waist.add(turret, shoulderDrum);

    const shoulder = new Group();
    shoulder.position.set(ASSEMBLER_ARM_DIMS.shoulderOffset, ASSEMBLER_ARM_DIMS.shoulderHeight, 0);
    const upperMesh = new Mesh(upperGeo, mats.chassisWhite);
    upperMesh.position.y = ASSEMBLER_ARM_DIMS.upperLen * 0.5;
    upperMesh.castShadow = true;
    const piston = new Mesh(pistonGeo, mats.chromeRod);
    piston.position.set(-0.14, ASSEMBLER_ARM_DIMS.upperLen * 0.42, 0);
    const stripe = new Mesh(trackGeo(new BoxGeometry(0.255, 0.18, 0.255)), mats.safetyAmber);
    stripe.position.y = ASSEMBLER_ARM_DIMS.upperLen * 0.72;
    shoulder.add(upperMesh, piston, stripe);

    const elbow = new Group();
    elbow.position.y = ASSEMBLER_ARM_DIMS.upperLen;
    const elbowDrum = new Mesh(drumGeo, mats.titaniumDark);
    elbowDrum.scale.setScalar(0.84);
    const forearmMesh = new Mesh(forearmGeo, mats.aluminumBrushed);
    forearmMesh.position.y = ASSEMBLER_ARM_DIMS.forearmLen * 0.5;
    forearmMesh.castShadow = true;
    elbow.add(elbowDrum, forearmMesh);
    shoulder.add(elbow);

    const wrist = new Group();
    wrist.position.y = ASSEMBLER_ARM_DIMS.forearmLen;
    const wristHub = new Mesh(wristHubGeo, mats.titaniumDark);
    wristHub.position.y = 0.12;
    const jawL = new Mesh(jawGeo, mats.safetyAmber);
    const jawR = new Mesh(jawGeo, mats.safetyAmber);
    jawL.position.set(-0.1, 0.28, 0);
    jawR.position.set(0.1, 0.28, 0);
    const weldFlash = new Mesh(flashGeo, mats.weldAmber);
    weldFlash.position.set(0, ASSEMBLER_ARM_DIMS.toolDrop, 0);
    weldFlash.visible = false;
    wrist.add(wristHub, jawL, jawR, weldFlash);
    elbow.add(wrist);

    waist.add(shoulder);
    armRoot.add(waist);
    group.add(armRoot);

    armRigs.push({
      root: armRoot,
      basePos,
      waist,
      shoulder,
      elbow,
      wrist,
      jawL,
      jawR,
      weldFlash,
      update(state, time) {
        const joints = solveArmIK(basePos, state.target, ASSEMBLER_ARM_DIMS);
        waist.rotation.y = joints.waistYaw;
        // Local +Y rotated around Z by -angle tilts toward local +X.
        shoulder.rotation.z = -joints.shoulderPitch;
        elbow.rotation.z = -joints.elbowPitch;
        wrist.rotation.z = -joints.wristPitch;

        const jawOff = state.gripperClosed ? 0.055 : 0.135;
        jawL.position.x = -jawOff;
        jawR.position.x = jawOff;

        weldFlash.visible = state.welding;
        if (state.welding) {
          weldFlash.scale.setScalar(0.75 + 0.55 * Math.abs(Math.sin(time * 42 + bay)));
        }
      },
    });

    // --- 2. Lead Architect Commander Robot (with real Coding Agent Emblem!) ---
    const leadRoot = new Group();
    leadRoot.name = `bay-${bay}-lead-robot`;
    const ringMat = trackMat(
      new MeshStandardMaterial({
        color: "#38bdf8",
        emissive: new Color("#0ea5e9"),
        emissiveIntensity: 1.5,
        toneMapped: false,
      }),
    );
    const visorMat = trackMat(
      new MeshStandardMaterial({
        color: "#38bdf8",
        emissive: new Color("#38bdf8"),
        emissiveIntensity: 1.35,
        toneMapped: false,
      }),
    );
    const baseRing = new Mesh(trackGeo(new TorusGeometry(0.46, 0.04, 10, 28)), ringMat);
    baseRing.rotation.x = Math.PI * 0.5;
    baseRing.position.y = 0.05;
    const wheelBase = new Mesh(trackGeo(new CylinderGeometry(0.38, 0.44, 0.24, 18)), mats.titaniumDark);
    wheelBase.position.y = 0.14;
    wheelBase.castShadow = true;
    const spine = new Mesh(trackGeo(new CylinderGeometry(0.14, 0.18, 0.62, 12)), mats.aluminumBrushed);
    spine.position.y = 0.55;
    const chest = new Mesh(trackGeo(new BoxGeometry(0.56, 0.54, 0.34)), mats.chassisWhite);
    chest.position.y = 1.08;
    chest.castShadow = true;
    const chestVisor = new Mesh(trackGeo(new BoxGeometry(0.38, 0.12, 0.04)), visorMat);
    chestVisor.position.set(0.0, 1.14, 0.175);

    const armL = new Group();
    armL.position.set(-0.36, 1.26, 0);
    const armLMesh = new Mesh(trackGeo(new BoxGeometry(0.12, 0.52, 0.12)), mats.titaniumDark);
    armLMesh.position.y = -0.24;
    armLMesh.castShadow = true;
    armL.add(armLMesh);

    const armR = new Group();
    armR.position.set(0.36, 1.26, 0);
    const armRMesh = new Mesh(trackGeo(new BoxGeometry(0.12, 0.52, 0.12)), mats.titaniumDark);
    armRMesh.position.y = -0.24;
    armRMesh.castShadow = true;
    armR.add(armRMesh);

    const headPivot = new Group();
    headPivot.position.set(0, 1.48, 0);
    const helmet = new Mesh(trackGeo(new BoxGeometry(0.42, 0.34, 0.36)), mats.titaniumDark);
    helmet.castShadow = true;
    const emblemMount = new Group();
    emblemMount.position.set(0, 0.02, 0.20);
    headPivot.add(helmet, emblemMount);

    const leadShadow = new Mesh(trackGeo(new PlaneGeometry(1.15, 1.15)).rotateX(-Math.PI * 0.5), mats.contactShadow);
    leadShadow.position.y = 0.008;
    leadRoot.add(baseRing, wheelBase, spine, chest, chestVisor, armL, armR, headPivot, leadShadow);
    leadRoot.userData.bayIndex = bay;
    leadRoot.userData.station = "intake";
    pickables.push(leadRoot);
    group.add(leadRoot);

    const leadRig: LeadArchitectRig = {
      root: leadRoot,
      armL,
      armR,
      headPivot,
      emblemMount,
      ringMat,
      visorMat,
      boundAgent: "",
      update(state, agent, hue, sessionId, time) {
        leadRoot.visible = sessionId !== null;
        if (!sessionId) return;
        leadRoot.position.set(state.pos.x, Math.max(0, Math.sin(state.bobPhase) * 0.02), state.pos.z);
        // Robot local +Z is forward; align with world yaw (where 0 = +X).
        leadRoot.rotation.y = state.yaw + Math.PI * 0.5;
        leadRoot.userData.orderSessionId = sessionId;
        leadRoot.traverse((n) => { n.userData.orderSessionId = sessionId; });

        const color = new Color().setHSL(hue / 360, 0.82, 0.56);
        ringMat.color.copy(color);
        ringMat.emissive.copy(color);

        if (state.attention === "approval") {
          visorMat.emissive.set("#f59e0b");
          visorMat.emissiveIntensity = 1.6 + 0.8 * Math.abs(Math.sin(time * 6));
          armR.rotation.x = -2.4 + Math.sin(time * 7) * 0.35;
          armL.rotation.x = -0.3;
        } else if (state.attention === "alert") {
          visorMat.emissive.set("#ef4444");
          visorMat.emissiveIntensity = 1.8;
          armL.rotation.x = -0.7;
          armR.rotation.x = -0.7;
        } else if (state.attention === "celebrating") {
          visorMat.emissive.set("#10b981");
          visorMat.emissiveIntensity = 1.7;
          armL.rotation.x = -1.2 + Math.sin(time * 4) * 0.25;
          armR.rotation.x = -1.2 - Math.sin(time * 4) * 0.25;
        } else {
          visorMat.emissive.copy(color);
          visorMat.emissiveIntensity = 1.1 + state.thoughtPulse * 1.2;
          armL.rotation.x = -0.45 + Math.sin(time * 2.2 + bay) * 0.15;
          armR.rotation.x = -0.45 - Math.sin(time * 2.2 + bay) * 0.15;
        }
        headPivot.rotation.y = Math.sin(time * 1.3 + bay) * 0.24;

        // Build/swap the real coding agent's 3D mascot emblem once per agent type.
        if (agent && leadRig.boundAgent !== agent) {
          leadRig.boundAgent = agent;
          emblemMount.clear();
          const spec = mascotSpecFor(agent);
          const solid = mascotSolidFor(agent);
          const paint = spec?.paint ?? "ink";
          const picMat = trackMat(
            new MeshStandardMaterial({ color: "#cbd5e1", roughness: 0.4, metalness: 0.1, emissive: new Color(0.18, 0.18, 0.18) }),
          );
          if (paint === "picture") {
            const logoUrl = agentLogoAsset(agent)?.url;
            if (logoUrl) {
              loadAgentPicture(logoUrl, (tex) => {
                picMat.map = tex;
                picMat.emissiveMap = tex;
                picMat.needsUpdate = true;
              });
            }
          }
          const badge = new Group();
          for (const part of solid.parts) {
            let m: MeshStandardMaterial;
            if (part.eye) m = trackMat(new MeshStandardMaterial({ color: "#0f172a", roughness: 0.2 }));
            else if (paint === "picture") m = picMat;
            else {
              const col = paint === "flat" && part.fill ? part.fill : "#e2edf8";
              m = trackMat(new MeshStandardMaterial({ color: col, emissive: new Color(col), emissiveIntensity: 0.35, roughness: 0.35 }));
            }
            badge.add(new Mesh(part.geometry, m));
          }
          badge.scale.setScalar(0.32);
          badge.position.y = -0.15;
          emblemMount.add(badge);
        }
      },
    };
    leadRigs.push(leadRig);

    // --- 3. Quad-Ducted Repo Archive Scout Drone ---
    const droneRoot = new Group();
    droneRoot.name = `bay-${bay}-scout-drone`;
    const hull = new Mesh(trackGeo(new BoxGeometry(0.62, 0.2, 0.56)), mats.chassisWhite);
    hull.castShadow = true;
    const droneStripe = new Mesh(trackGeo(new BoxGeometry(0.64, 0.05, 0.58)), mats.safetyAmber);
    const rotors: Mesh[] = [];
    const ductGeo = trackGeo(new TorusGeometry(0.18, 0.032, 8, 16));
    ductGeo.rotateX(Math.PI * 0.5);
    const bladeGeo = trackGeo(new BoxGeometry(0.3, 0.015, 0.05));
    for (const [rx, rz] of [[-0.38, -0.34], [0.38, -0.34], [-0.38, 0.34], [0.38, 0.34]] as const) {
      const duct = new Mesh(ductGeo, mats.titaniumDark);
      duct.position.set(rx, 0.04, rz);
      const blade = new Mesh(bladeGeo, mats.subagentBlue);
      blade.position.set(rx, 0.05, rz);
      rotors.push(blade);
      droneRoot.add(duct, blade);
    }
    const cassette = new Mesh(trackGeo(new BoxGeometry(0.36, 0.22, 0.14)), mats.subagentBlue);
    cassette.position.y = -0.24;
    const beam = new Mesh(
      trackGeo(new CylinderGeometry(0.06, 0.42, 1.4, 12, 1, true)),
      trackMat(
        new MeshBasicMaterial({
          color: "#38bdf8",
          transparent: true,
          opacity: 0.18,
          blending: AdditiveBlending,
          depthWrite: false,
        }),
      ),
    );
    beam.position.y = -0.82;
    droneRoot.add(hull, droneStripe, cassette, beam);
    group.add(droneRoot);

    droneRigs.push({
      root: droneRoot,
      rotors,
      cassette,
      beam,
      update(state, time) {
        droneRoot.position.set(state.pos.x, state.pos.y, state.pos.z);
        droneRoot.rotation.y = state.yaw;
        droneRoot.rotation.z = state.pitch;
        const spin = state.active ? 32 : 12;
        for (const r of rotors) r.rotation.y = time * spin;
        cassette.visible = state.phase === "to_intake" || state.phase === "fetch";
        beam.visible = state.phase === "fetch";
      },
    });

    // --- 4. Autonomous Yielding Logistics AGV Shuttle ---
    const agvRoot = new Group();
    agvRoot.name = `bay-${bay}-agv-shuttle`;
    const agvBody = new Mesh(trackGeo(new BoxGeometry(1.52, 0.38, 1.14)), mats.titaniumDark);
    agvBody.position.y = 0.26;
    agvBody.castShadow = true;
    agvBody.receiveShadow = true;
    const agvTrim = new Mesh(trackGeo(new BoxGeometry(1.58, 0.1, 1.18)), mats.safetyAmber);
    agvTrim.position.y = 0.48;
    const agvDeck = new Mesh(trackGeo(new BoxGeometry(1.38, 0.05, 1.0)), mats.aluminumBrushed);
    agvDeck.position.y = 0.54;
    const wheelGeo = trackGeo(new CylinderGeometry(0.14, 0.14, 0.12, 14));
    wheelGeo.rotateX(Math.PI * 0.5);
    for (const wx of [-0.52, 0.52]) {
      for (const wz of [-0.56, 0.56]) {
        const w = new Mesh(wheelGeo, mats.cableRubber);
        w.position.set(wx, 0.14, wz);
        agvRoot.add(w);
      }
    }
    const lidarMat = trackMat(
      new MeshBasicMaterial({
        color: "#22d3ee",
        transparent: true,
        opacity: 0.28,
        blending: AdditiveBlending,
        depthWrite: false,
      }),
    );
    const lidarFan = new Mesh(trackGeo(new PlaneGeometry(1.25, 1.25)).rotateX(-Math.PI * 0.5), lidarMat);
    lidarFan.position.set(1.25, 0.03, 0);
    const beaconMat = trackMat(
      new MeshStandardMaterial({
        color: "#22d3ee",
        emissive: new Color("#06b6d4"),
        emissiveIntensity: 1.5,
        toneMapped: false,
      }),
    );
    const beacon = new Mesh(trackGeo(new CylinderGeometry(0.08, 0.09, 0.16, 12)), beaconMat);
    beacon.position.set(0.64, 0.62, 0);
    const agvShadow = new Mesh(trackGeo(new PlaneGeometry(2.0, 1.6)).rotateX(-Math.PI * 0.5), mats.contactShadow);
    agvShadow.position.y = 0.008;
    agvRoot.add(agvBody, agvTrim, agvDeck, lidarFan, beacon, agvShadow);
    group.add(agvRoot);

    agvRigs.push({
      root: agvRoot,
      lidarMat,
      beaconMat,
      update(state, time) {
        agvRoot.position.set(state.pos.x, 0, state.pos.z);
        agvRoot.rotation.y = state.yaw;
        if (state.yielding) {
          lidarMat.color.set("#f59e0b");
          lidarMat.opacity = 0.45 + 0.35 * Math.abs(Math.sin(time * 10));
          beaconMat.emissive.set("#f59e0b");
          beaconMat.emissiveIntensity = 2.2;
        } else {
          lidarMat.color.set("#22d3ee");
          lidarMat.opacity = state.phase === "parked" ? 0.12 : 0.32;
          beaconMat.emissive.set("#06b6d4");
          beaconMat.emissiveIntensity = state.phase === "parked" ? 0.4 : 1.5;
        }
      },
    });
  }

  // --- 5. Four North-Wall Specialist Sub-Agent Robots ---
  for (let slot = 0; slot < SUBAGENT_BAY_COUNT; slot += 1) {
    const subRoot = new Group();
    subRoot.name = `subagent-robot-${slot}`;
    const sBase = new Mesh(trackGeo(new CylinderGeometry(0.36, 0.42, 0.24, 16)), mats.titaniumDark);
    sBase.position.y = 0.12;
    sBase.castShadow = true;
    const sBody = new Mesh(trackGeo(new BoxGeometry(0.48, 0.68, 0.36)), mats.chassisWhite);
    sBody.position.y = 0.66;
    sBody.castShadow = true;
    const sHead = new Mesh(trackGeo(new BoxGeometry(0.38, 0.28, 0.32)), mats.titaniumDark);
    sHead.position.y = 1.18;
    const visorMat = trackMat(
      new MeshStandardMaterial({
        color: "#38bdf8",
        emissive: new Color("#0ea5e9"),
        emissiveIntensity: 1.4,
        toneMapped: false,
      }),
    );
    const visor = new Mesh(trackGeo(new BoxGeometry(0.32, 0.09, 0.04)), visorMat);
    visor.position.set(0, 1.18, 0.17);
    const radar = new Mesh(trackGeo(new BoxGeometry(0.34, 0.05, 0.05)), mats.subagentBlue);
    radar.position.set(0, 1.38, 0);
    const armL = new Group();
    armL.position.set(-0.32, 0.88, 0);
    armL.add(new Mesh(trackGeo(new BoxGeometry(0.1, 0.42, 0.1)), mats.aluminumBrushed).translateY(-0.2));
    const armR = new Group();
    armR.position.set(0.32, 0.88, 0);
    armR.add(new Mesh(trackGeo(new BoxGeometry(0.1, 0.42, 0.1)), mats.aluminumBrushed).translateY(-0.2));
    const subShadow = new Mesh(trackGeo(new PlaneGeometry(1.05, 1.05)).rotateX(-Math.PI * 0.5), mats.contactShadow);
    subShadow.position.y = 0.008;
    subRoot.add(sBase, sBody, sHead, visor, radar, armL, armR, subShadow);
    subRoot.position.set(SUBAGENT_BAY_XS[slot], 0, SUBAGENT_BAY_Z);
    group.add(subRoot);

    subRigs.push({
      root: subRoot,
      armL,
      armR,
      radar,
      visorMat,
      update(state, baySlot, time) {
        if (!state) {
          subRoot.position.set(SUBAGENT_BAY_XS[baySlot], 0, SUBAGENT_BAY_Z);
          subRoot.rotation.y = 0;
          visorMat.emissiveIntensity = 0.25;
          radar.rotation.y = 0;
          armL.rotation.x = 0;
          armR.rotation.x = 0;
          return;
        }
        subRoot.position.set(state.pos.x, 0, state.pos.z);
        subRoot.rotation.y = state.yaw + Math.PI * 0.5;
        visorMat.emissiveIntensity = 1.65;
        radar.rotation.y = time * 4.5;
        armL.rotation.x = -0.6 + Math.sin(time * 5 + baySlot) * 0.22;
        armR.rotation.x = -0.6 - Math.sin(time * 5 + baySlot) * 0.22;
      },
    });
  }

  return {
    group,
    pickables,
    sync(lines, subAgents, time): void {
      for (let i = 0; i < BAY_COUNT; i += 1) {
        const line = lines[i];
        if (!line) continue;
        armRigs[i].update(line.arm, time);
        leadRigs[i].update(line.lead, line.order?.agent ?? "", line.hue, line.sessionId, time);
        droneRigs[i].update(line.drone, time);
        agvRigs[i].update(line.agv, time);
      }
      for (let slot = 0; slot < SUBAGENT_BAY_COUNT; slot += 1) {
        const activeSub = subAgents.find((s) => s.baySlot === slot) ?? null;
        subRigs[slot].update(activeSub, slot, time);
      }
    },
    dispose(): void {
      for (const g of ownedGeos) g.dispose();
      for (const m of ownedMats) m.dispose();
      group.clear();
    },
  };
}
