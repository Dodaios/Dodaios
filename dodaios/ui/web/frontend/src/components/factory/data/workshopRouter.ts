import { revisionDiff, type FactoryOrder, type OrderCheck } from "./orders";

/**
 * Deterministic 10-Workshop Order Classifier & Multi-Workshop Routing Engine.
 *
 * Inspects only real `FactoryOrder` telemetry (changed files, revisions,
 * artifacts, checks, state, title, and turn prompt) and maps each order to the
 * subterranean mega-factory workshops it activates. Zero randomness: identical
 * inputs always yield bit-for-bit identical routing outputs.
 */

export type WorkshopId =
  | "w01"
  | "w02"
  | "w03"
  | "w04"
  | "w05"
  | "w06"
  | "w07"
  | "w08"
  | "w09"
  | "w10";

export type SpecialistWorkshopId = Exclude<WorkshopId, "w10">;

export const WORKSHOP_IDS: readonly WorkshopId[] = [
  "w01",
  "w02",
  "w03",
  "w04",
  "w05",
  "w06",
  "w07",
  "w08",
  "w09",
  "w10",
] as const;

export const SPECIALIST_WORKSHOP_IDS: readonly SpecialistWorkshopId[] = [
  "w01",
  "w02",
  "w03",
  "w04",
  "w05",
  "w06",
  "w07",
  "w08",
  "w09",
] as const;

export type DeliverableKind =
  | "syntax"
  | "code_slug"
  | "ui_panel"
  | "glass_chart"
  | "waveform"
  | "mosaic"
  | "filmstrip"
  | "model_stag"
  | "diorama";

export type CheckKind = OrderCheck["kind"];
export type CheckGateState = "none" | "pass" | "fail" | "stale";

export interface OrderWorkshopRouting {
  orderId: string;
  sessionId: string;
  primaryWorkshop: SpecialistWorkshopId;
  activeWorkshops: WorkshopId[];
  deliverableKind: DeliverableKind;
  diffSnippets: string[];
  metricBars: number[];
  waveformBars: number[];
  imageArtifactUrl: string | null;
  modelArtifactUrl: string | null;
  pageArtifactUrl: string | null;
  checkStates: Record<CheckKind, CheckGateState>;
  needsApproval: boolean;
  delivered: boolean;
}

export interface WorkshopActivity {
  workshopId: WorkshopId;
  orders: FactoryOrder[];
  routings: OrderWorkshopRouting[];
  activeCount: number;
  workingCount: number;
  needsApprovalCount: number;
  deliveredCount: number;
  intensity: number;
}

const DELIVERABLE_BY_WORKSHOP: Record<SpecialistWorkshopId, DeliverableKind> = {
  w01: "syntax",
  w02: "code_slug",
  w03: "ui_panel",
  w04: "glass_chart",
  w05: "waveform",
  w06: "mosaic",
  w07: "filmstrip",
  w08: "model_stag",
  w09: "diorama",
};

const DEFAULT_DIFF_SNIPPETS: readonly [string, string, string] = [
  "if (ok) {",
  "run();",
  "}",
];

const CODE_EXT_RE = /\.(ts|js|py|rs|go|java|c|cpp|h)$/i;
const UI_EXT_RE = /\.(tsx|jsx|css|scss|html)$/i;
const DATA_EXT_RE = /\.(json|csv|sql)$/i;
const AUDIO_EXT_RE = /\.(wav|mp3|ogg|flac)$/i;
const IMAGE_EXT_RE = /\.(png|jpg|jpeg|svg|webp)$/i;
const VIDEO_EXT_RE = /\.(mp4|webm|mov)$/i;
const MODEL_EXT_RE = /\.(glb|gltf|obj|stl|ply)$/i;

const DATA_KEYWORD_RE = /\b(metrics?|charts?|analytics?|coverage|bench(?:mark)?s?|reports?)\b/i;
const AUDIO_KEYWORD_RE = /\b(audio|sound|voice|speech|tts|stt)\b/i;
const VIDEO_KEYWORD_RE = /\b(film|video|anim(?:ation|ated)?|shaders?|replays?|demos?)\b/i;
const WORLD_PATH_RE = /(?:^|\/)world\//i;
const WORLD_KEYWORD_RE = /\b(game|scene|diorama|terrain|level|factory)\b/i;

