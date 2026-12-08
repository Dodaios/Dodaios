import { Group, Vector3 } from "three";
import { describe, expect, it } from "vitest";

import type { FactoryOrder, OrderArtifact, OrderCheck, OrderRevision } from "./orders";
import {
  SPECIALIST_WORKSHOP_IDS,
  WORKSHOP_IDS,
  aggregateWorkshopActivity,
  routeOrderToWorkshops,
  type CheckKind,
} from "./workshopRouter";
import {
  AUDIT_CAMERA_PRESETS,
  AUDIT_CAMERA_PRESET_IDS,
  HUB_DOCK_RADIUS,
  HUB_DOCK_Y,
  HUB_WALKWAY_OUTER,
  SHAFT_WALL_RADIUS,
  SPECIALIST_SITES,
  TRAM_LOOP_RADIUS,
  TRUNK_ANGLES_DEG,
  WORKSHOP_EXIT_LOCAL,
  WORKSHOP_SITES,
  WORKSHOP_SITE_LIST,
  buildTramLoopCurve,
  buildViaductCurve,
  siteToWorld,
  trunkDockPoint,
  type AuditCameraPresetId,
} from "../world/topology";

function makeOrder(id: string, over: Partial<FactoryOrder> = {}): FactoryOrder {
  return {
    session_id: id,
    code: id.slice(0, 6).padEnd(6, "0"),
    title: `Task ${id}`,
    provider: "test-provider",
    agent: "agent",
    agent_label: "Agent",
    model: "",
    folder: "project",
    started_by: "",
    running: true,
    updated_ms: 1000,
    order: { turn_id: `${id}-t1`, number: 1, text: "Implement feature", started_ms: 900 },
    state: "working",
    waiting_on: [],
    question: null,
    revisions: 0,
    files: 0,
    revision: null,
    lineage: [],
    changed: [],
    check: null,
    checks: 0,
    artifacts: [],
    finished: null,
    seq: 1,
    ...over,
  };
}

function makeEdit(
  id: string,
  number: number,
  path: string,
  oldStr = "const a = 1;",
  newStr = "const a = 2;",
): OrderRevision {
  return {
    id,
    number,
    call_id: `call-${id}`,
    tool: "Edit",
    input: { file_path: path, old_string: oldStr, new_string: newStr },
    path,
    at_ms: 1000 + number,
    by_subagent: false,
  };
}

function makeArtifact(kind: OrderArtifact["kind"], name: string, url: string): OrderArtifact {
  return {
    id: `art-${name}`,
    kind,
    name,
    path: `out/${name}`,
    size: 128,
    modified_ms: 2000,
    url,
  };
}

