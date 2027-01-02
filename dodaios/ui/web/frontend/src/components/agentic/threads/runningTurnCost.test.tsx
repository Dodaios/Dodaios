/**
 * An event of a running turn costs what it changes, not what the turn holds.
 *
 * Every event once parsed each answer of the turn again and scanned the whole
 * thread per file reference; a turn of 1,000 events kept the desktop window
 * busy until its watchdog ended the page (2026-12-28).
 */
import { cleanup, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const parses = vi.hoisted(() => ({ count: 0 }));
vi.mock("react-markdown", async (importOriginal) => {
  const original = await importOriginal<typeof import("react-markdown")>();
  return { ...original, default: (props: Parameters<typeof original.default>[0]) => { parses.count += 1; return original.default(props); } };
});

import { ChatMarkdown } from "@/components/agentchat/ChatMarkdown";
import { ChatFileStat, ChatPathOpener, type FileChangeStat } from "@/components/agentchat/chatPaths";
import type { TextBlock, ToolBlock, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { collectThreadChanges, collectTurnChanges } from "./chatFileDiff";
import { useTurnFileStat } from "./useChatFileStats";

const edit = (id: string, path: string): ToolBlock => ({
  kind: "tool", callId: id, name: "Edit", input: { file_path: path, old_string: "a\n", new_string: "b\n" },
  output: "ok", isError: false, startedMs: 5, durationMs: 1, approval: null,
});
const running = (blocks: TurnBlock[]): TurnItem => ({
  type: "turn", id: "t1", provider: "claude-api", model: "", effort: "", runner: "", status: "running", blocks,
  startedMs: 1, durationMs: null, usage: null, liveUsage: null, costUsd: null, error: null,
});

afterEach(cleanup);

describe("an event of a running turn", () => {
  it("scans only the block it is about", () => {
    let reads = 0;
    const said = { kind: "text", id: "a", get text() { reads += 1; return "Landed in commit `1a2b3c4d`."; } } as TextBlock;
    expect(collectTurnChanges([said], 1).commits).toEqual(["1a2b3c4d"]);
    const first = reads;
    const later = [said, edit("e1", "C:/repo/src/app.ts")];
    expect(collectTurnChanges(later, 1).commits).toEqual(["1a2b3c4d"]);
    expect(collectThreadChanges([running(later)]).touched).toEqual(["C:/repo/src/app.ts"]);
    expect(reads).toBe(first);
  });

  it("keeps one file lookup until the turn changes a file", () => {
    const base: TurnBlock[] = [edit("e1", "C:/repo/src/app.ts")];
    const { result, rerender } = renderHook(({ turn }) => useTurnFileStat(turn, "C:/repo", null, true), { initialProps: { turn: running(base) } });
    const before = result.current;
    expect(before!("app.ts")).toEqual({ added: 1, removed: 1 });
    const said: TurnBlock[] = [...base, { kind: "text", id: "a", text: "Reading on." }];
    rerender({ turn: running(said) });
    expect(result.current).toBe(before);
    rerender({ turn: running([...said, edit("e2", "C:/repo/src/app.ts")]) });
    expect(result.current).not.toBe(before);
    expect(result.current!("app.ts")).toEqual({ added: 2, removed: 2 });
  });

  it("redraws a file reference without parsing its answer again", () => {
    const answer = (stat: FileChangeStat) => <ChatPathOpener.Provider value={open}><ChatFileStat.Provider value={() => stat}>
      <ChatMarkdown text="Changed `src/app.ts`." />
    </ChatFileStat.Provider></ChatPathOpener.Provider>;
    const open = () => undefined;
    const { rerender } = render(answer({ added: 1, removed: 0 }));
    const parsed = parses.count;
    expect(screen.getByText("+1")).toBeTruthy();
    rerender(answer({ added: 7, removed: 0 }));
    expect(screen.getByText("+7")).toBeTruthy();
    expect(parses.count).toBe(parsed);
  });
});
