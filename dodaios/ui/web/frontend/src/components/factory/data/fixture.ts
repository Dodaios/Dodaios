import type { ArtifactKind, FactoryOrder, OrderCheck, OrderRevision } from "./orders";

/**
 * A replayable set of orders, for trying the Factory without any coding
 * agent, account or cost: a normal run, a run that asks the person a
 * question, a run whose first check fails and is retried, and readings that
 * arrive late or twice.
 *
 * It produces exactly what the backend's order route returns, on a clock of
 * its own, so the same run can be watched again and tested. Nothing here
 * reaches a real thread: an answer or a new order given in this mode changes
 * only this script.
 */

interface Beat {
  /** Seconds after the order started. */
  at: number;
  apply: (order: FactoryOrder, atMs: number) => void;
}

interface Script {
  sessionId: string;
  code: string;
  title: string;
  agent: string;
  agentLabel: string;
  provider: string;
  text: string;
  /** Seconds after the fixture's start that the order is placed. */
  startsAt: number;
  beats: Beat[];
  /** The beats after this index wait for the person's answer. */
  holdAfter?: number;
}

function revision(order: FactoryOrder, atMs: number, path: string, before: string, after: string): void {
  const number = order.revisions + 1;
  const entry: OrderRevision = {
    id: `r-${order.code}${number}`, number, call_id: `call-${order.code}-${number}`, tool: "Edit",
    input: { file_path: path, old_string: before, new_string: after }, path, at_ms: atMs, by_subagent: false,
  };
  order.revisions = number;
  order.revision = entry;
  order.changed = [entry, ...order.changed.filter((known) => known.path !== path)];
  order.files = order.changed.length;
  order.lineage = [...order.lineage, { number, id: entry.id, path, at_ms: atMs }].slice(-6);
}

function check(order: FactoryOrder, atMs: number, passed: boolean, summary: string): void {
  const entry: OrderCheck = {
    id: `c-${order.code}${order.checks + 1}`, command: "python -m pytest tests/ -q", kind: "test", passed, summary, at_ms: atMs, revision: order.revisions,
  };
  order.check = entry;
  order.checks += 1;
}

function produce(order: FactoryOrder, atMs: number, kind: ArtifactKind, name: string, url: string): void {
  order.artifacts = [{ id: `${order.code}-${name}`, kind, name, path: `out/${name}`, size: url.length, modified_ms: atMs, url }];
}

/** A sample picture: a poster drawn as SVG, carried in its own address. */
function samplePicture(): string {
  const svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 800 500'><rect width='800' height='500' fill='#14212b'/>"
    + "<circle cx='590' cy='170' r='110' fill='#f2b441'/><path d='M0 380 220 220 380 330 520 250 800 400V500H0Z' fill='#27495c'/>"
    + "<path d='M0 430 260 320 470 400 640 340 800 440V500H0Z' fill='#3d7a8c'/>"
    + "<text x='48' y='104' font-family='sans-serif' font-size='64' font-weight='700' fill='#f4ead8'>Launch day</text></svg>";
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** A sample 3D model: an angle bracket with a rib, as a glTF file carried in its own address. */
export function sampleModel(): string {
  const boxes: [number, number, number, number, number, number][] = [
    [0, 0.05, 0, 1, 0.1, 0.6], [-0.45, 0.4, 0, 0.1, 0.6, 0.6], [-0.2, 0.3, 0, 0.4, 0.4, 0.08],
  ];
  const corners = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]];
  const faces: [number[], number[]][] = [
    [[0, 3, 2, 1], [0, 0, -1]], [[4, 5, 6, 7], [0, 0, 1]], [[0, 1, 5, 4], [0, -1, 0]],
    [[3, 7, 6, 2], [0, 1, 0]], [[0, 4, 7, 3], [-1, 0, 0]], [[1, 2, 6, 5], [1, 0, 0]],
  ];
  const values: number[] = [];
  for (const [cx, cy, cz, w, h, d] of boxes) {
    for (const [quad, normal] of faces) {
      for (const corner of [quad[0], quad[1], quad[2], quad[0], quad[2], quad[3]]) {
        const [x, y, z] = corners[corner];
        values.push(cx + (x * w) / 2, cy + (y * h) / 2, cz + (z * d) / 2, normal[0], normal[1], normal[2]);
      }
    }
  }
  const bytes = new Uint8Array(new Float32Array(values).buffer);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  const count = values.length / 6;
  const gltf = {
    asset: { version: "2.0" }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0, NORMAL: 1 }, material: 0 }] }],
    materials: [{ pbrMetallicRoughness: { baseColorFactor: [0.78, 0.5, 0.2, 1], metallicFactor: 0.6, roughnessFactor: 0.45 } }],
    buffers: [{ byteLength: bytes.length, uri: `data:application/octet-stream;base64,${btoa(binary)}` }],
    bufferViews: [{ buffer: 0, byteStride: 24, byteLength: bytes.length }],
    accessors: [
      { bufferView: 0, byteOffset: 0, componentType: 5126, count, type: "VEC3", min: [-0.5, 0, -0.3], max: [0.5, 0.7, 0.3] },
      { bufferView: 0, byteOffset: 12, componentType: 5126, count, type: "VEC3" },
    ],
  };
  return `data:model/gltf+json;charset=utf-8,${encodeURIComponent(JSON.stringify(gltf))}`;
}