describe("workshopRouter: routing all 10 workshops", () => {
  it("exports all 10 ordered workshop IDs", () => {
    expect(WORKSHOP_IDS).toEqual(["w01", "w02", "w03", "w04", "w05", "w06", "w07", "w08", "w09", "w10"]);
    expect(SPECIALIST_WORKSHOP_IDS).toHaveLength(9);
  });

  it("routes single-revision code edits to W01 (Syntax Foundry) and W10", () => {
    const rev = makeEdit("r-syn-1", 1, "src/core/parser.ts", "const x = 1;", "const x = 2;");
    const routed = routeOrderToWorkshops(
      makeOrder("syntax", { revisions: 1, files: 1, revision: rev, changed: [rev] }),
    );
    expect(routed.primaryWorkshop).toBe("w01");
    expect(routed.deliverableKind).toBe("syntax");
    expect(routed.activeWorkshops).toEqual(["w01", "w10"]);
  });

  it("activates W02 (Code Assembly) when revisions >= 2 or diff lines >= 3", () => {
    const rev1 = makeEdit(
      "r-asm-1",
      1,
      "src/api/client.py",
      "def send():\n    return None",
      "def send():\n    wait()\n    res = call()\n    return res",
    );
    const rev2 = makeEdit("r-asm-2", 2, "src/api/limiter.py", "limit = 1", "limit = 5");
    const multiRev = routeOrderToWorkshops(
      makeOrder("assembly", { revisions: 2, files: 2, revision: rev2, changed: [rev2, rev1] }),
    );
    expect(multiRev.primaryWorkshop).toBe("w02");
    expect(multiRev.deliverableKind).toBe("code_slug");
    expect(multiRev.activeWorkshops).toEqual(["w01", "w02", "w10"]);

    const bigSingleDiff = routeOrderToWorkshops(
      makeOrder("bigdiff", { revisions: 1, files: 1, revision: rev1, changed: [rev1] }),
    );
    expect(bigSingleDiff.primaryWorkshop).toBe("w02");
    expect(bigSingleDiff.activeWorkshops).toEqual(["w01", "w02", "w10"]);
  });

  it("routes frontend files and page artifacts to W03 (App Surface Works)", () => {
    const rev = makeEdit("r-ui", 1, "src/components/Panel.tsx");
    const page = makeArtifact("page", "preview.html", "/artifacts/preview.html");
    const routed = routeOrderToWorkshops(
      makeOrder("ui", { revisions: 1, revision: rev, changed: [rev], artifacts: [page] }),
    );
    expect(routed.primaryWorkshop).toBe("w03");
    expect(routed.deliverableKind).toBe("ui_panel");
    expect(routed.pageArtifactUrl).toBe("/artifacts/preview.html");
    expect(routed.activeWorkshops).toContain("w03");
    expect(routed.activeWorkshops).toContain("w10");
  });

  it("routes data files and metrics/report keywords to W04 (Glass Diagram Works)", () => {
    const rev = makeEdit("r-data", 1, "reports/coverage.json");
    const routed = routeOrderToWorkshops(
      makeOrder("metrics", {
        title: "Generate analytics benchmark chart",
        revisions: 1,
        revision: rev,
        changed: [rev],
      }),
    );
    expect(routed.primaryWorkshop).toBe("w04");
    expect(routed.deliverableKind).toBe("glass_chart");
    expect(routed.activeWorkshops).toEqual(["w04", "w10"]);
  });

  it("routes audio files and speech/tts keywords to W05 (Sound Rolling Mill)", () => {
    const rev = makeEdit("r-audio", 1, "assets/voice_intro.wav");
    const routed = routeOrderToWorkshops(
      makeOrder("audio", {
        title: "Tune TTS voice waveform",
        revisions: 1,
        revision: rev,
        changed: [rev],
      }),
    );
    expect(routed.primaryWorkshop).toBe("w05");
    expect(routed.deliverableKind).toBe("waveform");
    expect(routed.activeWorkshops).toEqual(["w05", "w10"]);
  });

  it("routes image files and image artifacts to W06 (Image Printing Works)", () => {
    const image = makeArtifact("image", "poster.png", "/artifacts/poster.png");
    const routed = routeOrderToWorkshops(
      makeOrder("poster", { title: "Render launch poster", artifacts: [image] }),
    );
    expect(routed.primaryWorkshop).toBe("w06");
    expect(routed.deliverableKind).toBe("mosaic");
    expect(routed.imageArtifactUrl).toBe("/artifacts/poster.png");
    expect(routed.activeWorkshops).toEqual(["w06", "w10"]);
  });

  it("routes video/shader/animation orders to W07 (Film Works)", () => {
    const rev = makeEdit("r-film", 1, "renders/demo.mp4");
    const routed = routeOrderToWorkshops(
      makeOrder("film", { title: "Build shader replay animation", revisions: 1, revision: rev, changed: [rev] }),
    );
    expect(routed.primaryWorkshop).toBe("w07");
    expect(routed.deliverableKind).toBe("filmstrip");
    expect(routed.activeWorkshops).toEqual(["w07", "w10"]);
  });

  it("routes 3D model files and model artifacts to W08 (3D Model Works)", () => {
    const model = makeArtifact("model", "stag.glb", "/artifacts/stag.glb");
    const routed = routeOrderToWorkshops(
      makeOrder("model", { title: "Export faceted bronze stag", artifacts: [model] }),
    );
    expect(routed.primaryWorkshop).toBe("w08");
    expect(routed.deliverableKind).toBe("model_stag");
    expect(routed.modelArtifactUrl).toBe("/artifacts/stag.glb");
    expect(routed.activeWorkshops).toEqual(["w08", "w10"]);
  });

  it("routes world/scene/game/terrain/diorama code to W09 (Game World Works)", () => {
    const rev = makeEdit("r-world", 1, "src/world/terrain.ts");
    const routed = routeOrderToWorkshops(
      makeOrder("world", { title: "Build subterranean game diorama", revisions: 1, revision: rev, changed: [rev] }),
    );
    expect(routed.primaryWorkshop).toBe("w09");
    expect(routed.deliverableKind).toBe("diorama");
    expect(routed.activeWorkshops).toEqual(["w01", "w09", "w10"]);
  });

  it("excludes W10 when order.order is null (idle thread)", () => {
    const idle = routeOrderToWorkshops(makeOrder("idle-1", { order: null, state: "idle" }));
    expect(idle.activeWorkshops).not.toContain("w10");
    expect(idle.activeWorkshops).toEqual([]);
  });

  it("supports multi-workshop activation in deterministic canonical order", () => {
    const rCode = makeEdit("r-mega-1", 1, "src/world/scene.ts", "a = 1;", "a = 2;\nb = 3;\nc = 4;");
    const rUi = makeEdit("r-mega-2", 2, "src/ui/Hud.tsx");
    const rData = makeEdit("r-mega-3", 3, "bench/metrics.csv");
    const image = makeArtifact("image", "preview.webp", "/img/preview.webp");
    const routed = routeOrderToWorkshops(
      makeOrder("mega", {
        title: "Audio voice replay demo",
        revisions: 3,
        files: 3,
        revision: rData,
        changed: [rData, rUi, rCode],
        artifacts: [image],
      }),
    );
    expect(routed.activeWorkshops).toEqual(["w01", "w02", "w03", "w04", "w05", "w06", "w07", "w09", "w10"]);
    expect(routed.primaryWorkshop).toBe("w06");
  });
});

