import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearFilePrefetchCaches,
  invalidateFileCache,
  loadGitDiffCached,
  peekCachedDiff,
  fetchHeadTextCached,
  startEditorReads,
  loadTextFileCached,
  openingText,
  peekCachedTextFile,
  seedCachedTextFile,
  tryFilePrefetch,
  scheduleExplorerWarmup,
  scheduleIdeEditorWarmup,
  workspaceRelativePath,
} from "./filePrefetch";

const sampleText = (text: string, version = "v1") => ({
  workspace_id: "w1",
  path: "src/app.ts",
  text,
  version,
  size: text.length,
  encoding: "utf-8",
  eol: "\n" as const,
  binary: false,
  too_large: false,
});

describe("filePrefetch", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    clearFilePrefetchCaches();
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("previews only a pending or fresh read for the same workspace, without starting a read", async () => {
    expect(openingText("w", "a.c")).toBeUndefined();
    fetchMock.mockResolvedValueOnce(Response.json(sampleText("hello")));
    const pending = loadTextFileCached("w", "a.c");
    expect(openingText("w", "a.c")).toBe(pending);
    expect(openingText("other", "a.c")).toBeUndefined();
    await pending;
    expect((await openingText("w", "a.c"))?.text).toBe("hello");
    peekCachedTextFile("w", "a.c")!.fetchedAt = 0;
    expect(openingText("w", "a.c")).toBeUndefined();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("keeps a slow hover response from replacing a newer disk read", async () => {
    let finish!: (value: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValueOnce(Response.json(sampleText("current", "v2")));
    const old = loadTextFileCached("w1", "src/app.ts");
    await loadTextFileCached("w1", "src/app.ts", { force: true });
    finish(Response.json(sampleText("old")));
    await old;
    expect(peekCachedTextFile("w1", "src/app.ts")?.value.text).toBe("current");
  });

  it("bounds speculative work while a clicked file still opens immediately", async () => {
    let release!: () => void;
    const parked = new Promise<void>((resolve) => { release = resolve; });
    const hover = vi.fn(() => parked);
    for (let i = 0; i < 20; ++i) tryFilePrefetch(hover);
    expect(hover).toHaveBeenCalledTimes(2);
    fetchMock.mockResolvedValueOnce(Response.json(sampleText("selected")));
    expect((await loadTextFileCached("w1", "selected.ts")).text).toBe("selected");
    release();
    await parked;
    await Promise.resolve();
    expect(hover).toHaveBeenCalledTimes(2);
    tryFilePrefetch(hover);
    expect(hover).toHaveBeenCalledTimes(3);
  });

  it("starts the chosen comparison with the file and shares both reads with the editor", async () => {
    fetchMock.mockResolvedValueOnce(Response.json(sampleText("edited")))
      .mockResolvedValueOnce(Response.json({ text: "earlier" }));
    startEditorReads("w1", "src/app.ts", { ref: "abcd123" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toContain("ref=abcd123");
    expect((await loadTextFileCached("w1", "src/app.ts")).text).toBe("edited");
    expect(await fetchHeadTextCached("w1", "src/app.ts", "abcd123")).toBe("earlier");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("forgets an invalidated response without evicting other workspaces or similarly named files", async () => {
    const file = { folder: "/project" };
    const read = (ws: string, path: string) => loadGitDiffCached(ws, path, "/project/" + path, file);
    let release!: (response: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise((resolve) => { release = resolve; }))
      .mockResolvedValueOnce(Response.json({ hunks: [] }))
      .mockResolvedValueOnce(Response.json({ hunks: [] }));
    const late = read("w1", "src/app.ts");
    await read("w2", "src/app.ts");
    await read("w1", "src/app.tsx");
    invalidateFileCache("w1", "src/app.ts");
    release(Response.json({ hunks: [{ lines: [] }] }));
    await late;
    expect(peekCachedDiff("w1", "src/app.ts", {})).toBeNull();
    expect(peekCachedDiff("w1", "src/app.tsx", {})?.value).toBeNull();
    expect(peekCachedDiff("w2", "src/app.ts", {})?.value).toBeNull();
  });

  it("computes workspace-relative POSIX paths across Windows and POSIX roots", () => {
    expect(workspaceRelativePath("C:\\Repo\\src\\App.tsx", "c:/repo")).toBe("src/App.tsx");
    expect(workspaceRelativePath("/home/me/proj/a/b.py", "/home/me/proj/")).toBe("a/b.py");
    expect(workspaceRelativePath("C:\\Other\\a.py", "C:\\Repo")).toBeNull();
    expect(workspaceRelativePath("C:\\Repo\\..\\secret.txt", "C:\\Repo")).toBeNull();
  });

  it("deduplicates concurrent text reads, serves fresh cache hits, and updates on save/invalidation", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify(sampleText("const a = 1;\n")), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const [first, second] = await Promise.all([
      loadTextFileCached("w1", "src/app.ts"),
      loadTextFileCached("w1", "src/app.ts"),
    ]);
    expect(first.text).toBe("const a = 1;\n");
    expect(second.text).toBe("const a = 1;\n");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Fresh repeat hit stays in RAM with zero extra fetches.
    const third = await loadTextFileCached("w1", "src/app.ts");
    expect(third.text).toBe("const a = 1;\n");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(peekCachedTextFile("w1", "src/app.ts")?.value.version).toBe("v1");

    // Seeding after save updates the cache synchronously.
    seedCachedTextFile("w1", "src/app.ts", sampleText("const a = 2;\n", "v2"));
    expect(peekCachedTextFile("w1", "src/app.ts")?.value.text).toBe("const a = 2;\n");

    // Invalidation forces a fresh read.
    invalidateFileCache("w1", "src/app.ts");
    expect(peekCachedTextFile("w1", "src/app.ts")).toBeNull();
  });
});

describe("background editor preparation", () => {
  const hint = document.createElement("meta");
  hint.name = "ide-editor-modules";
  hint.content = "/assets/monacoRuntime-test.js /assets/FileEditor-test.js";
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("requestIdleCallback", undefined);
    delete hint.dataset.prepared;
    document.head.appendChild(hint);
  });

  afterEach(() => {
    hint.remove();
    document.querySelectorAll('link[href$="-test.js"]').forEach((link) => link.remove());
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("only hints local modules after first paint and shares them across IDE hosts", () => {
    scheduleIdeEditorWarmup();
    scheduleIdeEditorWarmup();
    expect(document.querySelectorAll('[href$="-test.js"]')).toHaveLength(0);
    vi.advanceTimersByTime(1200);
    const links = [...document.querySelectorAll('link[href$="-test.js"]')];
    expect(links.map((link) => link.getAttribute("href"))).toEqual(hint.content.split(" "));
    for (const link of links) {
      expect(link.getAttribute("rel")).toBe("modulepreload");
      expect(link.getAttribute("fetchpriority")).toBe("low");
    }
    expect(document.querySelectorAll('script[src$="-test.js"]')).toHaveLength(0);
  });

  it("does not execute editor setup during typing, scrolling or repeated switches", () => {
    const prepare = vi.fn();
    const dispose = scheduleExplorerWarmup(prepare);
    for (const signal of ["keydown", "click", "wheel", "pointerdown", "input"]) {
      vi.advanceTimersByTime(450);
      window.dispatchEvent(new Event(signal));
      expect(prepare).not.toHaveBeenCalled();
    }
    vi.advanceTimersByTime(501);
    expect(prepare).toHaveBeenCalledOnce();
    window.dispatchEvent(new Event("click"));
    vi.advanceTimersByTime(501);
    expect(prepare).toHaveBeenCalledOnce();
    dispose();
  });

  it("drops pending editor setup when the file tree disappears", () => {
    const prepare = vi.fn();
    const dispose = scheduleExplorerWarmup(prepare);
    dispose();
    window.dispatchEvent(new Event("click"));
    vi.advanceTimersByTime(1000);
    expect(prepare).not.toHaveBeenCalled();
  });

  it("supports cancelling before idle and preparing the next workspace later", () => {
    const cancel = vi.fn();
    vi.stubGlobal("requestIdleCallback", () => 6);
    vi.stubGlobal("cancelIdleCallback", cancel);
    const dispose = scheduleIdeEditorWarmup();
    vi.advanceTimersByTime(1200);
    dispose();
    expect(cancel).toHaveBeenCalledWith(6);
    expect(hint.dataset.prepared).toBeUndefined();
    vi.stubGlobal("requestIdleCallback", undefined);
    scheduleIdeEditorWarmup();
    vi.advanceTimersByTime(1200);
    expect(document.querySelectorAll('link[href$="-test.js"]')).toHaveLength(2);
  });
});
