import { describe, expect, it, vi } from "vitest";

import type { TimelineItem, ToolBlock, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { collectThreadChanges, collectTurnChanges, matchEditedFile, matchesTouchedPath, matchFileStat } from "./chatFileDiff";

const toolBlock = (id: string, name: string, input: unknown, over: Partial<ToolBlock> = {}): ToolBlock => ({
  kind: "tool",
  callId: id,
  name,
  input,
  output: "ok",
  isError: false,
  startedMs: 1_700_000_000_000,
  durationMs: 100,
  approval: null,
  ...over,
});

const turnItem = (id: string, blocks: TurnBlock[], startedMs = 1_700_000_000_000): TurnItem => ({
  type: "turn",
  id,
  provider: "claude-api",
  model: "",
  effort: "",
  runner: "",
  status: "done",
  blocks,
  startedMs,
  durationMs: 500,
  usage: null,
  liveUsage: null,
  costUsd: null,
  error: null,
});

describe("chatFileDiff", () => {
  it("matches bare names, partial paths, and worktree edits back to the edited file", () => {
    const blocks: TurnBlock[] = [
      toolBlock("e1", "Edit", {
        file_path: "C:/wt/read-aloud/dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx",
        old_string: "const old = 1;",
        new_string: "const fresh = 2;",
      }),
      toolBlock("e2", "Edit", {
        file_path: "dodaios/agent_chat/runner_cli/kimi.py",
        old_string: "return raw",
        new_string: "return clean",
      }),
    ];
    const changes = collectTurnChanges(blocks);

    // Bare file name in the answer matches a worktree edit uniquely.
    const timeline = matchEditedFile("ThreadTimeline.tsx", "C:/Repo", [], changes.edits);
    expect(timeline?.[0]).toMatchObject({ added: 1, removed: 1 });

    // Absolute main-checkout path also matches a worktree edit by repo-relative suffix.
    const fromAbs = matchEditedFile(
      "C:/Repo/dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx",
      "C:/Repo",
      [],
      changes.edits,
    );
    expect(fromAbs?.[0]).toMatchObject({ added: 1, removed: 1 });

    // Partial path and bare filename match relative repo edits.
    expect(matchEditedFile("runner_cli/kimi.py", "C:/Repo", [], changes.edits)?.[0].added).toBe(1);
    expect(matchEditedFile("kimi.py", "C:/Repo", [], changes.edits)?.[0].added).toBe(1);

    // Folders and unrelated files never match.
    expect(matchEditedFile("threads/", "C:/Repo", [], changes.edits)).toBeNull();
    expect(matchEditedFile("README.md", "C:/Repo", [], changes.edits)).toBeNull();
  });

  it("refuses to guess when two distinct edited files share a bare name", () => {
    const blocks: TurnBlock[] = [
      toolBlock("e1", "Edit", { file_path: "src/a/index.ts", old_string: "1", new_string: "2" }),
      toolBlock("e2", "Edit", { file_path: "src/b/index.ts", old_string: "3", new_string: "4" }),
    ];
    const { edits } = collectTurnChanges(blocks);
    expect(matchEditedFile("index.ts", "C:/Repo", [], edits)).toBeNull();
    expect(matchEditedFile("a/index.ts", "C:/Repo", [], edits)?.[0].path).toBe("src/a/index.ts");
    expect(matchEditedFile("index.ts", "C:/Repo", ["C:/Repo/src/b"], edits)?.[0].path).toBe("src/b/index.ts");
  });

  it("collects edits from sub-agents and earlier turns in the thread", () => {
    const items: TimelineItem[] = [
      turnItem("t1", [
        toolBlock("spawn", "Agent", {}, {
          subagent: {
            agentType: "worker",
            description: "fix",
            model: "",
            prompt: "",
            background: false,
            threadId: "",
            status: "done",
            summary: "",
            activity: "",
            lastTool: "",
            tokens: null,
            toolUses: null,
            durationMs: 100,
            startedMs: 1_700_000_000_000,
            finishedMs: 1_700_000_000_100,
            blocks: [
              toolBlock("sub-e1", "Edit", { file_path: "src/readAloud.ts", old_string: "old", new_string: "new" }),
            ],
          },
        }),
      ]),
      turnItem("t2", [{ kind: "text", id: "txt", text: "See `readAloud.ts`." }], 1_700_000_010_000),
    ];
    const thread = collectThreadChanges(items);
    expect(matchEditedFile("readAloud.ts", "C:/Repo", [], thread.edits)?.[0]).toMatchObject({ added: 1, removed: 1 });
  });

  it("tracks touched paths from path-only Antigravity and Codex edits and extracts landed commit SHAs", () => {
    const blocks: TurnBlock[] = [
      toolBlock("agy-1", "edit_file", { TargetFile: "C:/wt/x/dodaios/agent_runtimes/acp.py" }, { startedMs: 1_700_000_100_000 }),
      toolBlock("codex-1", "Edit", { changes: [{ path: "dodaios/ui/web/frontend/src/lib/readAloud.ts", kind: "update" }] }, { startedMs: 1_700_000_110_000 }),
      toolBlock("sh-1", "run_command", { CommandLine: "python scripts/agent_land.py" }, {
        output: "[agy/fix abc1234567] fix\nLanded agy/fix locally onto main (1517ad4449).",
      }),
      {
        kind: "text",
        id: "ans",
        text: "Fixed and landed on `main` (Commit `1517ad4449`). See `acp.py` and `readAloud.ts`.",
      },
    ];
    const changes = collectTurnChanges(blocks, 1_700_000_090_000);
    expect(changes.edits).toHaveLength(0);
    expect(matchesTouchedPath("acp.py", "C:/Repo", [], changes.touched)).toBe(true);
    expect(matchesTouchedPath("readAloud.ts", "C:/Repo", [], changes.touched)).toBe(true);
    expect(matchesTouchedPath("unrelated.py", "C:/Repo", [], changes.touched)).toBe(false);
    expect(changes.commits).toEqual(["1517ad4449", "abc1234567"]);
    expect(changes.sinceMs).toBe(1_700_000_090_000);
  });

  it("matches +added/-removed stats across bare names, worktree edits, and git entries", () => {
    const stats = [
      { path: "C:/wt/feat/dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx", added: 12, removed: 4 },
      { path: "src/a/index.ts", added: 3, removed: 1 },
      { path: "src/b/index.ts", added: 5, removed: 0 },
      { path: "src/empty.ts", added: 0, removed: 0 },
    ];

    expect(matchFileStat("ThreadTimeline.tsx", "C:/Repo", [], stats)).toEqual({ added: 12, removed: 4 });
    expect(matchFileStat("threads/ThreadTimeline.tsx", "C:/Repo", [], stats)).toEqual({ added: 12, removed: 4 });
    // Ambiguous bare names never guess, while a folder suffix or answer folder resolves them.
    expect(matchFileStat("index.ts", "C:/Repo", [], stats)).toBeNull();
    expect(matchFileStat("a/index.ts", "C:/Repo", [], stats)).toEqual({ added: 3, removed: 1 });
    expect(matchFileStat("index.ts", "C:/Repo", ["C:/Repo/src/b"], stats)).toEqual({ added: 5, removed: 0 });
    // Folders, zero-diff files, and unrelated files yield null.
    expect(matchFileStat("src/", "C:/Repo", [], stats)).toBeNull();
    expect(matchFileStat("empty.ts", "C:/Repo", [], stats)).toBeNull();
    expect(matchFileStat("README.md", "C:/Repo", [], stats)).toBeNull();
  });

  describe("one scan per state of a thread", () => {
    const editTurn = (id: string, file: string, startedMs: number): TurnItem =>
      turnItem(id, [
        toolBlock(`${id}-edit`, "Edit", { file_path: file, old_string: "a", new_string: "b" }, { startedMs }),
        { kind: "text", id: `${id}-text`, text: `Changed \`${file}\` in commit \`abc1234567\`.` },
      ], startedMs);

    /** How many regex passes over text a call makes: the scan's unit of work. */
    const passes = (run: () => void): number => {
      const spy = vi.spyOn(String.prototype, "matchAll");
      try {
        run();
        return spy.mock.calls.length;
      } finally {
        spy.mockRestore();
      }
    };

    it("answers every file reference of a rendered thread from the same scan", () => {
      const items: TimelineItem[] = Array.from({ length: 40 }, (_, index) =>
        editTurn(`t${index}`, `src/file${index}.ts`, 1_700_000_000_000 + index * 1000));

      let first!: ReturnType<typeof collectThreadChanges>;
      const scanning = passes(() => { first = collectThreadChanges(items); });
      // What a render does: one lookup per reference drawn, here 200 of them.
      let same = true;
      const reading = passes(() => {
        for (let reference = 0; reference < 200; reference += 1) {
          same = same && collectThreadChanges(items) === first;
        }
      });

      expect(scanning).toBeGreaterThan(0);
      expect(reading).toBe(0);
      expect(same).toBe(true);
      expect(first.edits).toHaveLength(40);
    });

    it("scans again when the thread has changed, and only then", () => {
      const items: TimelineItem[] = [editTurn("t1", "src/one.ts", 1_700_000_000_000)];
      const before = collectThreadChanges(items);
      // The reducer answers an event with a new list; the old one is never changed in place.
      const grown: TimelineItem[] = [...items, editTurn("t2", "src/two.ts", 1_700_000_005_000)];

      const after = collectThreadChanges(grown);

      expect(after).not.toBe(before);
      expect(before.edits.map((file) => file.path)).toEqual(["src/one.ts"]);
      expect(after.edits.map((file) => file.path)).toEqual(["src/two.ts", "src/one.ts"]);
      expect(collectThreadChanges(items)).toBe(before);
    });

    it("keeps one answer per turn and start time", () => {
      const blocks = editTurn("t1", "src/one.ts", 1_700_000_000_000).blocks;

      const plain = collectTurnChanges(blocks);
      const started = collectTurnChanges(blocks, 1_699_999_990_000);

      expect(collectTurnChanges(blocks)).toBe(plain);
      expect(collectTurnChanges(blocks, 1_699_999_990_000)).toBe(started);
      expect(started).not.toBe(plain);
      expect(plain.sinceMs).toBe(1_700_000_000_000);
      expect(started.sinceMs).toBe(1_699_999_990_000);
      expect(passes(() => { collectTurnChanges(blocks); })).toBe(0);
    });

    it("hands out an answer that no caller can change for the others", () => {
      const changes = collectThreadChanges([editTurn("t1", "src/one.ts", 1_700_000_000_000)]);

      expect(() => { changes.edits.push(changes.edits[0]); }).toThrow(TypeError);
      expect(() => { changes.commits.push("deadbeef00"); }).toThrow(TypeError);
      expect(() => { changes.touched.push("src/other.ts"); }).toThrow(TypeError);
      expect(() => { changes.sinceMs = 0; }).toThrow(TypeError);
    });
  });
});
