import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DiffFile } from "@/components/agentchat/toolDiff";
import { ChatMarkdown } from "@/components/agentchat/ChatMarkdown";
import { ChatPathOpener } from "@/components/agentchat/chatPaths";
import { openPathBeside } from "@/components/agentic/threads/openPathBeside";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { absoluteFilePath, useSideFileStore } from "@/store/sideFile";
import { useFileCommentsStore } from "./fileComments";
import { clearFilePrefetchCaches } from "@/components/agentic/editor/filePrefetch";
import { getDraft, setDraft } from "./fileDrafts";
import { FileTab, fileLanguage } from "./FileTab";

// The editor engine does not run in jsdom: a stand-in records what the tab hands it.
const editorProps = vi.fn();
vi.mock("./FileEditor", () => ({
  default: (props: {
    text: string; version: string; encoding: string; eol: string; path: string; line?: number;
    onChange?: (text: string) => void;
    onSaved: (saved: { text: string; version: string; encoding: string; eol: string }) => void;
  }) => {
    editorProps(props);
    return <div data-testid="side-file-editor">
      <pre>{props.text}</pre>
      <button type="button" onClick={() => props.onChange?.("# Live edited heading\n")}>mock edit</button>
      <button type="button" onClick={() => props.onSaved({ text: "saved text", version: "v2", encoding: "utf-8", eol: "\n" })}>mock save</button>
    </div>;
  },
}));

const diff: DiffFile[] = [{
  path: "C:/demo/app.py", added: 1, removed: 0, created: false, truncated: 0,
  lines: [{ kind: "add", text: "print('new')" }],
}];

