import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearFilePrefetchCaches,
  invalidateFileCache,
  loadTextFileCached,
  peekCachedTextFile,
  seedCachedTextFile,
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