function deliver(order: FactoryOrder, atMs: number): void {
  order.finished = { status: "done", at_ms: atMs, error: "" };
  order.state = "delivered";
  order.running = false;
}

const LIMITER_BEFORE = "def send(self, request):\n    return self.session.send(request)";
const LIMITER_AFTER = "def send(self, request):\n    self.limiter.wait()\n    response = self.session.send(request)\n    self.limiter.record(response.status_code)\n    return response";
const TEST_AFTER = "def test_send_waits_for_the_limiter(client, limiter):\n    client.send(request())\n    assert limiter.waited == 1\n\n\ndef test_send_records_the_status(client, limiter):\n    client.send(request())\n    assert limiter.recorded == [200]";
const PARSER_BEFORE = "def parse_day(text):\n    return datetime.strptime(text, \"%d.%m.%Y\")";
const PARSER_FIRST = "def parse_day(text):\n    return datetime.strptime(text.strip(), \"%d.%m.%Y\")";
const PARSER_SECOND = "def parse_day(text):\n    cleaned = text.strip().replace(\"/\", \".\")\n    return datetime.strptime(cleaned, \"%d.%m.%Y\").date()";
const BANNER_AFTER = "<svg viewBox=\"0 0 1200 300\" xmlns=\"http://www.w3.org/2000/svg\">\n  <rect width=\"1200\" height=\"300\" fill=\"#1b1410\"/>\n  <text x=\"60\" y=\"180\" font-size=\"96\" fill=\"#e7b25c\">Release 6.0</text>\n</svg>";