function answer(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const textFile = (text: string | null, over: Record<string, unknown> = {}) => ({
  workspace_id: "w1", path: "C:/demo/app.py", text, version: "v1", size: 10,
  encoding: "utf-8", eol: "\n", binary: false, too_large: false, ...over,
});

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  clearFilePrefetchCaches();
  editorProps.mockClear();
  useSideFileStore.setState({ file: null, nonce: 0 });
  useFileCommentsStore.setState({ byTarget: {}, focusNonce: {} });
  useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
  useIdeChatStore.setState({ workspace: { id: "w1", name: "Repo", path: "C:/Repo" } });
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the side panel's File tab", () => {
  it("asks for a click while no file is picked", () => {
    render(<FileTab />);
    expect(screen.getByText("Click a file in a thread's work to read it here.")).toBeTruthy();
  });

  it("grants the clicked file and shows its text", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("print('hello')\n")));
    act(() => useSideFileStore.getState().show({ path: "app.py", folder: "C:\\demo", diff: null }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    expect(screen.getByText(/print\('hello'\)/)).toBeTruthy();
    expect(screen.getByTestId("side-file-name").textContent).toBe("app.py");
    // The relative path is read from the thread's folder.
    const [grantUrl, grantInit] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(grantUrl).toBe("/api/agentic-ide/workspaces/w1/outside-files");
    expect(JSON.parse(String(grantInit.body))).toEqual({ path: "C:\\demo\\app.py" });
    expect(String(fetchMock.mock.calls[1][0])).toContain("/text-file?path=C%3A%2Fdemo%2Fapp.py");
    // Without a change from the click there is nothing to switch to.
    expect(screen.queryByRole("tab")).toBeNull();
    // The file opens in the editor, based on the version just read, so a save never overwrites a newer file.
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({
      text: "print('hello')\n", version: "v1", encoding: "utf-8", eol: "\n", path: "C:/demo/app.py",
    }));
  });

  it("opens a linked sibling folder, edits its file beside the chat, and can return", async () => {
    const folder = "C:/Other Checkout";
    const file = folder + "/note.py";
    const directory = {
      kind: "directory", path: folder, entries: [{ path: "note.py", name: "note.py", is_directory: false }],
    };
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/outside-files")) {
        return answer(JSON.parse(String(init?.body)).path === file ? { path: file, kind: "file" } : directory);
      }
      if (url.includes("/text-file?")) return answer(textFile("print('outside')", { path: file }));
      return answer({}, 404);
    });
    render(<>
      <ChatPathOpener.Provider value={(path, line) => openPathBeside(path, "C:/Repo", line)}>
        <ChatMarkdown text="[Other checkout](../Other%20Checkout/)" />
      </ChatPathOpener.Provider>
      <FileTab />
    </>);
    fireEvent.click(screen.getByRole("link", { name: "Other checkout" }));
    fireEvent.click(await screen.findByRole("button", { name: "note.py" }));
    await screen.findByTestId("side-file-editor");
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({ path: file, text: "print('outside')" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("button", { name: "note.py" })).toBeTruthy();
    expect(fetchMock.mock.calls.every(([url]) => url.startsWith("/api/agentic-ide/workspaces/w1/"))).toBe(true);
  });

  it("keeps what was saved when the view flips to the change and back", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("print('hello')\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "", diff }));
    render(<FileTab />);
    fireEvent.click(screen.getByRole("tab", { name: "File" }));
    fireEvent.click(await screen.findByRole("button", { name: "mock save" }));
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    fireEvent.click(screen.getByRole("tab", { name: "File" }));
    // The editor comes back on the saved text and version, not on what was read first.
    await waitFor(() => expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({ text: "saved text", version: "v2" })));
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("uses the warm cache on the next click after a manual disk reload", async () => {
    const file = { path: "C:/demo/app.py", folder: "", diff: null };
    const grant = () => answer({ workspace_id: "w1", path: file.path, kind: "file" });
    fetchMock.mockResolvedValueOnce(grant()).mockResolvedValueOnce(answer(textFile("old")))
      .mockResolvedValueOnce(grant()).mockResolvedValueOnce(answer(textFile("updated")));
    act(() => useSideFileStore.getState().show(file));
    render(<FileTab />);
    await screen.findByText("old");
    fireEvent.click(screen.getByRole("button", { name: "Read the file again" }));
    await screen.findByText("updated");
    act(() => useSideFileStore.getState().show({ ...file }));
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(screen.getByText("updated")).toBeTruthy();
  });

  it("drops the unsaved text when the file is read again", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("on disk\n")))
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("on disk\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "", diff: null }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    setDraft("w1", "C:/demo/app.py", { text: "typed\n", version: "v1" });
    fireEvent.click(screen.getByRole("button", { name: "Read the file again" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(getDraft("w1", "C:/demo/app.py")).toBeUndefined();
  });

  it("opens a clicked edit directly in the editor with inline diff hunks, and lets you flip to Change view", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("import os\nprint('new')\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "", diff }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({
      diffHunks: [expect.objectContaining({
        lines: [expect.objectContaining({ kind: "add", text: "print('new')", new_no: 2 })],
      })],
    }));
    // Switching to Change renders the full continuous diff with the added line numbered.
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("change");
    await waitFor(() => expect(screen.getByText("import os")).toBeTruthy());
    const row = screen.getByText("print('new')").closest("[data-kind]");
    expect(row?.getAttribute("data-kind")).toBe("add");
    expect(row?.getAttribute("data-first-change")).toBe("true");
    expect(row?.textContent).toContain("2");
    // A long changed line wraps in the panel, like the file does, instead of scrolling sideways.
    expect(screen.getByText("print('new')").className).toContain("whitespace-pre-wrap");
    expect(screen.getByTestId("explorer-diff").className).not.toContain("min-w-max");
    fireEvent.click(screen.getByRole("tab", { name: "File" }));
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
  });

  it("falls back to Change when the file cannot be read, and still offers File notice", async () => {
    fetchMock.mockResolvedValueOnce(answer({ detail: "That file is unavailable." }, 404));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/gone.py", folder: "", diff }));
    render(<FileTab />);
    await waitFor(() => expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("change"));
    fireEvent.click(screen.getByRole("tab", { name: "File" }));
    await waitFor(() => expect(screen.getByText(/This file cannot be read/)).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Show the change" }));
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("change");
  });

  it("names the file and the folder it looked in when a bare file name is nowhere", async () => {
    fetchMock.mockResolvedValueOnce(answer({ detail: "That file is unavailable." }, 404));
    act(() => useSideFileStore.getState().show({ path: "installDemo.ts", folder: "C:\\Users\\me\\Personal Jarvis", diff: null }));
    render(<FileTab />);
    const notice = await screen.findByText(/installDemo\.ts is not in Personal Jarvis/);
    // It says why: the answer gave no full path, so the file may be in another project.
    expect(notice.textContent).toContain("without a full path");
    expect(screen.queryByText(/may have been moved or deleted/)).toBeNull();
  });

  it("opens at the line a reference named", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/notes.cfg2", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("first\nsecond\nthird\n", { path: "C:/demo/notes.cfg2" })));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/notes.cfg2", folder: "", diff: null, line: 2 }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-line").textContent).toBe("L2");
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({ line: 2 }));
  });

  it("names a binary file instead of drawing it", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/a.bin", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile(null, { binary: true })));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/a.bin", folder: "", diff: null }));
    render(<FileTab />);
    await waitFor(() => expect(screen.getByText(/This file is not text/)).toBeTruthy());
  });

  it("opens a Markdown file in Preview by default, with live Split and Source views and Ctrl+Shift+V toggle", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/README.md", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("# Hello Markdown\n\nSee [Guide](./guide.md)\n", { path: "C:/demo/README.md" })));
    act(() => useSideFileStore.getState().show({ path: "README.md", folder: "C:\\demo", diff: null }));
    render(<FileTab />);

    const preview = await screen.findByTestId("side-file-markdown");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("preview");
    expect(preview.querySelector("h1")?.textContent).toBe("Hello Markdown");
    expect(screen.getByRole("tab", { name: "Preview" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Split" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Source" })).toBeTruthy();

    // Split shows both Monaco source and live preview, updating on every edit before save.
    fireEvent.click(screen.getByRole("tab", { name: "Split" }));
    expect(await screen.findByTestId("side-file-split")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "mock edit" }));
    await waitFor(() => expect(screen.getByTestId("side-file-markdown").querySelector("h1")?.textContent).toBe("Live edited heading"));

    // Ctrl+Shift+V switches between Preview and Source.
    fireEvent.click(screen.getByRole("tab", { name: "Preview" }));
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("preview");
    fireEvent.keyDown(screen.getByTestId("side-file-tab"), { key: "V", ctrlKey: true, shiftKey: true });
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
  });

  it("opens a Markdown file with a line reference directly in Source at that line", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/README.md", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("# Title\n\nLine 3\n", { path: "C:/demo/README.md" })));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/README.md", folder: "", diff: null, line: 3 }));
    render(<FileTab />);

    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({ line: 3 }));
    expect(screen.getByRole("tab", { name: "Preview" })).toBeTruthy();
  });

  it("opens a clicked chat file directly in File editor with git diff hunks, and lets you flip to Change", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "src/app.py", kind: "file" });
      if (url.includes("/text-file?")) return answer(textFile("one\nTWO\nthree\n", { path: "src/app.py" }));
      if (url.includes("/diff?")) {
        return answer({
          workspace_id: "w1",
          path: "src/app.py",
          status: "modified",
          binary: false,
          added: 1,
          removed: 1,
          truncated: false,
          hunks: [{
            header: "@@ -1,3 +1,3 @@",
            lines: [
              { kind: "ctx", text: "one", old_no: 1, new_no: 1 },
              { kind: "del", text: "two", old_no: 2, new_no: null },
              { kind: "add", text: "TWO", old_no: null, new_no: 2 },
              { kind: "ctx", text: "three", old_no: 3, new_no: 3 },
            ],
          }],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("src/app.py", "C:/Repo", undefined, undefined, { commits: ["1517ad4449"], sinceMs: 1_700_000_000_000 }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
    expect(screen.getByText("+1")).toBeTruthy();
    expect(screen.getByText("−1")).toBeTruthy();
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({
      diffHunks: [expect.objectContaining({ header: "@@ -1,3 +1,3 @@" })],
    }));
    // Commit and turn-start hints travel to the backend diff route for landed changes.
    const diffUrl = fetchMock.mock.calls.map(([u]) => String(u)).find((u) => u.includes("/diff?"));
    expect(diffUrl).toContain("commits=1517ad4449");
    expect(diffUrl).toContain("since_ms=1700000000000");
    // Flipping to Change shows the standalone diff view.
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await screen.findByTestId("side-file-change");
    expect(screen.getByText("two").closest("[data-kind]")?.getAttribute("data-kind")).toBe("del");
    expect(screen.getByText("TWO").closest("[data-kind]")?.getAttribute("data-kind")).toBe("add");
  });

  it("stays on File with no Change tab when a clicked chat file is unchanged in git", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "notes.txt", kind: "file" });
      if (url.includes("/text-file?")) return answer(textFile("# Docs\n", { path: "notes.txt" }));
      if (url.includes("/diff?")) {
        return answer({
          workspace_id: "w1", path: "notes.txt", status: "unchanged", binary: false,
          added: 0, removed: 0, truncated: false, hunks: [],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("notes.txt", "C:/Repo"));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("still shows a deleted chat file's red diff when disk read fails", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ detail: "That file is unavailable." }, 404);
      if (url.includes("/api/agentic-ide/git/diff?")) {
        return answer({
          workspace_id: "", path: "src/old.py", status: "deleted", binary: false,
          added: 0, removed: 1, truncated: false,
          hunks: [{ header: "@@ -1,1 +0,0 @@", lines: [{ kind: "del", text: "bye", old_no: 1, new_no: null }] }],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("src/old.py", "C:/Repo"));
    render(<FileTab />);
    await screen.findByTestId("side-file-change");
    expect(screen.getByText("bye").closest("[data-kind]")?.getAttribute("data-kind")).toBe("del");
  });

  it("numbers multiple tool edits to the same file without repeating its path header", async () => {
    const multi: DiffFile[] = [
      { path: "C:/demo/app.py", added: 1, removed: 0, created: false, truncated: 0, lines: [{ kind: "add", text: "first_new" }] },
      { path: "C:/demo/app.py", added: 1, removed: 0, created: false, truncated: 0, lines: [{ kind: "add", text: "second_new" }] },
    ];
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("top\nfirst_new\nmid\nsecond_new\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "", diff: multi }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await waitFor(() => expect(screen.getByText("top")).toBeTruthy());
    expect(screen.getByText("mid")).toBeTruthy();
    expect(screen.getByText("first_new").closest("[data-kind]")?.getAttribute("data-new-line")).toBe("2");
    expect(screen.getByText("second_new").closest("[data-kind]")?.getAttribute("data-new-line")).toBe("4");
    expect(screen.queryByText("C:/demo/app.py")).toBeNull();
  });

  it("shows the complete file in Change view for a git diff and scrolls to the first changed line", async () => {
    const fileLines = Array.from({ length: 40 }, (_, i) => (i === 24 ? "CHANGED_25" : `line_${i + 1}`)).join("\n") + "\n";
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "src/app.py", kind: "file" });
      if (url.includes("/text-file?")) return answer(textFile(fileLines, { path: "src/app.py" }));
      if (url.includes("/diff?")) {
        return answer({
          workspace_id: "w1",
          path: "src/app.py",
          status: "modified",
          binary: false,
          added: 1,
          removed: 1,
          truncated: false,
          hunks: [{
            header: "@@ -24,3 +24,3 @@",
            lines: [
              { kind: "ctx", text: "line_24", old_no: 24, new_no: 24 },
              { kind: "del", text: "line_25", old_no: 25, new_no: null },
              { kind: "add", text: "CHANGED_25", old_no: null, new_no: 25 },
              { kind: "ctx", text: "line_26", old_no: 26, new_no: 26 },
            ],
          }],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("src/app.py", "C:/Repo"));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await waitFor(() => expect(screen.getByText("line_1")).toBeTruthy());
    expect(screen.getByText("line_40")).toBeTruthy();
    const firstChanged = screen.getByText("line_25").closest("[data-kind]");
    expect(firstChanged?.getAttribute("data-first-change")).toBe("true");
  });

  it("lets the user add an inline line comment via the gutter + button and stages it for the composer", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("import os\nprint('new')\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "C:/demo", diff }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await waitFor(() => expect(screen.getByText("import os")).toBeTruthy());
    const triggers = screen.getAllByTestId("diff-line-comment-trigger");
    fireEvent.mouseDown(triggers[1], { button: 0 });
    fireEvent.mouseUp(window);
    const input = await screen.findByTestId("inline-comment-input");
    fireEvent.change(input, { target: { value: "Use logger instead of print" } });
    fireEvent.click(screen.getByTestId("inline-comment-submit"));
    expect(await screen.findByTestId("inline-comment-card")).toBeTruthy();
    expect(screen.getByText("Use logger instead of print")).toBeTruthy();
    const staged = useFileCommentsStore.getState().byTarget.s1;
    expect(staged).toHaveLength(1);
    expect(staged[0]).toMatchObject({
      displayPath: "app.py",
      startLine: 2,
      endLine: 2,
      comment: "Use logger instead of print",
    });
  });

  it("shows the blue comment indicator on unplaced diff hunks without line numbers", async () => {
    const unplacedDiff: DiffFile[] = [{
      path: "C:/demo/app.py", added: 1, removed: 1, created: false, truncated: 0,
      lines: [
        { kind: "del", text: "removed_line()" },
        { kind: "add", text: "replaced_later_in_file()" },
      ],
    }];
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("completely_different_content()\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "C:/demo", diff: unplacedDiff }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await waitFor(() => expect(screen.getByText("replaced_later_in_file()")).toBeTruthy());
    const triggers = screen.getAllByTestId("diff-line-comment-trigger");
    expect(triggers).toHaveLength(2);
    fireEvent.mouseDown(triggers[1], { button: 0 });
    fireEvent.mouseUp(window);
    const input = await screen.findByTestId("inline-comment-input");
    fireEvent.change(input, { target: { value: "Check this unplaced line" } });
    fireEvent.click(screen.getByTestId("inline-comment-submit"));
    expect(await screen.findByTestId("inline-comment-card")).toBeTruthy();
    expect(screen.getByText("Check this unplaced line")).toBeTruthy();
  });

  it("switches to the focused editable file at the clicked line when double-clicking in Change view", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/app.py", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile("import os\nprint('new')\nreturn 0\n")));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/app.py", folder: "C:/demo", diff }));
    render(<FileTab />);
    await screen.findByTestId("side-file-editor");
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    await waitFor(() => expect(screen.getByText("print('new')")).toBeTruthy());
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("change");
    fireEvent.doubleClick(screen.getByText("print('new')"));
    await screen.findByTestId("side-file-editor");
    expect(screen.getByTestId("side-file-body").getAttribute("data-view")).toBe("file");
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({
      line: 2,
      focusSeq: 1,
    }));
  });

  it("prefers git diff over fallback tool diff when preferGitDiff is set, and falls back when git is unchanged", async () => {
    const staleToolDiff: DiffFile[] = [{
      path: "src/app.py", added: 6, removed: 2, created: false, truncated: 0,
      lines: [{ kind: "add", text: "truncated" }],
    }];
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "src/app.py", kind: "file" });
      if (url.includes("/text-file?")) return answer(textFile("full\n", { path: "src/app.py" }));
      if (url.includes("/diff?")) {
        return answer({
          workspace_id: "w1",
          path: "src/app.py",
          status: "modified",
          binary: false,
          added: 21,
          removed: 1,
          truncated: false,
          hunks: [{
            header: "@@ -1,2 +1,22 @@",
            lines: [
              { kind: "del", text: "old line", old_no: 1, new_no: null },
              { kind: "add", text: "new full line", old_no: null, new_no: 1 },
            ],
          }],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("src/app.py", "C:/Repo", undefined, undefined, {
      diff: staleToolDiff,
      commits: ["ea65985b70"],
      preferGitDiff: true,
    }));
    render(<FileTab />);
    await waitFor(() => expect(screen.getByText("+21")).toBeTruthy());
    expect(screen.getByText("−1")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    expect(await screen.findByText("new full line")).toBeTruthy();

    // When git reports no diff (e.g. unlanded external worktree), fallback tool diff stays visible.
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "src/app.py", kind: "file" });
      if (url.includes("/text-file?")) return answer(textFile("full\n", { path: "src/app.py" }));
      if (url.includes("/diff?")) {
        return answer({
          workspace_id: "w1", path: "src/app.py", status: "unchanged", binary: false,
          added: 0, removed: 0, truncated: false, hunks: [],
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("src/app.py", "C:/Repo", undefined, undefined, {
      diff: staleToolDiff,
      preferGitDiff: true,
    }));
    await waitFor(() => expect(screen.getByText("+6")).toBeTruthy());
    fireEvent.click(screen.getByRole("tab", { name: "Change" }));
    expect(await screen.findByText("truncated")).toBeTruthy();
  });

  it("ignores a late workspace patch if only the alternate file could be read", async () => {
    let finish!: (response: Response) => void;
    const slow = new Promise<Response>((resolve) => { finish = resolve; });
    const diffResponse = (added: number) => answer({
      added, removed: 0, hunks: [{ header: "@@ -1,0 +1,1 @@", lines: [
        { kind: "add", text: "alternate", old_no: null, new_no: 1 },
      ] }],
    });
    let reads = 0;
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "C:/Repo/src/other.py", kind: "file" });
      if (url.includes("/text-file?")) return ++reads === 1 ? answer({}, 404) : answer(textFile("alternate"));
      if (url.includes("/git/diff?")) return diffResponse(2);
      if (url.includes("/diff?")) return slow;
      return answer({}, 404);
    });
    act(() => openPathBeside("src/missing.py", "C:/Repo"));
    render(<FileTab />);
    expect(await screen.findByText("alternate")).toBeTruthy();
    expect(await screen.findByText("+2")).toBeTruthy();
    await act(async () => { finish(diffResponse(8)); await slow; });
    expect(screen.queryByText("+8")).toBeNull();
    expect(screen.getByText("+2")).toBeTruthy();
  });

  it("shows a saved file and refreshed changes even when its original diff arrives last", async () => {
    let finish!: (response: Response) => void;
    const slow = new Promise<Response>((resolve) => { finish = resolve; });
    const diffResponse = (added: number) => answer({
      added, removed: 0, hunks: [{ header: "@@ -1,0 +1,1 @@", lines: [
        { kind: "add", text: "saved text", old_no: null, new_no: 1 },
      ] }],
    });
    let requests = 0;
    fetchMock.mockImplementation((url: string) => {
      if (url.includes("/diff?")) return ++requests === 1 ? slow : Promise.resolve(diffResponse(2));
      return Promise.resolve(answer(textFile("initial", { path: "src/fast.ts" })));
    });
    act(() => openPathBeside("src/fast.ts", "C:/Repo"));
    render(<FileTab />);
    fireEvent.click(await screen.findByRole("button", { name: "mock save" }));
    expect(await screen.findByText("+2")).toBeTruthy();
    await act(async () => { finish(diffResponse(8)); await slow; });
    expect(screen.getByText("saved text")).toBeTruthy();
    expect(screen.queryByText("+8")).toBeNull();
    expect(screen.getByText("+2")).toBeTruthy();
    expect(fetchMock.mock.calls.filter(([url]) => url.includes("/text-file?"))).toHaveLength(1);
  });

  it("opens the editor immediately when text resolves without blocking on a slow git diff", async () => {
    let resolveDiff!: (res: Response) => void;
    const pendingDiff = new Promise<Response>((resolve) => { resolveDiff = resolve; });
    fetchMock.mockImplementation((url: string) => {
      if (url.includes("/text-file?")) {
        return Promise.resolve(answer(textFile("const x = 1;\n", { path: "src/fast.ts" })));
      }
      if (url.includes("/diff?")) return pendingDiff;
      return Promise.resolve(answer({}, 404));
    });
    act(() => openPathBeside("src/fast.ts", "C:/Repo"));
    render(<FileTab />);
    // Editor is already visible and editable BEFORE git diff has returned!
    await screen.findByTestId("side-file-editor");
    expect(screen.getByText(/const x = 1;/)).toBeTruthy();
    expect(screen.queryByText("+1")).toBeNull();
    // Once git diff resolves, the diff stats and hunks stream into the already-open editor.
    act(() => {
      resolveDiff(answer({
        workspace_id: "w1",
        path: "src/fast.ts",
        status: "modified",
        binary: false,
        added: 1,
        removed: 0,
        truncated: false,
        hunks: [{
          header: "@@ -1,0 +1,1 @@",
          lines: [{ kind: "add", text: "const x = 1;", old_no: null, new_no: 1 }],
        }],
      }));
    });
    await waitFor(() => expect(screen.getByText("+1")).toBeTruthy());
    expect(editorProps).toHaveBeenLastCalledWith(expect.objectContaining({
      diffHunks: [expect.objectContaining({ header: "@@ -1,0 +1,1 @@" })],
    }));
  });
});

