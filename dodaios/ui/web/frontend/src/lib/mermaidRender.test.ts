import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { MAX_MERMAID_CHARS, renderMermaid } from "./mermaidRender";

const skin = {
  fg: "#222", muted: "#555", line: "#ccc", surface: "#eee",
  accent: "#147", ok: "#080", warn: "#aa0", bad: "#c00",
};

const examples = [
  "flowchart LR\n A --> B",
  "mindmap\n  root((Project))\n    Chat\n    Search",
  "agentflow-beta LR\n a[Plan] --> b[Build]",
  "swimlane-beta LR\n subgraph Team\n A[Plan]\n B[Build]\n end\n A --> B",
  "sequenceDiagram\n Chat->>Server: Query",
  "stateDiagram-v2\n Ready --> Active",
  "gantt\n Build :2026-01-01, 2d",
  "timeline\n Monday : Build",
  "kanban\n todo[Open]\n   a[Search]",
  "journey\n section Project\n  Search: 3: User",
  "xychart-beta\n bar [1,2,3]",
  'pie\n "Code" : 42',
  "sankey-beta\n\nTasks,Done,70",
  'treemap-beta\n"Project"\n    "Code": 24',
  "radar-beta\n axis A, B, C\n curve scores{4,5,3}",
  "quadrantChart\n Search: [0.26,0.78]",
  "venn-beta\n set Chat\n set Search\n union Chat,Search",
  "treeView-beta\n  project/\n    chat.ts",
  "gitGraph\n commit",
  "architecture-beta\n service chat(server)[Chat]",
  'C4Context\n Person(u, "User")',
  'block\n a["Chat"]',
  "classDiagram\n Chat --> Message",
  "erDiagram\n CHAT ||--o{ MESSAGE : contains",
  "requirementDiagram\n requirement Speed {\n id: 1\n text: Fast\n risk: low\n verifymethod: test\n }",
  "usecase-beta\n actor User\n User --> Search",
  "eventmodeling\n tf 01 ui Chat\n tf 02 cmd Send\n tf 03 evt Sent",
  "ishikawa-beta\n    Latency\n    Network\n        Delay",
  'cynefin-beta\n  clear\n    "Routine"',
  "wardley-beta\nanchor User [0.95, 0.4]\ncomponent Chat [0.77, 0.45]\nUser -> Chat",
  'railroad-ebnf-beta\ncommand = "chat" ( "start" | "stop" ) ;',
  'packet\n0-7: "Type"\n8-31: "Data"',
];

describe("chat diagrams", () => {
  // jsdom has no canvas. Exercise Pele's built-in text measurement fallback.
  beforeAll(() => { vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null); });
  afterAll(() => { vi.restoreAllMocks(); });

  it.each(examples)("renders %s in the sandbox palette", async code => {
    const svg = await renderMermaid(code, skin, "#fff");
    expect(svg).toContain("<svg");
    expect(svg).toContain("viewBox");
    expect(svg).toContain("--pele-accent");
    expect(svg).not.toMatch(/<(?:script|foreignObject|image|a)\b/i);
  });

  it("refuses oversized or invalid input", async () => {
    await expect(renderMermaid("x".repeat(MAX_MERMAID_CHARS + 1), skin, "#fff")).rejects.toThrow();
    await expect(renderMermaid("invalid", skin, "#fff")).rejects.toThrow();
  });
});
