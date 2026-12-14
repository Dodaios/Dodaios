import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearFilePrefetchCaches,
  invalidateFileCache,
  loadTextFileCached,
  peekCachedTextFile,
  seedCachedTextFile,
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