describe("workshopRouter: telemetry, snippets, checks, and aggregation", () => {
  it("extracts real diff snippets and falls back cleanly when no diff lines exist", () => {
    const empty = routeOrderToWorkshops(makeOrder("empty"));
    expect(empty.diffSnippets).toEqual(["if (ok) {", "run();", "}"]);

    const rev = makeEdit(
      "r-snip",
      1,
      "src/app.ts",
      "const oldVal = 0;",
      "const rate = 42;\nlimiter.acquire();\nreturn send(req);",
    );
    const withDiff = routeOrderToWorkshops(
      makeOrder("diffed", { revisions: 1, revision: rev, changed: [rev] }),
    );
    expect(withDiff.diffSnippets).toEqual(["const rate = 42;", "limiter.acquire();", "return send(req);"]);
  });

  it("produces deterministic 14 metricBars in [0.18, 1.0] and 28 waveformBars", () => {
    const sample = makeOrder("det-42", { revisions: 3, files: 2, checks: 1 });
    const first = routeOrderToWorkshops(sample);
    const second = routeOrderToWorkshops(sample);

    expect(first).toEqual(second);
    expect(first.metricBars).toHaveLength(14);
    for (const bar of first.metricBars) {
      expect(bar).toBeGreaterThanOrEqual(0.18);
      expect(bar).toBeLessThanOrEqual(1.0);
    }
    expect(first.waveformBars).toHaveLength(28);
    for (const bar of first.waveformBars) {
      expect(bar).toBeGreaterThanOrEqual(0.12);
      expect(bar).toBeLessThanOrEqual(1.0);
    }
  });

  it("maps checkStates accurately across pass, fail, stale, and unread outcomes", () => {
    const kinds: CheckKind[] = ["test", "types", "lint", "build", "gate"];
    for (const kind of kinds) {
      const check: OrderCheck = {
        id: `c-${kind}`,
        command: `run ${kind}`,
        kind,
        passed: true,
        summary: "ok",
        at_ms: 2000,
        revision: 2,
      };
      const passRoute = routeOrderToWorkshops(makeOrder("chk", { revisions: 2, check }));
      expect(passRoute.checkStates[kind]).toBe("pass");

      const failRoute = routeOrderToWorkshops(
        makeOrder("chk", { revisions: 2, check: { ...check, passed: false } }),
      );
      expect(failRoute.checkStates[kind]).toBe("fail");

      const staleByRev = routeOrderToWorkshops(makeOrder("chk", { revisions: 3, check }));
      expect(staleByRev.checkStates[kind]).toBe("stale");

      const unreadRoute = routeOrderToWorkshops(
        makeOrder("chk", { revisions: 2, check: { ...check, passed: null } }),
      );
      expect(unreadRoute.checkStates[kind]).toBe("stale");
    }
  });

  it("tracks needsApproval and delivered states accurately", () => {
    const qOrder = makeOrder("ask", {
      state: "question",
      question: { id: "q1", kind: "approval", asked_ms: 1500, prompts: [], tool: "Edit", summary: "Approve?" },
    });
    const dOrder = makeOrder("done", { state: "delivered" });
    expect(routeOrderToWorkshops(qOrder).needsApproval).toBe(true);
    expect(routeOrderToWorkshops(qOrder).delivered).toBe(false);
    expect(routeOrderToWorkshops(dOrder).needsApproval).toBe(false);
    expect(routeOrderToWorkshops(dOrder).delivered).toBe(true);
  });

  it("aggregates per-workshop activity and clamps intensities to [0, 1]", () => {
    const rA = makeEdit("r-agg-1", 1, "a.ts");
    const rB = makeEdit("r-agg-2", 1, "b.ts");
    const orders = [
      makeOrder("o1", { state: "working", revision: rA, changed: [rA] }),
      makeOrder("o2", { state: "working", revision: rB, changed: [rB] }),
      makeOrder("o3", { state: "question", artifacts: [makeArtifact("image", "p.png", "/p.png")] }),
      makeOrder("o4", { state: "delivered", artifacts: [makeArtifact("model", "m.glb", "/m.glb")] }),
    ];
    const activity = aggregateWorkshopActivity(orders);
    expect(activity.w01.activeCount).toBe(2);
    expect(activity.w01.workingCount).toBe(2);
    expect(activity.w01.intensity).toBe(1);
    expect(activity.w06.needsApprovalCount).toBe(1);
    expect(activity.w08.deliveredCount).toBe(1);
    expect(activity.w10.activeCount).toBe(4);
    expect(activity.w10.intensity).toBe(1);
    expect(activity.w05.activeCount).toBe(0);
    expect(activity.w05.intensity).toBe(0);
  });
});

