import { describe, expect, it } from "vitest";

import type { TimelineItem, ToolBlock, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { resolveThreadPathContext } from "./threadFilePaths";

const tool = (id: string, name: string, input: unknown, output: string | null = "ok", subagentBlocks?: TurnBlock[]): ToolBlock => ({
  kind: "tool",
  callId: id,
  name,
  input,
  output,
  isError: false,
  startedMs: 1_700_000_000_000,
  durationMs: 50,
  approval: null,
  ...(subagentBlocks
    ? {
        subagent: {
          description: "Subagent",
          agentType: "research",
          model: "",
          prompt: "check docs",
          background: false,
          threadId: `sub-${id}`,
          status: "done" as const,
          summary: "",
          activity: "",
          lastTool: "",
          tokens: null,
          toolUses: null,
          durationMs: 50,
          startedMs: 1_700_000_000_000,
          finishedMs: 1_700_000_000_050,
          blocks: subagentBlocks,
        },
      }
    : {}),
});

const turn = (id: string, blocks: TurnBlock[]): TurnItem => ({
  type: "turn",
  id,
  provider: "antigravity",
  model: "",
  effort: "",
  runner: "",
  status: "done",
  blocks,
  startedMs: 1_700_000_000_000,
  durationMs: 500,
  usage: null,
  liveUsage: null,
  costUsd: null,
  error: null,
});

describe("threadFilePaths", () => {
  it("resolves a bare media filename clicked in a later turn from an earlier turn's read_file path", () => {
    const t1 = turn("t1", [
      tool("r1", "read_file", {
        Path: "C:\\Users\\me\\marketing-archive\\video\\Dodaios-Desktop-Demo.mp4",
      }),
      { kind: "text", id: "m1", text: "Inspected the demo archive." },
    ]);
    const t2 = turn("t2", [
      { kind: "text", id: "m2", text: "Using `Dodaios-Desktop-Demo.mp4` for the hero section." },
    ]);

    const ctx = resolveThreadPathContext(
      "Dodaios-Desktop-Demo.mp4",
      "C:\\Users\\me\\LaunchRepo",
      [],
      t2,
      [t1, t2],
    );

    expect(ctx.candidates).toEqual([
      "C:/Users/me/marketing-archive/video/Dodaios-Desktop-Demo.mp4",
    ]);
    expect(ctx.extraFolders).toContain("C:/Users/me/marketing-archive/video");
  });

  it("resolves worktree scripts and sibling repo-relative files from tool calls and shell commands", () => {
    const t2 = turn("t2", [
      tool("c1", "run_command", {
        CommandLine: 'git -C "C:\\Users\\me\\wt-readme" diff --stat origin/main...HEAD',
      }),
      tool("r1", "read_file", {
        Path: "C:\\Users\\me\\wt-readme\\scripts\\ci\\check_readme_absolute_urls.py",
      }),
      tool("r2", "read_file", {
        TargetFile: "C:\\Users\\me\\wt-readme\\tests\\unit\\test_bare_dodaios_starts_desktop.py",
      }),
    ]);

    const scriptCtx = resolveThreadPathContext(
      "check_readme_absolute_urls.py",
      "C:\\Users\\me\\LaunchRepo",
      [],
      t2,
      [t2],
    );
    expect(scriptCtx.candidates).toEqual([
      "C:/Users/me/wt-readme/scripts/ci/check_readme_absolute_urls.py",
    ]);

    // A relative file not read yet can still be found via the observed worktree folder.
    const heroCtx = resolveThreadPathContext(
      "assets/demo/readme/hero.webp",
      "C:\\Users\\me\\LaunchRepo",
      [],
      t2,
      [t2],
    );
    expect(heroCtx.candidates).toEqual([]);
    expect(heroCtx.extraFolders).toContain("C:/Users/me/wt-readme");
  });

  it("extracts paths with spaces from PowerShell table outputs, file URIs, reasoning blocks, and subagents", () => {
    const t1 = turn("t1", [
      tool(
        "c1",
        "run_command",
        { command: "Get-ChildItem" },
        "FullName   Length\nC:\\Users\\me\\My Videos\\Demo Clip.mp4    6786941  23.12.2026\n",
      ),
      tool("s1", "Agent", { prompt: "check docs" }, "done", [
        tool("sr1", "Read", { file_path: "/Users/me/other-repo/docs/guide.pdf" }),
      ]),
      {
        kind: "reasoning",
        id: "re1",
        text: "Comparing [brief](file:///C:/Users/me/notes/brief.docx) against the repo.",
        live: false,
        startedMs: 1_700_000_000_000,
        durationMs: 100,
      },
    ]);
    const items: TimelineItem[] = [t1];

    expect(resolveThreadPathContext("Demo Clip.mp4", "C:/Repo", [], t1, items).candidates).toEqual([
      "C:/Users/me/My Videos/Demo Clip.mp4",
    ]);
    expect(resolveThreadPathContext("guide.pdf", "/Users/me/repo", [], t1, items).candidates).toEqual([
      "/Users/me/other-repo/docs/guide.pdf",
    ]);
    expect(resolveThreadPathContext("brief.docx", "C:/Repo", [], t1, items).candidates).toEqual([
      "C:/Users/me/notes/brief.docx",
    ]);
  });

  it("prefers the current turn over older turns and skips .git internals and shallow roots", () => {
    const older = turn("t1", [
      tool("r1", "read_file", { Path: "C:\\Users\\me\\old-wt\\README.md" }),
      tool("g1", "read_file", { Path: "C:\\Users\\me\\old-wt\\.git\\config" }),
    ]);
    const newer = turn("t2", [
      tool("r2", "read_file", { Path: "C:\\Users\\me\\new-wt\\README.md" }),
      tool("c2", "run_command", { CommandLine: 'dir "C:\\Users" "C:\\"' }),
    ]);

    const ctx = resolveThreadPathContext("README.md", "C:\\Repo", [], newer, [older, newer]);
    expect(ctx.candidates).toEqual([
      "C:/Users/me/new-wt/README.md",
      "C:/Users/me/old-wt/README.md",
    ]);
    expect(resolveThreadPathContext("config", "C:\\Repo", [], newer, [older, newer]).candidates).toEqual([]);
    expect(ctx.extraFolders).not.toContain("C:/Users");
    expect(ctx.extraFolders).not.toContain("C:");
  });

  it("returns empty context immediately when the clicked path is already absolute", () => {
    const t1 = turn("t1", [
      tool("r1", "read_file", { Path: "C:\\Users\\me\\archive\\demo.mp4" }),
    ]);
    expect(
      resolveThreadPathContext("C:\\Users\\me\\archive\\demo.mp4", "C:\\Repo", [], t1, [t1]),
    ).toEqual({ candidates: [], extraFolders: [] });
  });
});
