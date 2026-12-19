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

/**
 * A sample picture: a vibrant mountain-sunrise-over-lake mosaic drawn as SVG,
 * matching the warm amber sky, cobalt alpine peaks, emerald foothills, spruce
 * shoreline, and glowing lake reflections of the Picture Press plate.
 */
function samplePicture(): string {
  const svg = [
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 800 500'>",
    "<defs>",
    "<linearGradient id='sky' x1='0' y1='0' x2='0' y2='1'>",
    "<stop offset='0%' stop-color='#7d240f'/><stop offset='42%' stop-color='#d85914'/>",
    "<stop offset='78%' stop-color='#f59f24'/><stop offset='100%' stop-color='#ffd763'/>",
    "</linearGradient>",
    "<radialGradient id='sun' cx='50%' cy='50%' r='50%'>",
    "<stop offset='0%' stop-color='#fff2a8'/><stop offset='52%' stop-color='#ffc136'/>",
    "<stop offset='88%' stop-color='#f27d16'/><stop offset='100%' stop-color='#f27d16' stop-opacity='0'/>",
    "</radialGradient>",
    "<linearGradient id='lake' x1='0' y1='0' x2='0' y2='1'>",
    "<stop offset='0%' stop-color='#19428c'/><stop offset='55%' stop-color='#153270'/><stop offset='100%' stop-color='#0f224d'/>",
    "</linearGradient>",
    "<pattern id='tiles' width='16' height='16' patternUnits='userSpaceOnUse'>",
    "<path d='M16 0H0V16' fill='none' stroke='#160d08' stroke-opacity='0.22' stroke-width='1.1'/>",
    "</pattern>",
    "</defs>",
    "<rect width='800' height='310' fill='url(#sky)'/>",
    "<circle cx='420' cy='168' r='142' fill='url(#sun)'/>",
    "<circle cx='420' cy='168' r='92' fill='#ffbe30'/>",
    "<circle cx='420' cy='168' r='64' fill='#ffe375'/>",
    "<path d='M0 290 120 162 215 212 310 144 415 225 530 132 638 196 725 148 800 220V315H0Z' fill='#1a3d8f'/>",
    "<path d='M120 162 172 195 148 214 196 240 215 212 168 186Z' fill='#ffd88c'/>",
    "<path d='M310 144 358 184 334 198 378 228 415 225 362 176Z' fill='#ffe6a3'/>",
    "<path d='M530 132 486 178 514 192 478 216 530 176 565 196 548 164Z' fill='#ffdf94'/>",
    "<path d='M725 148 688 186 716 196 725 174 756 198Z' fill='#ffd47a'/>",
    "<path d='M0 302 155 218 292 268 438 224 585 268 710 216 800 258V326H0Z' fill='#2655b5'/>",
    "<path d='M0 326 165 268 335 304 510 258 680 288 800 262V354H0Z' fill='#1b7f7e'/>",
    "<path d='M0 348 210 296 390 324 590 290 800 328V364H0Z' fill='#2ca89b'/>",
    "<rect y='342' width='800' height='158' fill='url(#lake)'/>",
    "<g fill='#ffd04d' opacity='0.88'>",
    "<rect x='340' y='346' width='160' height='7' rx='2'/><rect x='358' y='358' width='124' height='8' rx='2'/>",
    "<rect x='346' y='372' width='148' height='8' rx='2'/><rect x='368' y='386' width='104' height='7' rx='2'/>",
    "<rect x='352' y='399' width='136' height='9' rx='2'/><rect x='374' y='414' width='92' height='7' rx='2'/>",
    "<rect x='360' y='427' width='118' height='8' rx='2'/><rect x='382' y='442' width='76' height='7' rx='2'/>",
    "</g>",
    "<g fill='#f27c18' opacity='0.78'>",
    "<rect x='316' y='354' width='52' height='5'/><rect x='474' y='354' width='48' height='5'/>",
    "<rect x='324' y='378' width='44' height='6'/><rect x='478' y='382' width='42' height='6'/>",
    "<rect x='336' y='406' width='38' height='6'/><rect x='468' y='412' width='46' height='6'/>",
    "</g>",
    "<path d='M0 358 34 316 58 358 84 304 112 358 140 318 164 358 188 326 212 358 242 332 264 358V366H0Z' fill='#0d2e28'/>",
    "<path d='M554 358 580 326 604 358 632 316 660 358 690 308 720 358 750 318 778 358 800 328V366H554Z' fill='#0d2e28'/>",
    "<path d='M0 440 130 416 250 448 330 482 480 488 625 452 740 426 800 444V500H0Z' fill='#1f4a45'/>",
    "<path d='M0 462 110 446 210 476 280 500H0Z' fill='#387d6c'/>",
    "<path d='M560 500 660 462 760 450 800 466V500Z' fill='#c97a2b'/>",
    "<rect width='800' height='500' fill='url(#tiles)'/>",
    "</svg>",
  ].join("");
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** A self-contained glowing teal industrial control-surface page for App Surface Works (W03). */
function samplePage(): string {
  const html = [
    "<!doctype html><html lang='en'><head><meta charset='utf-8'/>",
    "<title>Factory Telemetry Surface</title>",
    "<style>",
    "body{margin:0;padding:24px;font-family:system-ui,sans-serif;background:#09171d;color:#d6f5f2}",
    ".grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;max-width:720px;margin:0 auto}",
    ".card{background:#0f2831;border:1px solid #28b8b0;border-radius:10px;padding:16px;box-shadow:0 0 20px rgba(40,184,176,.18)}",
    ".k{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#6cd9d2}",
    ".v{font-size:28px;font-weight:700;margin-top:6px;color:#e9fffd}",
    ".bar{height:8px;border-radius:99px;background:#163c47;margin-top:12px;overflow:hidden}",
    ".bar>i{display:block;height:100%;background:linear-gradient(90deg,#1ec9b8,#6ef7e8)}",
    "</style></head><body>",
    "<h1 style='max-width:720px;margin:0 auto 16px;font-size:18px;letter-spacing:.08em;color:#7ff2e8'>SURFACE WORKS // LIVE PANEL</h1>",
    "<div class='grid'>",
    "<div class='card'><div class='k'>Throughput</div><div class='v'>98.4%</div><div class='bar'><i style='width:98%'></i></div></div>",
    "<div class='card'><div class='k'>Active Bays</div><div class='v'>10 / 10</div><div class='bar'><i style='width:100%'></i></div></div>",
    "<div class='card'><div class='k'>Thermal Load</div><div class='v'>612 K</div><div class='bar'><i style='width:68%'></i></div></div>",
    "</div></body></html>",
  ].join("");
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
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

const RUST_PARSER_BEFORE = "pub fn parse_block(tokens: &[Token]) -> AstNode {\n    AstNode::Empty\n}";
const RUST_PARSER_AFTER = "pub fn parse_block(tokens: &[Token]) -> AstNode {\n    let span = collect_brace_span(tokens);\n    AstNode::Block { span, statements: parse_statements(tokens) }\n}";
const LEXER_BEFORE = "export function nextToken(source: string, offset: number): Token {\n  return { kind: \"eof\", start: offset, end: offset };\n}";
const LEXER_AFTER = "export function nextToken(source: string, offset: number): Token {\n  const ch = source[offset];\n  if (ch === \"{\" || ch === \"}\") return { kind: \"brace\", start: offset, end: offset + 1 };\n  return scanIdentifier(source, offset);\n}";
const DASHBOARD_BEFORE = "export function Dashboard() {\n  return <section className=\"panel\">Loading</section>;\n}";
const DASHBOARD_AFTER = "export function Dashboard({ metrics }: DashboardProps) {\n  return (\n    <section className=\"panel is-teal\">\n      <Gauge label=\"Throughput\" value={metrics.throughput} />\n      <Gauge label=\"Active Bays\" value={metrics.activeBays} />\n    </section>\n  );\n}";
const STYLES_BEFORE = ".panel { background: #102026; }";
const STYLES_AFTER = ".panel.is-teal {\n  background: #0d2630;\n  border: 1px solid #2cc7be;\n  box-shadow: 0 0 24px rgba(44, 199, 190, 0.25);\n}";
const METRICS_BEFORE = "{\n  \"window\": \"1h\",\n  \"series\": []\n}";
const METRICS_AFTER = "{\n  \"window\": \"1h\",\n  \"series\": [0.64, 0.72, 0.81, 0.93, 0.97]\n}";
const COVERAGE_BEFORE = "{\n  \"suites\": 4,\n  \"bars\": [70, 75, 80]\n}";
const COVERAGE_AFTER = "{\n  \"suites\": 10,\n  \"bars\": [88, 92, 95, 97, 99]\n}";
const AUDIO_SYNTH_BEFORE = "def render_chime(rate: int = 48000):\n    return [0.0] * rate";
const AUDIO_SYNTH_AFTER = "def render_chime(rate: int = 48000):\n    return [harmonic_envelope(i / rate, 392.0) for i in range(rate)]";
const CHIME_WAVE_AFTER = "RIFF-PCM-16BIT-48KHZ // harmonics=[392Hz, 784Hz, 1176Hz] decay=1.2s";
const FILM_SHADER_BEFORE = "vec3 gradeFrame(vec3 rgb) {\n  return rgb;\n}";
const FILM_SHADER_AFTER = "vec3 gradeFrame(vec3 rgb) {\n  vec3 warm = mix(rgb, rgb * vec3(1.12, 0.98, 0.84), 0.45);\n  return pow(max(warm, 0.0), vec3(0.95));\n}";
const LAUNCH_VIDEO_AFTER = "MP4-H264-24FPS // reel=launch_reel frames=360 color=warm-amber";
const OBSERVATORY_BEFORE = "export function buildObservatory() {\n  return { domes: 1, pines: 0 };\n}";
const OBSERVATORY_AFTER = "export function buildObservatory() {\n  return { domes: 2, pines: 48, lanternPath: true, elevationMeters: 18 };\n}";
const DIORAMA_BEFORE = "export const terrainTiles = [\"meadow\"];";
const DIORAMA_AFTER = "export const terrainTiles = [\"meadow\", \"pine-ridge\", \"observatory-peak\", \"brook-bridge\"];";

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
    text: "Paint a poster for launch day: mountains, a low sun, and alpine lake reflections.",
    startsAt: -26,
    beats: [
      { at: 22, apply: (order, at) => produce(order, at, "image", "launch-poster.svg", samplePicture()) },
      { at: 60, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-model", code: "3b7c40", title: "Model a wall bracket", agent: "cursor", agentLabel: "Cursor", provider: "cursor",
    text: "Model an angle bracket with a stiffening rib and export it as glTF.",
    startsAt: -34,
    beats: [
      { at: 30, apply: (order, at) => produce(order, at, "model", "wall-bracket.gltf", sampleModel()) },
      { at: 75, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-syntax", code: "2d9f18", title: "Cast incremental brace parser", agent: "builder-a", agentLabel: "Builder A", provider: "dodaios-local",
    text: "Implement brace-span tracking in the Rust parser and TypeScript lexer slugs.",
    startsAt: -55,
    beats: [
      { at: 12, apply: (order, at) => revision(order, at, "src/core/parser.rs", RUST_PARSER_BEFORE, RUST_PARSER_AFTER) },
      { at: 35, apply: (order, at) => revision(order, at, "src/core/lexer.ts", LEXER_BEFORE, LEXER_AFTER) },
      { at: 90, apply: (order, at) => check(order, at, true, "24 passed") },
      { at: 130, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-app-ui", code: "4c8e21", title: "Assemble live telemetry surface", agent: "ui-builder", agentLabel: "Surface Builder", provider: "dodaios-local",
    text: "Build the glowing teal dashboard panel and emit a runnable preview page.",
    startsAt: -62,
    beats: [
      { at: 15, apply: (order, at) => revision(order, at, "src/ui/Dashboard.tsx", DASHBOARD_BEFORE, DASHBOARD_AFTER) },
      { at: 32, apply: (order, at) => revision(order, at, "src/ui/styles.css", STYLES_BEFORE, STYLES_AFTER) },
      { at: 48, apply: (order, at) => produce(order, at, "page", "telemetry-dashboard.html", samplePage()) },
      { at: 110, apply: (order, at) => check(order, at, true, "8 passed") },
      { at: 150, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-metrics", code: "6a1b54", title: "Cast emerald coverage bar chart", agent: "analyst", agentLabel: "Metrics Agent", provider: "dodaios-local",
    text: "Aggregate hourly telemetry metrics and test coverage bars for the glass diagram wall.",
    startsAt: -48,
    beats: [
      { at: 14, apply: (order, at) => revision(order, at, "analytics/telemetry_metrics.json", METRICS_BEFORE, METRICS_AFTER) },
      { at: 34, apply: (order, at) => revision(order, at, "reports/coverage_chart.json", COVERAGE_BEFORE, COVERAGE_AFTER) },
      { at: 85, apply: (order, at) => check(order, at, true, "12 passed") },
      { at: 125, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-audio", code: "8e4c73", title: "Roll harmonic brass alert chime", agent: "audio-agent", agentLabel: "Audio Agent", provider: "dodaios-local",
    text: "Synthesize the copper waveform envelope and export the alert chime wave.",
    startsAt: -44,
    beats: [
      { at: 12, apply: (order, at) => revision(order, at, "src/voice/audio_synth.py", AUDIO_SYNTH_BEFORE, AUDIO_SYNTH_AFTER) },
      { at: 30, apply: (order, at) => revision(order, at, "assets/sound/chime.wav", "", CHIME_WAVE_AFTER) },
      { at: 92, apply: (order, at) => check(order, at, true, "9 passed") },
      { at: 135, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-film", code: "9f2d65", title: "Grade launch reel filmstrip", agent: "renderer", agentLabel: "Renderer", provider: "dodaios-local",
    text: "Tune the warm amber film shader and render the launch animation reel.",
    startsAt: -52,
    beats: [
      { at: 16, apply: (order, at) => revision(order, at, "src/shaders/film_animation.glsl", FILM_SHADER_BEFORE, FILM_SHADER_AFTER) },
      { at: 36, apply: (order, at) => revision(order, at, "demos/launch_video.mp4", "", LAUNCH_VIDEO_AFTER) },
      { at: 98, apply: (order, at) => check(order, at, true, "6 passed") },
      { at: 140, apply: deliver },
    ],
  },
  {
    sessionId: "fixture-world", code: "5b7e89", title: "Compose forest observatory diorama", agent: "world-builder", agentLabel: "World Builder", provider: "dodaios-local",
    text: "Assemble the modular pine-ridge terrain and hilltop observatory diorama.",
    startsAt: -58,
    beats: [
      { at: 18, apply: (order, at) => revision(order, at, "src/game/world/observatory_scene.ts", OBSERVATORY_BEFORE, OBSERVATORY_AFTER) },
      { at: 38, apply: (order, at) => revision(order, at, "src/game/terrain/diorama.ts", DIORAMA_BEFORE, DIORAMA_AFTER) },
      { at: 105, apply: (order, at) => check(order, at, true, "16 passed") },
      { at: 148, apply: deliver },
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