describe("topology: spatial layout, viaduct curves, tram loop, and audit cameras", () => {
  it("defines all 10 workshops with exact coordinates and staggered elevations", () => {
    expect(WORKSHOP_SITE_LIST).toHaveLength(10);
    expect(WORKSHOP_SITES.w01.angleDeg).toBe(20);
    expect(WORKSHOP_SITES.w01.radius).toBe(44);
    expect(WORKSHOP_SITES.w01.y).toBe(6.0);
    expect(WORKSHOP_SITES.w07.y).toBe(10.0);
    expect(WORKSHOP_SITES.w09.trunkIndex).toBe(3);
    expect(WORKSHOP_SITES.w10).toMatchObject({ x: 0, y: 0, z: 0, radius: 0 });
  });

  it("orients every specialist workshop so local +X faces radially inward matching Three.js rotation.y", () => {
    for (const site of SPECIALIST_SITES) {
      const originWorld = siteToWorld(site, 0, 0, 0);
      const inwardWorld = siteToWorld(site, 10, 0, 0);
      expect(Math.hypot(originWorld.x, originWorld.z)).toBeCloseTo(site.radius, 5);
      expect(Math.hypot(inwardWorld.x, inwardWorld.z)).toBeCloseTo(site.radius - 10, 5);

      // Verify exact equivalence with Three.js Group rotation.y
      const group = new Group();
      group.position.set(site.x, site.y, site.z);
      group.rotation.y = site.yaw;
      group.updateMatrixWorld();
      const threeWorld = new Vector3(7.5, 0.35, -2.2).applyMatrix4(group.matrixWorld);
      const helperWorld = siteToWorld(site, 7.5, 0.35, -2.2);
      expect(helperWorld.distanceTo(threeWorld)).toBeLessThan(1e-6);
    }
  });

  it("maintains generous non-overlapping clearances between all 10 workshop decks and the tram loop", () => {
    for (let i = 0; i < SPECIALIST_SITES.length; i += 1) {
      const a = SPECIALIST_SITES[i];
      const radiusA = Math.hypot(a.deckWidth * 0.5, a.deckDepth * 0.5);

      // Clearance from W10 outer walkway (R = 17 m)
      expect(a.radius - a.deckWidth * 0.5).toBeGreaterThan(HUB_WALKWAY_OUTER + 15);
      // Clearance inside outer tram loop (R = 59 m)
      expect(a.radius + a.deckWidth * 0.5).toBeLessThan(TRAM_LOOP_RADIUS - 4);

      for (let j = i + 1; j < SPECIALIST_SITES.length; j += 1) {
        const b = SPECIALIST_SITES[j];
        const radiusB = Math.hypot(b.deckWidth * 0.5, b.deckDepth * 0.5);
        const horizontalDist = Math.hypot(a.x - b.x, a.z - b.z);
        expect(horizontalDist).toBeGreaterThan(radiusA + radiusB + 5.0);
      }
    }
  });

  it("builds smooth viaduct curves from each specialist exit bay to its assigned W10 trunk apron", () => {
    const [ex, ey, ez] = WORKSHOP_EXIT_LOCAL;
    for (const id of SPECIALIST_WORKSHOP_IDS) {
      const site = WORKSHOP_SITES[id];
      const curve = buildViaductCurve(id);
      const expectedStart = siteToWorld(site, ex, ey, ez);
      const expectedEnd = trunkDockPoint(site.trunkIndex, HUB_DOCK_RADIUS, HUB_DOCK_Y);

      expect(curve.getPoint(0).distanceTo(expectedStart)).toBeLessThan(1e-4);
      expect(curve.getPoint(1).distanceTo(expectedEnd)).toBeLessThan(1e-4);

      const trunkAngleRad = (TRUNK_ANGLES_DEG[site.trunkIndex] * Math.PI) / 180;
      expect(expectedEnd.x).toBeCloseTo(Math.cos(trunkAngleRad) * HUB_DOCK_RADIUS, 4);
      expect(expectedEnd.z).toBeCloseTo(Math.sin(trunkAngleRad) * HUB_DOCK_RADIUS, 4);

      // Verify smooth radial inward convergence and a gentle grade (no erratic jumps). A rail
      // may climb a little where it comes back up out of an underpass below a walk bridge.
      let prev: Vector3 | null = null;
      let prevR = Infinity;
      for (let step = 0; step <= 24; step += 1) {
        const pt = curve.getPoint(step / 24);
        const r = Math.hypot(pt.x, pt.z);
        expect(r).toBeLessThanOrEqual(prevR + 0.25);
        if (prev) expect(Math.abs(pt.y - prev.y)).toBeLessThanOrEqual(0.6 * Math.hypot(pt.x - prev.x, pt.z - prev.z) + 0.05);
        expect(r).toBeGreaterThanOrEqual(HUB_DOCK_RADIUS - 0.15);
        prevR = r;
        prev = pt;
      }
    }
  });

  it("builds a closed tram loop passing near every specialist platform with a South overlook dip", () => {
    const loop = buildTramLoopCurve();
    expect(loop.closed).toBe(true);
    expect(loop.getPoint(0).distanceTo(loop.getPoint(1))).toBeLessThan(1e-5);

    const samples = loop.getPoints(360);
    let minY = Infinity;
    for (const pt of samples) {
      const r = Math.hypot(pt.x, pt.z);
      expect(r).toBeGreaterThan(TRAM_LOOP_RADIUS - 3.0);
      expect(r).toBeLessThan(TRAM_LOOP_RADIUS + 2.0);
      if (pt.y < minY) minY = pt.y;
    }
    expect(minY).toBeLessThan(3.5);

    for (const site of SPECIALIST_SITES) {
      const platform = new Vector3(
        Math.cos(site.angleRad) * TRAM_LOOP_RADIUS,
        site.y,
        Math.sin(site.angleRad) * TRAM_LOOP_RADIUS,
      );
      const nearestDist = Math.min(...samples.map((pt) => pt.distanceTo(platform)));
      expect(nearestDist).toBeLessThan(0.75);
    }
  });

  it("defines all 20 audit camera presets with valid framing inside the shaft", () => {
    const expectedIds: AuditCameraPresetId[] = [
      "w01", "w02", "w03", "w04", "w05", "w06", "w07", "w08", "w09", "w10",
      "overview_high", "overview_low", "tram_vista_a", "tram_vista_b",
      "catwalk_hub", "catwalk_north", "convergence_ne", "convergence_sw",
      "approval_console", "follow_deliverable",
    ];
    expect(AUDIT_CAMERA_PRESET_IDS).toEqual(expectedIds);
    expect(Object.keys(AUDIT_CAMERA_PRESETS)).toHaveLength(20);

    for (const id of expectedIds) {
      const preset = AUDIT_CAMERA_PRESETS[id];
      expect(preset).toBeDefined();
      const pos = new Vector3(...preset.position);
      const tgt = new Vector3(...preset.target);
      expect(pos.distanceTo(tgt)).toBeGreaterThan(4.0);
      expect(Math.hypot(pos.x, pos.z)).toBeLessThan(SHAFT_WALL_RADIUS);
      if (preset.fov !== undefined) {
        expect(preset.fov).toBeGreaterThanOrEqual(35);
        expect(preset.fov).toBeLessThanOrEqual(65);
      }
    }
  });
});