const SCRIPTS: Script[] = [
  {
    sessionId: "fixture-normal", code: "a1c9e2", title: "Add a rate limiter to the API client", agent: "claude", agentLabel: "Claude Code", provider: "claude-api",
    text: "Add a rate limiter to the API client so a burst of requests waits instead of failing. Cover it with tests.",
    startsAt: -400,
    beats: [
      { at: 40, apply: (order, at) => revision(order, at, "src/api/client.py", LIMITER_BEFORE, LIMITER_AFTER) },
      { at: 95, apply: (order, at) => revision(order, at, "tests/test_client.py", "", TEST_AFTER) },
      { at: 150, apply: (order, at) => check(order, at, true, "14 passed") },
      { at: 190, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-retry", code: "7f30bd", title: "Fix the flaky date parser", agent: "codex", agentLabel: "Codex", provider: "openai-codex",
    text: "The date parser fails on input with a trailing space or slashes. Fix it and make the tests pass.",
    startsAt: 4,
    beats: [
      { at: 14, apply: (order, at) => revision(order, at, "lib/dates.py", PARSER_BEFORE, PARSER_FIRST) },
      { at: 40, apply: (order, at) => check(order, at, false, "2 failed, 9 passed") },
      { at: 70, apply: (order, at) => revision(order, at, "lib/dates.py", PARSER_FIRST, PARSER_SECOND) },
      { at: 100, apply: (order, at) => check(order, at, true, "11 passed") },
      { at: 125, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-question", code: "c44a07", title: "Draw the release banner", agent: "grok-build", agentLabel: "Grok Build", provider: "grok-build",
    text: "Draw a banner for the release notes page.",
    startsAt: 8,
    holdAfter: 0,
    beats: [
      {
        at: 16,
        apply: (order, at) => {
          order.state = "question";
          order.question = {
            id: "q-banner", kind: "question", asked_ms: at, tool: "", summary: "",
            prompts: [{
              text: "Which format should the banner be in?",
              options: [{ label: "SVG", description: "Sharp at every size" }, { label: "PNG", description: "Works everywhere" }],
              multi: false, recommended: 0,
            }],
          };
        },
      },
      { at: 6, apply: (order, at) => revision(order, at, "docs/banner.svg", "", BANNER_AFTER) },
      { at: 26, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-image", code: "e58d11", title: "Paint the launch poster", agent: "opencode", agentLabel: "OpenCode", provider: "opencode",
    text: "Paint a poster for launch day: mountains, a low sun, the words Launch day.",
    startsAt: 12,
    beats: [
      { at: 22, apply: (order, at) => produce(order, at, "image", "launch-poster.svg", samplePicture()) },
      { at: 60, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-model", code: "3b7c40", title: "Model a wall bracket", agent: "cursor", agentLabel: "Cursor", provider: "cursor",
    text: "Model an angle bracket with a stiffening rib and export it as glTF.",
    startsAt: 16,
    beats: [
      { at: 30, apply: (order, at) => produce(order, at, "model", "wall-bracket.gltf", sampleModel()) },
      { at: 75, apply: deliver },
    ],
  },
];

function blank(script: Script, startedMs: number): FactoryOrder {
  return {
    session_id: script.sessionId, code: script.code, title: script.title, provider: script.provider, agent: script.agent,
    agent_label: script.agentLabel, model: "", folder: "sample-project", started_by: "", running: true, updated_ms: startedMs,
    order: { turn_id: `${script.sessionId}-turn-1`, number: 1, text: script.text, started_ms: startedMs },
    state: "working", waiting_on: [], question: null, revisions: 0, files: 0, revision: null, lineage: [], changed: [],
    check: null, checks: 0, artifacts: [], finished: null, seq: 1,
  };
}

export class FixtureOrders {
  private readonly startedMs: number;
  /** When the person answered a held script, by session. */
  private readonly answeredMs = new Map<string, number>();
  private readonly extra: Script[] = [];
  private reads = 0;
  private lastGood: FactoryOrder[] = [];

  constructor(nowMs: number) {
    this.startedMs = nowMs;
  }

  /** The orders at a moment. Every fifth reading is the one before it again: a late, repeated answer. */
  read(nowMs: number): FactoryOrder[] {
    this.reads += 1;
    if (this.reads % 5 === 0 && this.lastGood.length > 0) return this.lastGood;
    const orders = [...SCRIPTS, ...this.extra].flatMap((script) => {
      const startedMs = this.startedMs + script.startsAt * 1000;
      if (nowMs < startedMs) return [];
      const order = blank(script, startedMs);
      const answered = this.answeredMs.get(script.sessionId);
      script.beats.forEach((beat, index) => {
        const held = script.holdAfter !== undefined && index > script.holdAfter;
        if (held && answered === undefined) return;
        // An answered question is closed at once; the work that follows takes its time.
        if (held && order.question) {
          order.question = null;
          order.state = "working";
        }
        const atMs = held && answered !== undefined ? answered + beat.at * 1000 : startedMs + beat.at * 1000;
        if (nowMs < atMs) return;
        beat.apply(order, atMs);
        order.updated_ms = atMs;
        order.seq += 1;
      });
      return [order];
    });
    this.lastGood = orders;
    return orders;
  }

  /** The person answered a question: the script goes on from now. */
  answer(sessionId: string, nowMs: number): boolean {
    const script = [...SCRIPTS, ...this.extra].find((entry) => entry.sessionId === sessionId);
    if (!script || script.holdAfter === undefined || this.answeredMs.has(sessionId)) return false;
    this.answeredMs.set(sessionId, nowMs);
    return true;
  }

  /** A new order placed from the handheld: it runs the normal script from now. */
  dispatch(agent: string, agentLabel: string, provider: string, text: string, nowMs: number): string {
    const number = this.extra.length + 1;
    const sessionId = `fixture-new-${number}`;
    const template = SCRIPTS[0];
    this.extra.push({
      ...template, sessionId, code: `n${String(number).padStart(2, "0")}b3f`, title: text.slice(0, 60), agent, agentLabel, provider, text,
      startsAt: (nowMs - this.startedMs) / 1000,
      beats: template.beats.map((beat) => ({ ...beat, at: beat.at / 4 })),
    });
    return sessionId;
  }
}