describe("files the File tab shows as themselves", () => {
  it("plays a video from the granted path", async () => {
    fetchMock.mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/Users/me/Downloads/demo.mp4", kind: "file" }));
    act(() => useSideFileStore.getState().show({ path: "C:\\Users\\me\\Downloads\\demo.mp4", folder: "", diff: null }));
    const { container } = render(<FileTab />);
    await waitFor(() => expect(container.querySelector("video")).toBeTruthy());
    expect(container.querySelector("video")?.getAttribute("src")).toContain("demo.mp4");
    // A video is never read as text.
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("resolves a bare media filename inside the workspace or an external archive instead of rendering a broken 404 video", async () => {
    const externalVideo = "C:/Users/me/marketing-archive/video/Dodaios-Desktop-Demo.mp4";
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/outside-files")) {
        const requestedPath = (JSON.parse(String(init?.body)) as { path: string }).path;
        if (requestedPath === externalVideo) return answer({ workspace_id: "w1", path: externalVideo, kind: "file" });
        return answer({ detail: "That file is unavailable." }, 404);
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("Dodaios-Desktop-Demo.mp4", "C:/Repo", undefined, undefined, {
      candidates: [externalVideo],
    }));
    const { container } = render(<FileTab />);
    await waitFor(() => expect(container.querySelector("video")).toBeTruthy());
    const src = container.querySelector("video")?.getAttribute("src") ?? "";
    expect(src).toContain(encodeURIComponent(externalVideo));
    expect(screen.queryByText(/cannot be shown here/i)).toBeNull();
  });

  it("shows a clear not-found notice instead of a broken media error when a bare media file does not exist", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.includes("/typeahead?")) return answer({ trigger: "@", truncated: false, items: [] });
      return answer({ detail: "That file is unavailable." }, 404);
    });
    act(() => openPathBeside("ghost-demo.mp4", "C:/Repo"));
    const { container } = render(<FileTab />);
    const notice = await screen.findByText(/ghost-demo\.mp4 is not in Repo/);
    expect(notice).toBeTruthy();
    expect(container.querySelector("video")).toBeNull();
  });

  it("extracts and previews Office documents in the side panel instead of refusing them as binary", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/outside-files")) return answer({ workspace_id: "w1", path: "docs/brief.docx", kind: "file" });
      if (url.includes("/file-preview?")) {
        return answer({
          workspace_id: "w1",
          path: "docs/brief.docx",
          name: "brief.docx",
          size: 1200,
          media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          text: "Quarterly launch summary",
          truncated: false,
          hex_preview: null,
        });
      }
      return answer({}, 404);
    });
    act(() => openPathBeside("docs/brief.docx", "C:/Repo"));
    render(<FileTab />);
    expect((await screen.findByTestId("code-editor-extracted")).textContent).toContain("Quarterly launch summary");
  });

  it("recovers cleanly when reloading a failed video or switching to another media file", async () => {
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/outside-files")) {
        const requestedPath = (JSON.parse(String(init?.body)) as { path: string }).path;
        return answer({ workspace_id: "w1", path: requestedPath.replace(/\\/g, "/"), kind: "file" });
      }
      return answer({}, 404);
    });
    act(() => useSideFileStore.getState().show({ path: "C:/Archive/first.mp4", folder: "", diff: null }));
    const { container } = render(<FileTab />);
    const firstVideo = await waitFor(() => {
      const el = container.querySelector("video");
      expect(el).toBeTruthy();
      return el!;
    });
    const firstSrc = firstVideo.getAttribute("src");
    fireEvent.error(firstVideo);
    expect(await screen.findByText("This file cannot be shown here.")).toBeTruthy();

    // Reloading generates a fresh URL and retries playback.
    fireEvent.click(screen.getByRole("button", { name: "Read the file again" }));
    const reloadedVideo = await waitFor(() => {
      const el = container.querySelector("video");
      expect(el).toBeTruthy();
      return el!;
    });
    expect(reloadedVideo.getAttribute("src")).not.toBe(firstSrc);

    // Switching after a failure immediately shows the next file with no stuck error state.
    fireEvent.error(reloadedVideo);
    expect(await screen.findByText("This file cannot be shown here.")).toBeTruthy();
    act(() => useSideFileStore.getState().show({ path: "C:/Archive/second.mp4", folder: "", diff: null }));
    await waitFor(() => expect(container.querySelector("video")?.getAttribute("src")).toContain("second.mp4"));
    expect(screen.queryByText("This file cannot be shown here.")).toBeNull();
  });

  it("offers to open a file it cannot read on the computer", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/setup.exe", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile(null, { binary: true })))
      .mockResolvedValueOnce(answer({ opened: true }));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/setup.exe", folder: "", diff: null }));
    render(<FileTab />);
    fireEvent.click(await screen.findByRole("button", { name: /open/i }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    const [url, init] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(url).toBe("/api/settings/open-path");
    expect(JSON.parse(String(init.body))).toEqual({ path: "C:/demo/setup.exe" });
  });

  it("offers to open a file past the size cap on the computer", async () => {
    fetchMock
      .mockResolvedValueOnce(answer({ workspace_id: "w1", path: "C:/demo/chat.db", kind: "file" }))
      .mockResolvedValueOnce(answer(textFile(null, { path: "C:/demo/chat.db", too_large: true })))
      .mockResolvedValueOnce(answer({ opened: true }));
    act(() => useSideFileStore.getState().show({ path: "C:/demo/chat.db", folder: "", diff: null }));
    render(<FileTab />);
    await screen.findByText(/too large to show/);
    fireEvent.click(screen.getByRole("button", { name: /open/i }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    const [url, init] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(url).toBe("/api/settings/open-path");
    expect(JSON.parse(String(init.body))).toEqual({ path: "C:/demo/chat.db" });
  });
});

describe("absoluteFilePath", () => {
  it("keeps an absolute path and joins a relative one to the thread's folder", () => {
    expect(absoluteFilePath("C:\\demo\\a.py", "C:\\Repo")).toBe("C:\\demo\\a.py");
    expect(absoluteFilePath("/home/me/a.py", "/repo")).toBe("/home/me/a.py");
    expect(absoluteFilePath("src/a.py", "C:\\Repo\\")).toBe("C:\\Repo\\src\\a.py");
    expect(absoluteFilePath("./src/a.py", "/home/me/repo")).toBe("/home/me/repo/src/a.py");
    expect(absoluteFilePath("a.py", "")).toBe("a.py");
    expect(absoluteFilePath("~/Downloads/a.md", "C:\\Repo")).toBe("~/Downloads/a.md");
  });
});

describe("fileLanguage", () => {
  it("reads the highlighter's language from the file name", () => {
    expect(fileLanguage("C:/x/app.PY")).toBe("python");
    expect(fileLanguage("src/view.tsx")).toBe("tsx");
    expect(fileLanguage("Makefile")).toBe("");
    expect(fileLanguage(".env")).toBe("");
  });
});
