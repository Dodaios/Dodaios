import { describe, expect, it } from "vitest";
import en from "@/i18n/locales/en.json";
import de from "@/i18n/locales/de.json";
import type { ToolBlock } from "./reduce";
import { callOf, summarize } from "./traceEntries";
import { isSkillFilePath, skillNameFromFrontmatter, skillNameFromPath, skillPathFromCommand } from "./skillTrace";
import { callWords } from "@/components/agentic/threads/commandPurpose";
import { callFilePath as timelineCallFilePath } from "@/components/agentic/threads/ThreadTimeline";

type Dict = Record<string, unknown>;
function translator(dict: Dict) {
  return (key: string): string => {
    let cur: unknown = dict;
    for (const part of key.split(".")) cur = cur && typeof cur === "object" ? (cur as Dict)[part] : undefined;
    return typeof cur === "string" ? cur : key;
  };
}
const tEn = translator(en as Dict);
const tDe = translator(de as Dict);

const tool = (id: string, over: Partial<ToolBlock> = {}): ToolBlock => ({
  kind: "tool",
  callId: id,
  name: "Read",
  input: {},
  output: "ok",
  isError: false,
  durationMs: 120,
  approval: null,
  startedMs: 0,
  ...over,
});

describe("skillTrace helpers", () => {
  it("recognizes SKILL.md paths across OS separators", () => {
    expect(isSkillFilePath("C:\\Users\\me\\.agents\\skills\\humanizer\\SKILL.md")).toBe(true);
    expect(isSkillFilePath("/home/me/.agents/skills/git-rescue/SKILL.md")).toBe(true);
    expect(isSkillFilePath("SKILL.md")).toBe(true);
    expect(isSkillFilePath("skills/humanizer/skill.md")).toBe(true);
    expect(isSkillFilePath("skills/humanizer/README.md")).toBe(false);
    expect(isSkillFilePath("docs/SKILL.md.bak")).toBe(false);
  });

  it("extracts skill names from paths and skips generic parent folders", () => {
    expect(skillNameFromPath("C:\\Users\\me\\.agents\\skills\\humanizer\\SKILL.md")).toBe("humanizer");
    expect(skillNameFromPath(".agents/skills/drive-dodaios-cli/SKILL.md")).toBe("drive-dodaios-cli");
    expect(skillNameFromPath("skills/SKILL.md")).toBe("");
    expect(skillNameFromPath(".agents/SKILL.md")).toBe("");
    expect(skillNameFromPath("SKILL.md")).toBe("");
  });

  it("extracts skill name from YAML frontmatter, including line-numbered readers", () => {
    expect(skillNameFromFrontmatter("---\nname: excalidraw-diagram\ndescription: Draw\n---\n# Hi")).toBe("excalidraw-diagram");
    expect(skillNameFromFrontmatter('1: ---\n2: name: "humanizer"\n3: ---')).toBe("humanizer");
    expect(skillNameFromFrontmatter("# Plain markdown")).toBe("");
  });

  it("extracts SKILL.md paths from read-only shell commands and rejects mutating or search commands", () => {
    expect(skillPathFromCommand("cat ~/.agents/skills/humanizer/SKILL.md")).toBe("~/.agents/skills/humanizer/SKILL.md");
    expect(skillPathFromCommand('Get-Content -Raw "C:\\Users\\me\\.agents\\skills\\git-rescue\\SKILL.md"')).toBe(
      "C:\\Users\\me\\.agents\\skills\\git-rescue\\SKILL.md",
    );
    expect(skillPathFromCommand('powershell -Command "Get-Content C:\\skills\\design\\SKILL.md | Select-Object -First 80"')).toBe(
      "C:\\skills\\design\\SKILL.md",
    );
    expect(skillPathFromCommand("cd /repo && sed -n '1,120p' .agents/skills/review/SKILL.md")).toBe(
      ".agents/skills/review/SKILL.md",
    );
    expect(skillPathFromCommand("head -n 60 /home/me/.agents/skills/brand/SKILL.md")).toBe(
      "/home/me/.agents/skills/brand/SKILL.md",
    );
    // Non-read commands must never be mistaken for skill loads.
    expect(skillPathFromCommand("git diff .agents/skills/humanizer/SKILL.md")).toBe("");
    expect(skillPathFromCommand("rg foo .agents/skills/humanizer/SKILL.md")).toBe("");
    expect(skillPathFromCommand("sed -i 's/a/b/' .agents/skills/humanizer/SKILL.md")).toBe("");
    expect(skillPathFromCommand("cat draft.md > .agents/skills/humanizer/SKILL.md")).toBe("");
  });
});

