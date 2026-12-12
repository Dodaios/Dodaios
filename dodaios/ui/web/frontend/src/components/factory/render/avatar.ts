import {
  BoxGeometry,
  CylinderGeometry,
  Group,
  Mesh,
  PlaneGeometry,
  SphereGeometry,
  type BufferGeometry,
} from "three";

import type { FactoryPbrMaterials } from "./pbrMaterials";

/**
 * Articulated Third-Person Factory Director Avatar.
 *
 * Clean modern robotics-lab silhouette (white precision jacket, dark titanium
 * harness, visor helmet with glowing cyan telemetry strip, articulated legs,
 * arms, and head with grounded contact shadow and real-time shadow casting).
 */

export interface DirectorAvatarHandle {
  readonly root: Group;
  update(x: number, y: number, z: number, yaw: number, stride: number, moving01: number, grounded: boolean, still: boolean): void;
  dispose(): void;
}

export function buildDirectorAvatar(mats: FactoryPbrMaterials): DirectorAvatarHandle {
  const root = new Group();
  root.name = "factory-director-avatar";
  const geos: BufferGeometry[] = [];
  const track = <T extends BufferGeometry>(g: T): T => { geos.push(g); return g; };

  const shadow = new Mesh(track(new PlaneGeometry(0.95, 0.95)).rotateX(-Math.PI * 0.5), mats.contactShadow);
  shadow.position.y = 0.008;
  root.add(shadow);

  const body = new Group();
  root.add(body);

  // Torso + back telemetry pack
  const torso = new Mesh(track(new BoxGeometry(0.44, 0.62, 0.25)), mats.chassisWhite);
  torso.position.y = 1.14;
  torso.castShadow = true;
  const harness = new Mesh(track(new BoxGeometry(0.46, 0.14, 0.27)), mats.titaniumDark);
  harness.position.y = 0.88;
  const pack = new Mesh(track(new BoxGeometry(0.28, 0.38, 0.13)), mats.titaniumDark);
  pack.position.set(0, 1.18, 0.18);
  pack.castShadow = true;
  const packLed = new Mesh(track(new BoxGeometry(0.18, 0.05, 0.03)), mats.subagentBlue);
  packLed.position.set(0, 1.28, 0.25);
  body.add(torso, harness, pack, packLed);

  // Head + visor helmet
  const head = new Group();
  head.position.set(0, 1.60, 0);
  const helmet = new Mesh(track(new SphereGeometry(0.155, 16, 12)), mats.chassisWhite);
  helmet.castShadow = true;
  const visor = new Mesh(track(new BoxGeometry(0.24, 0.11, 0.12)), mats.darkGlass);
  visor.position.set(0, 0.01, -0.11);
  const visorStrip = new Mesh(track(new BoxGeometry(0.22, 0.022, 0.02)), mats.subagentBlue);
  visorStrip.position.set(0, 0.01, -0.175);
  head.add(helmet, visor, visorStrip);
  body.add(head);

  const makeLimb = (x: number, y: number, len: number, r: number, isLeg: boolean): Group => {
    const pivot = new Group();
    pivot.position.set(x, y, 0);
    const seg = new Mesh(track(new CylinderGeometry(r, r * 0.9, len, 10)), isLeg ? mats.titaniumDark : mats.chassisWhite);
    seg.position.y = -len * 0.5;
    seg.castShadow = true;
    pivot.add(seg);
    if (isLeg) {
      const boot = new Mesh(track(new BoxGeometry(0.14, 0.1, 0.24)), mats.safetyAmber);
      boot.position.set(0, -len + 0.05, -0.04);
      boot.castShadow = true;
      pivot.add(boot);
    }
    body.add(pivot);
    return pivot;
  };

  const legL = makeLimb(-0.12, 0.80, 0.78, 0.075, true);
  const legR = makeLimb(0.12, 0.80, 0.78, 0.075, true);
  const armL = makeLimb(-0.30, 1.40, 0.58, 0.058, false);
  const armR = makeLimb(0.30, 1.40, 0.58, 0.058, false);

  return {
    root,
    update(x, y, z, yaw, stride, moving01, grounded, still): void {
      root.position.set(x, y, z);
      root.rotation.y = yaw;
      if (!grounded) {
        legL.rotation.x = 0.35;
        legR.rotation.x = -0.25;
        armL.rotation.x = -0.4;
        armR.rotation.x = -0.4;
        return;
      }
      const swing = still ? 0 : Math.sin(stride) * 0.58 * Math.min(1, moving01);
      legL.rotation.x = swing;
      legR.rotation.x = -swing;
      armL.rotation.x = -swing * 0.65;
      armR.rotation.x = swing * 0.65;
      body.position.y = still ? 0 : Math.abs(Math.sin(stride)) * 0.035 * Math.min(1, moving01);
    },
    dispose(): void {
      for (const g of geos) g.dispose();
      root.clear();
    },
  };
}