/** Priority order from most specialized deliverable down to foundational syntax. */
const PRIMARY_PRIORITY: readonly SpecialistWorkshopId[] = [
  "w08",
  "w09",
  "w07",
  "w06",
  "w05",
  "w04",
  "w03",
  "w02",
  "w01",
];

function hashSeed(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function normalizePath(path: string): string {
  return path.replace(/\\/g, "/").trim().toLowerCase();
}

function collectOrderPaths(order: FactoryOrder): string[] {
  const seen = new Set<string>();
  const add = (raw: string | undefined): void => {
    if (!raw) return;
    const normalized = normalizePath(raw);
    if (normalized) seen.add(normalized);
  };
  for (const rev of order.changed) add(rev.path);
  add(order.revision?.path);
  for (const item of order.lineage) add(item.path);
  for (const artifact of order.artifacts) {
    add(artifact.path);
    add(artifact.name);
  }
  return Array.from(seen);
}

function collectDiffStats(order: FactoryOrder): { totalDiffLines: number; snippets: string[] } {
  const revisions = order.revision
    ? [order.revision, ...order.changed.filter((entry) => entry.id !== order.revision?.id)]
    : [...order.changed];

  let totalDiffLines = 0;
  const addedSnippets: string[] = [];
  const otherSnippets: string[] = [];

  for (const rev of revisions) {
    const diff = revisionDiff(rev);
    const counted = diff.lines.filter((line) => line.kind === "add" || line.kind === "del").length;
    totalDiffLines += Math.max(counted, diff.added + diff.removed);

    for (const line of diff.lines) {
      if (line.kind === "gap") continue;
      const trimmed = line.text.trim();
      if (!trimmed) continue;
      const compact = trimmed.length > 28 ? `${trimmed.slice(0, 27)}…` : trimmed;
      if (line.kind === "add") {
        if (addedSnippets.length < 6) addedSnippets.push(compact);
      } else if (otherSnippets.length < 6) {
        otherSnippets.push(compact);
      }
    }
  }

  const chosen = [...addedSnippets, ...otherSnippets].slice(0, 3);
  while (chosen.length < 3) {
    chosen.push(DEFAULT_DIFF_SNIPPETS[chosen.length]);
  }
  return { totalDiffLines, snippets: chosen };
}

function buildMetricBars(order: FactoryOrder, totalDiffLines: number, seed: number): number[] {
  const revFactor = Math.min(1, order.revisions / 6);
  const fileFactor = Math.min(1, Math.max(order.files, order.changed.length) / 5);
  const diffFactor = Math.min(1, totalDiffLines / 24);
  const checkFactor = order.check ? (order.check.passed === true ? 0.92 : 0.48) : 0.32;
  const artifactFactor = Math.min(1, order.artifacts.length * 0.45);
  const baseEnergy = 0.24 + 0.24 * revFactor + 0.16 * fileFactor + 0.16 * diffFactor + 0.12 * checkFactor + 0.08 * artifactFactor;

  const bars: number[] = [];
  for (let i = 0; i < 14; i += 1) {
    const phase = ((seed >>> (i % 16)) & 0xff) / 255;
    const wave = 0.5 + 0.5 * Math.sin(i * 0.62 + phase * Math.PI * 2);
    const arch = 0.72 + 0.28 * Math.sin(((i + 0.5) / 14) * Math.PI);
    const raw = baseEnergy * (0.62 + 0.56 * wave) * arch;
    const clamped = Math.max(0.18, Math.min(1.0, raw));
    bars.push(Math.round(clamped * 1000) / 1000);
  }
  return bars;
}

function buildWaveformBars(seed: number): number[] {
  const f1 = 1.4 + ((seed & 0x1f) / 31) * 1.4;
  const f2 = 3.1 + (((seed >>> 5) & 0x1f) / 31) * 2.2;
  const f3 = 5.5 + (((seed >>> 10) & 0x1f) / 31) * 2.5;
  const p1 = (((seed >>> 15) & 0xff) / 255) * Math.PI * 2;
  const p2 = (((seed >>> 23) & 0xff) / 255) * Math.PI * 2;

  const bars: number[] = [];
  const count = 28;
  for (let i = 0; i < count; i += 1) {
    const u = (i + 0.5) / count;
    const envelope = Math.pow(Math.sin(u * Math.PI), 0.75);
    const harmonic =
      0.52 * Math.abs(Math.sin(u * Math.PI * f1 + p1)) +
      0.32 * Math.abs(Math.cos(u * Math.PI * f2 + p2)) +
      0.16 * Math.abs(Math.sin(u * Math.PI * f3 - p1));
    const value = Math.max(0.12, Math.min(1.0, 0.14 + 0.86 * envelope * harmonic));
    bars.push(Math.round(value * 1000) / 1000);
  }
  return bars;
}

function buildCheckStates(order: FactoryOrder): Record<CheckKind, CheckGateState> {
  const states: Record<CheckKind, CheckGateState> = {
    test: "none",
    types: "none",
    lint: "none",
    build: "none",
    gate: "none",
  };
  const check = order.check;
  if (!check) return states;

  const current = check.current ?? check.revision >= order.revisions;
  if (!current) {
    states[check.kind] = "stale";
  } else if (check.passed === true) {
    states[check.kind] = "pass";
  } else if (check.passed === false) {
    states[check.kind] = "fail";
  } else {
    states[check.kind] = "stale";
  }
  return states;
}

/**
 * Classifies a single `FactoryOrder` into its primary workshop, active
 * workshops, deliverable type, diff chase snippets, metrics/waveform telemetry,
 * artifact URLs, and QA gate states.
 */
export function routeOrderToWorkshops(order: FactoryOrder): OrderWorkshopRouting {
  const orderId = order.order ? `${order.session_id}:${order.order.turn_id}` : order.session_id;
  const paths = collectOrderPaths(order);
  const textBlob = `${order.title}\n${order.order?.text ?? ""}`;
  const combinedPathAndText = `${paths.join("\n")}\n${textBlob}`;
  const { totalDiffLines, snippets } = collectDiffStats(order);

  const imageArtifact = order.artifacts.find((artifact) => artifact.kind === "image") ?? null;
  const modelArtifact = order.artifacts.find((artifact) => artifact.kind === "model") ?? null;
  const pageArtifact = order.artifacts.find((artifact) => artifact.kind === "page") ?? null;

  const artifactHits = new Set<SpecialistWorkshopId>();
  const fileHits = new Set<SpecialistWorkshopId>();
  const keywordHits = new Set<SpecialistWorkshopId>();

  if (modelArtifact) artifactHits.add("w08");
  if (imageArtifact) artifactHits.add("w06");
  if (pageArtifact) artifactHits.add("w03");

  for (const path of paths) {
    if (CODE_EXT_RE.test(path)) fileHits.add("w01");
    if (UI_EXT_RE.test(path)) fileHits.add("w03");
    if (DATA_EXT_RE.test(path)) fileHits.add("w04");
    if (AUDIO_EXT_RE.test(path)) fileHits.add("w05");
    if (IMAGE_EXT_RE.test(path)) fileHits.add("w06");
    if (VIDEO_EXT_RE.test(path)) fileHits.add("w07");
    if (MODEL_EXT_RE.test(path)) fileHits.add("w08");
    if (WORLD_PATH_RE.test(path)) fileHits.add("w09");
  }

  if (DATA_KEYWORD_RE.test(combinedPathAndText)) keywordHits.add("w04");
  if (AUDIO_KEYWORD_RE.test(combinedPathAndText)) keywordHits.add("w05");
  if (VIDEO_KEYWORD_RE.test(combinedPathAndText)) keywordHits.add("w07");
  if (WORLD_KEYWORD_RE.test(combinedPathAndText)) keywordHits.add("w09");

  const activeSet = new Set<WorkshopId>([...artifactHits, ...fileHits, ...keywordHits]);

  const hasMultiLineAssembly = order.revisions >= 2 || totalDiffLines >= 3;
  if (fileHits.has("w01") && hasMultiLineAssembly) {
    fileHits.add("w02");
    activeSet.add("w02");
  }

  // Fallback for active turns that have not touched specialized files or keywords yet.
  if (activeSet.size === 0 && order.order !== null) {
    activeSet.add("w01");
    if (hasMultiLineAssembly) activeSet.add("w02");
  }

  if (order.order !== null) {
    activeSet.add("w10");
  }

  // Choose primary specialist workshop: artifact proof > file path proof > keyword proof > fallback.
  let primaryWorkshop: SpecialistWorkshopId = "w01";
  const pickFrom = (pool: ReadonlySet<SpecialistWorkshopId>): SpecialistWorkshopId | null => {
    for (const candidate of PRIMARY_PRIORITY) {
      if (pool.has(candidate)) return candidate;
    }
    return null;
  };

  primaryWorkshop =
    pickFrom(artifactHits) ??
    pickFrom(fileHits) ??
    pickFrom(keywordHits) ??
    (activeSet.has("w02") ? "w02" : "w01");

  const activeWorkshops = WORKSHOP_IDS.filter((id) => activeSet.has(id));
  const seed = hashSeed(`${order.code}|${orderId}`);

  return {
    orderId,
    sessionId: order.session_id,
    primaryWorkshop,
    activeWorkshops,
    deliverableKind: DELIVERABLE_BY_WORKSHOP[primaryWorkshop],
    diffSnippets: snippets,
    metricBars: buildMetricBars(order, totalDiffLines, seed),
    waveformBars: buildWaveformBars(seed),
    imageArtifactUrl: imageArtifact?.url ?? null,
    modelArtifactUrl: modelArtifact?.url ?? null,
    pageArtifactUrl: pageArtifact?.url ?? null,
    checkStates: buildCheckStates(order),
    needsApproval: order.state === "question" || order.question !== null,
    delivered: order.state === "delivered",
  };
}

function orderWeight(order: FactoryOrder, isPrimary: boolean): number {
  switch (order.state) {
    case "working":
      return isPrimary ? 0.6 : 0.35;
    case "question":
      return isPrimary ? 0.5 : 0.3;
    case "delivered":
      return isPrimary ? 0.25 : 0.15;
    case "failed":
    case "stopped":
      return 0.2;
    case "idle":
      return 0.05;
  }
}

/**
 * Aggregates live order load across all 10 workshops, returning per-workshop
 * active order lists and normalized activity intensity in `[0, 1]`.
 */
export function aggregateWorkshopActivity(
  orders: readonly FactoryOrder[],
): Record<WorkshopId, WorkshopActivity> {
  const rawLoad: Record<WorkshopId, number> = {
    w01: 0,
    w02: 0,
    w03: 0,
    w04: 0,
    w05: 0,
    w06: 0,
    w07: 0,
    w08: 0,
    w09: 0,
    w10: 0,
  };

  const buckets = {} as Record<WorkshopId, WorkshopActivity>;
  for (const id of WORKSHOP_IDS) {
    buckets[id] = {
      workshopId: id,
      orders: [],
      routings: [],
      activeCount: 0,
      workingCount: 0,
      needsApprovalCount: 0,
      deliveredCount: 0,
      intensity: 0,
    };
  }

  for (const order of orders) {
    const routing = routeOrderToWorkshops(order);
    for (const workshopId of routing.activeWorkshops) {
      const bucket = buckets[workshopId];
      bucket.orders.push(order);
      bucket.routings.push(routing);
      bucket.activeCount += 1;
      if (order.state === "working") bucket.workingCount += 1;
      if (routing.needsApproval) bucket.needsApprovalCount += 1;
      if (routing.delivered) bucket.deliveredCount += 1;
      const isPrimary = workshopId === routing.primaryWorkshop || workshopId === "w10";
      rawLoad[workshopId] += orderWeight(order, isPrimary);
    }
  }

  for (const id of WORKSHOP_IDS) {
    const clamped = Math.max(0, Math.min(1, rawLoad[id]));
    buckets[id].intensity = Math.round(clamped * 1000) / 1000;
  }

  return buckets;
}
