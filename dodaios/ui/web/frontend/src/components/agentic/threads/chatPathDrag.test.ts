import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ToolBlock, TurnBlock, TurnItem } from "@/components/agentchat/reduce";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useSideFileStore } from "@/store/sideFile";

const prefetchSideFile = vi.hoisted(() => vi.fn());
vi.mock("@/components/agentic/editor/filePrefetch", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/agentic/editor/filePrefetch")>()),
  prefetchSideFile,
}));

import { openThreadChatPath, prefetchThreadChatPath } from "./chatPathDrag";

const edit = (id: string, path: string, startedMs: number): ToolBlock => ({
  kind: "tool",
  callId: id,
  name: "Edit",
  input: { file_path: path, old_string: "a = 1\n", new_string: "a = 2\n" },
  output: "ok",
  isError: false,
  startedMs,
  durationMs: 100,
  approval: null,
});

const turn = (blocks: TurnBlock[]): TurnItem => ({
  type: "turn",
  id: "t1",
  provider: "claude-api",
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

const thread = { id: "ws-thread", path: "C:/wt/topic" };
const grid = { id: "ws-grid", path: "C:/Repo" };

describe("thread chat paths", () => {
  beforeEach(() => {
    prefetchSideFile.mockClear();
    useIdeThreadsStore.setState({ layout: "threads" });
    useIdeChatStore.setState({ threadWorkspace: thread, workspace: grid } as never);
  });
  afterEach(() => {
    useSideFileStore.setState({ file: null, nonce: 0 });
  });

  it("prefetches exactly the file and change the click opens, through the thread's workspace", () => {
    const current = turn([edit("e1", "C:/wt/topic/dodaios/core/config.py", 1_700_000_000_100)]);

    prefetchThreadChatPath("dodaios/core/config.py", "C:/wt/topic", undefined, current, [current], false);
    openThreadChatPath("dodaios/core/config.py", "C:/wt/topic", undefined, undefined, current, [current]);

    expect(prefetchSideFile).toHaveBeenCalledTimes(1);
    const [workspaceId, workspacePath, prefetched, options] = prefetchSideFile.mock.calls[0];
    // The File tab reads through the thread's workspace, not the grid's, so the cache keys meet.
    expect(workspaceId).toBe("ws-thread");
    expect(workspacePath).toBe("C:/wt/topic");
    expect(options).toEqual({ opening: false });
    const opened = useSideFileStore.getState().file;
    expect(opened?.diff?.length).toBeGreaterThan(0);
    expect(prefetched).toEqual({ ...opened, line: undefined });
  });

  it("opens synchronously, so the File tab can show a warm file on the same frame", () => {
    openThreadChatPath("README.md", "C:/wt/topic", 3, undefined, null, []);
    expect(useSideFileStore.getState().file).toMatchObject({ path: "README.md", folder: "C:/wt/topic", line: 3, fromChat: true });
  });

  it("starts the reads on a press and skips folders", () => {
    prefetchThreadChatPath("src/app.ts", "C:/wt/topic", undefined, null, [], true);
    prefetchThreadChatPath("src/", "C:/wt/topic", undefined, null, [], true);
    expect(prefetchSideFile).toHaveBeenCalledTimes(1);
    expect(prefetchSideFile.mock.calls[0][3]).toEqual({ opening: true });
  });

  it("attaches concrete thread candidates when opening a bare video name referenced in an earlier turn", () => {
    const readBlock: ToolBlock = {
      kind: "tool",
      callId: "r1",
      name: "read_file",
      input: { Path: "C:\\Users\\me\\archive\\video\\Dodaios-Desktop-Demo.mp4" },
      output: "ok",
      isError: false,
      startedMs: 1_700_000_000_100,
      durationMs: 100,
      approval: null,
    };
    const earlier = turn([readBlock]);
    const current: TurnItem = { ...turn([{ kind: "text", id: "t2m1", text: "Using `Dodaios-Desktop-Demo.mp4`." }]), id: "t2" };

    openThreadChatPath("Dodaios-Desktop-Demo.mp4", "C:/Users/me/LaunchRepo", undefined, undefined, current, [earlier, current]);
    const opened = useSideFileStore.getState().file;
    expect(opened).toMatchObject({
      path: "Dodaios-Desktop-Demo.mp4",
      folder: "C:/Users/me/LaunchRepo",
      fromChat: true,
      candidates: ["C:/Users/me/archive/video/Dodaios-Desktop-Demo.mp4"],
    });
  });
});