describe("skill loads in traceEntries", () => {
  it("recognizes dedicated Skill tools across runners", () => {
    const dedicated = callOf(tool("s1", { name: "Skill", input: { skill: "humanizer" } }), "done", tEn, "en");
    expect(dedicated).toMatchObject({ kind: "skill", text: "Loaded skill humanizer", target: "humanizer", bucket: "skill" });
    expect(dedicated.filePath).toBeUndefined();

    const mcpSkill = callOf(
      tool("s2", { name: "mcp__dodaios__society_run_skill", input: { name: "/daily-brief" } }),
      "done",
      tEn,
      "en",
    );
    expect(mcpSkill).toMatchObject({ kind: "skill", text: "Loaded skill daily-brief", target: "daily-brief", bucket: "skill" });
  });

  it("recognizes direct SKILL.md reads and preserves filePath for opening beside", () => {
    const path = "C:\\Users\\me\\.agents\\skills\\humanizer\\SKILL.md";
    const call = callOf(tool("r1", { name: "read_file", input: { Path: path } }), "done", tEn, "en");
    expect(call).toMatchObject({
      kind: "skill",
      text: "Loaded skill humanizer",
      target: "humanizer",
      filePath: path,
      bucket: "skill",
    });
    expect(timelineCallFilePath(call)).toBe(path);
  });

  it("recognizes read-only shell commands viewing SKILL.md and preserves callWords over generic descriptions", () => {
    const path = "C:\\Users\\me\\.agents\\skills\\git-rescue\\SKILL.md";
    const call = callOf(
      tool("c1", {
        name: "run_command",
        input: { CommandLine: `Get-Content "${path}"`, description: "Read file contents" },
      }),
      "done",
      tEn,
      "en",
    );
    expect(call).toMatchObject({ kind: "skill", text: "Loaded skill git-rescue", target: "git-rescue", filePath: path });
    expect(callWords(call, tEn)).toBe("Loaded skill git-rescue");
    expect(timelineCallFilePath(call)).toBe(path);
  });

  it("keeps edits and writes to SKILL.md as ordinary file edits/creates", () => {
    const edited = callOf(
      tool("e1", { name: "Edit", input: { file_path: ".agents/skills/humanizer/SKILL.md", old_string: "a", new_string: "b" } }),
      "done",
      tEn,
      "en",
    );
    expect(edited.kind).toBe("edit");

    const written = callOf(
      tool("w1", { name: "Write", input: { file_path: ".agents/skills/new-skill/SKILL.md", content: "---\nname: new-skill\n---" } }),
      "done",
      tEn,
      "en",
    );
    expect(written.kind).toBe("write");
  });

  it("names a single loaded skill in stretch summaries and counts multiple distinct skills", () => {
    const skill1 = callOf(tool("s1", { name: "Read", input: { file_path: "skills/humanizer/SKILL.md" } }), "done", tEn, "en");
    const skill1Again = callOf(tool("s1b", { name: "Read", input: { file_path: "skills/humanizer/SKILL.md", StartLine: 200 } }), "done", tEn, "en");
    const skill2 = callOf(tool("s2", { name: "Skill", input: { skill: "git-rescue" } }), "done", tEn, "en");
    const fileRead = callOf(tool("r1", { name: "Read", input: { file_path: "src/app.ts" } }), "done", tEn, "en");

    expect(summarize([skill1, fileRead], tEn, "en", true)).toBe("Loaded skill humanizer, read a file");
    expect(summarize([skill1, skill1Again, fileRead], tEn, "en", true)).toBe("Loaded skill humanizer, read a file");
    expect(summarize([skill1, skill2, fileRead], tEn, "en", true)).toBe("Loaded 2 skills, read a file");

    const skill1De = callOf(tool("s1", { name: "Read", input: { file_path: "skills/humanizer/SKILL.md" } }), "done", tDe, "de");
    const skill2De = callOf(tool("s2", { name: "Skill", input: { skill: "git-rescue" } }), "done", tDe, "de");
    const fileReadDe = callOf(tool("r1", { name: "Read", input: { file_path: "src/app.ts" } }), "done", tDe, "de");
    expect(summarize([skill1De, fileReadDe], tDe, "de", true)).toBe("Skill humanizer geladen, eine Datei gelesen"); // i18n-allow
    expect(summarize([skill1De, skill2De], tDe, "de", true)).toBe("2 Skills geladen"); // i18n-allow
  });
});
