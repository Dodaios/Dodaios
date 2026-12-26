import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useSideFileStore } from "@/store/sideFile";
import { openPathBeside, resolveChatPath, resolveDroppedChatPath } from "./openPathBeside";

function answer(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const missing = () => answer({ detail: "That file is unavailable." }, 404);
/** The file search's answer: files, and folders as `path/`. */
const listing = (paths: string[]) => answer({
  trigger: "@", truncated: false,
  items: paths.map((value) => ({ value, label: value, hint: "", kind: value.endsWith("/") ? "folder" : "file", group: "" })),
});
/** The paths asked for, in order; a search in the thread's folder reads as "search <folder> <name>". */
const asked = (fetchMock: ReturnType<typeof vi.fn>) =>
  fetchMock.mock.calls.map(([url, init]) => {
    if (!String(url).includes("/typeahead?")) return JSON.parse(String((init as RequestInit).body)).path as string;
    const query = new URL(String(url), "http://x").searchParams;
    return `search ${query.get("cwd")} ${query.get("q")}`;
  });

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  useSideFileStore.setState({ file: null, nonce: 0 });
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => { vi.unstubAllGlobals(); });

describe("a path an answer names", () => {
  it("opens from the thread's folder when it is there", async () => {
    fetchMock.mockResolvedValueOnce(answer({ workspace_id: "w1", path: "src/app.py", kind: "file" }));
    const resolved = await resolveChatPath("w1", "src\\app.py", "C:\\Repo");
    expect(asked(fetchMock)).toEqual(["C:\\Repo\\src\\app.py"]);
    expect(resolved).toMatchObject({ absolute: "C:\\Repo\\src\\app.py", target: { path: "src/app.py", kind: "file" } });
  });

  it("is looked for in the home folder when the project does not have it, and shows where it was found", async () => {
    const found = "C:\\Users\\me\\Downloads\\demo\\clip.mp4";
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing(["src/app.py"]))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: found, kind: "file" }));
    const resolved = await resolveChatPath("w1", "Downloads\\demo\\clip.mp4", "C:\\Repo");
    expect(asked(fetchMock)).toEqual(["C:\\Repo\\Downloads\\demo\\clip.mp4", "search C:\\Repo clip.mp4", "~/Downloads/demo/clip.mp4"]);
    // The File tab reads and names the real file, not one under the project.
    expect(resolved.absolute).toBe(found);
  });

  it("finds the project file an answer named from inside a package", async () => {
    // The open workspace is another project's: the search reads the thread's own folder.
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing(["dodaios/core/config.py", "tests/unit/test_config.py"]))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "dodaios/core/config.py", kind: "file" }));
    const resolved = await resolveChatPath("w1", "core/config.py", "/Users/me/Dodaios");
    expect(asked(fetchMock)).toEqual(["/Users/me/Dodaios/core/config.py", "search /Users/me/Dodaios config.py", "/Users/me/Dodaios/dodaios/core/config.py"]);
    expect(resolved.absolute).toBe("/Users/me/Dodaios/dodaios/core/config.py");
  });

  it("asks the project lookup to include gitignored build outputs for bare names", async () => {
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing(["dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js"]))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js", kind: "file" }));
    const resolved = await resolveChatPath("w1", "ThreadTree-wQvvjHd6.js", "C:/Repo");
    const searchUrl = new URL(String(fetchMock.mock.calls[1][0]), "http://x");
    expect(searchUrl.searchParams.get("include_ignored")).toBe("true");
    expect(resolved.absolute).toBe("C:/Repo/dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js");
  });

  it("finds a project folder an answer named from inside a package", async () => {
    const path = "/Users/me/Dodaios/web/src/components/arcade";
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing(["web/src/components/arcade/", "web/src/components/arcade/Arcade.tsx"]))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path, kind: "directory", entries: [] }));
    const resolved = await resolveChatPath("w1", "components/arcade/", "/Users/me/Dodaios");
    expect(asked(fetchMock)).toEqual(["/Users/me/Dodaios/components/arcade/", "search /Users/me/Dodaios arcade", path]);
    expect(resolved.target).toMatchObject({ path, kind: "directory", entries: [] });
  });

  it("requests a folder in another checkout from the editor route", async () => {
    const path = "C:/demo/pt-sc";
    fetchMock.mockResolvedValueOnce(answer({ workspace_id: "w1", path, kind: "directory", entries: [] }));
    const resolved = await resolveChatPath("w1", "../pt-sc/", "C:/demo/project");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/agentic-ide/workspaces/w1/outside-files");
    expect(JSON.parse(init.body)).toEqual({ path: "C:/demo/project/../pt-sc/", browse_directory: true });
    expect(resolved.absolute).toBe(path);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not guess between two project files that both fit", async () => {
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing(["a/memory.py", "b/memory.py"]))
      .mockResolvedValueOnce(missing());
    await expect(resolveChatPath("w1", "memory.py", "/Users/me/Dodaios")).rejects.toThrow("That file is unavailable.");
    expect(asked(fetchMock)).toEqual(["/Users/me/Dodaios/memory.py", "search /Users/me/Dodaios memory.py", "~/memory.py"]);
  });

  it("does not look in the home folder for a full path", async () => {
    fetchMock.mockResolvedValueOnce(missing());
    await expect(resolveChatPath("w1", "C:\\Elsewhere\\gone.txt", "C:\\Repo")).rejects.toThrow("That file is unavailable.");
    expect(asked(fetchMock)).toEqual(["C:\\Elsewhere\\gone.txt"]);
  });

  it("opens the side tab immediately with the named line", () => {
    openPathBeside("core/config.py", "/Users/me/Dodaios", 3134);
    expect(useSideFileStore.getState().file).toMatchObject({
      path: "core/config.py", folder: "/Users/me/Dodaios", fromChat: true, line: 3134,
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("resolves a dragged bare filename from chat output including gitignored outputs", async () => {
    fetchMock.mockResolvedValueOnce(listing(["dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js"]));
    const resolved = await resolveDroppedChatPath({
      rawPath: "ThreadTree-wQvvjHd6.js",
      folder: "C:/Repo",
    });
    expect(resolved).toBe("C:/Repo/dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js");
    const searchUrl = new URL(String(fetchMock.mock.calls[0][0]), "http://x");
    expect(searchUrl.searchParams.get("include_ignored")).toBe("true");
  });

  it("returns an absolute dragged chat path without querying the project index", async () => {
    const resolved = await resolveDroppedChatPath({
      rawPath: "C:\\Users\\me\\Downloads\\clip.mp4",
      folder: "C:/Repo",
    });
    expect(resolved).toBe("C:\\Users\\me\\Downloads\\clip.mp4");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("falls back to answerFolders when a dragged bare name is not in the project index", async () => {
    fetchMock.mockResolvedValueOnce(listing([]));
    const resolved = await resolveDroppedChatPath({
      rawPath: "logo.png",
      folder: "C:/Repo",
      answerFolders: ["C:/Users/me/Downloads/logo"],
    });
    expect(resolved).toBe("C:/Users/me/Downloads/logo/logo.png");
  });

  it("resolves a bare filename from concrete thread candidates before scanning the project", async () => {
    const external = "C:/Users/me/marketing-archive/video/Dodaios-Desktop-Demo.mp4";
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: external, kind: "file" }));
    const resolved = await resolveChatPath(
      "w1",
      "Dodaios-Desktop-Demo.mp4",
      "C:/Users/me/LaunchRepo",
      [],
      [external],
      ["C:/Users/me/marketing-archive/video"],
    );
    expect(asked(fetchMock)).toEqual([
      "C:/Users/me/LaunchRepo/Dodaios-Desktop-Demo.mp4",
      external,
    ]);
    expect(resolved).toMatchObject({ absolute: external, target: { path: external, kind: "file" } });
  });

  it("resolves a repo-relative path from an observed external worktree folder", async () => {
    const worktreeFile = "C:/Users/me/wt-readme/assets/demo/readme/hero.webp";
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: worktreeFile, kind: "file" }));
    const resolved = await resolveChatPath(
      "w1",
      "assets/demo/readme/hero.webp",
      "C:/Users/me/LaunchRepo",
      [],
      [],
      ["C:/Users/me/wt-readme"],
    );
    expect(asked(fetchMock)).toEqual([
      "C:/Users/me/LaunchRepo/assets/demo/readme/hero.webp",
      "search C:/Users/me/LaunchRepo hero.webp",
      worktreeFile,
    ]);
    expect(resolved.absolute).toBe(worktreeFile);
  });

  it("deduplicates candidate and folder probes and never queries typeahead on unregistered external folders", async () => {
    const sibling = "C:/Users/me/marketing-archive/video/other.mp4";
    fetchMock
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(missing())
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(missing());
    await expect(
      resolveChatPath(
        "w1",
        "other.mp4",
        "C:/Users/me/LaunchRepo",
        [],
        [sibling],
        ["C:/Users/me/marketing-archive/video"],
      ),
    ).rejects.toThrow("That file is unavailable.");
    expect(asked(fetchMock)).toEqual([
      "C:/Users/me/LaunchRepo/other.mp4",
      sibling,
      "search C:/Users/me/LaunchRepo other.mp4",
      "~/other.mp4",
    ]);
  });
});
