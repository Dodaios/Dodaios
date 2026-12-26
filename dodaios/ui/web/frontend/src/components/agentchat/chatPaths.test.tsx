import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatMarkdown } from "./ChatMarkdown";
import { ChatFileIcon, ChatFileStat, ChatPathDrag, ChatPathOpener, fileRefInCode, pathInCode } from "./chatPaths";
import { WORKSPACE_PATH_TYPE, extractPaneDrop } from "@/components/agentic/paneDrop";

afterEach(cleanup);

describe("pathInCode", () => {
  it.each([
    ["todo.md", "todo.md"],
    ["package.json", "package.json"],
    [".env", ".env"],
    ["src/app.ts:42", "src/app.ts"],
    ["src/app.ts:42:7", "src/app.ts"],
    ["src/app.ts:42-64", "src/app.ts"],
    ["src/app.ts#L42C7", "src/app.ts"],
    ["docs/ci-pipeline.md#L12", "docs/ci-pipeline.md"],
    ["./scripts/run.py", "./scripts/run.py"],
    ["src/components/", "src/components/"],
    ["C:\\Users\\me\\Downloads\\Dodaios Demo.mp4", "C:\\Users\\me\\Downloads\\Dodaios Demo.mp4"],
    ["C:/Users/me/Desktop", "C:/Users/me/Desktop"],
    ["~/Downloads/notes.txt", "~/Downloads/notes.txt"],
    ["/home/me/repo", "/home/me/repo"],
    ["/srv/app/main.py:3", "/srv/app/main.py"],
  ])("reads %s as a path", (code, path) => {
    expect(pathInCode(code)).toBe(path);
  });

  it.each([
    "nvidia-smi", "item.text", "useSideFileStore.getState", "v4.2.3", "example.com", "fix/bar-crisp-edges",
    "release/v4.2.3", "/api/settings/open-path", "/compact", "@/lib/utils", "https://example.com/a.md",
    "npm run build", "foo(bar.ts)", "localhost:8080", "", "a.md\nb.md",
  ])("leaves %s as code", (code) => {
    expect(pathInCode(code)).toBeNull();
  });
});

describe("fileRefInCode", () => {
  it.each([
    ["src/app.ts", { path: "src/app.ts" }],
    ["memory/vault/legacy_import.py:321", { path: "memory/vault/legacy_import.py", line: 321 }],
    ["src/app.ts:42:7", { path: "src/app.ts", line: 42, column: 7 }],
    ["src/app.ts:42-64", { path: "src/app.ts", line: 42, endLine: 64 }],
    ["docs/ci.md#L12-L20", { path: "docs/ci.md", line: 12, endLine: 20 }],
    ["docs/ci.md#L12C3", { path: "docs/ci.md", line: 12, column: 3 }],
    ["main.c(7,2)", { path: "main.c", line: 7, column: 2 }],
  ])("reads %s with its place in the file", (code, ref) => {
    expect(fileRefInCode(code)).toEqual(ref);
  });

  it("is null for code", () => {
    expect(fileRefInCode("localhost:8080")).toBeNull();
  });
});

describe("paths in a thread's answer", () => {
  it("opens a path in code beside the conversation", () => {
    const open = vi.fn();
    render(<ChatPathOpener.Provider value={open}>
      <ChatMarkdown text={"Saved `todo.md`; ran `nvidia-smi`."} />
    </ChatPathOpener.Provider>);
    const links = screen.getAllByTestId("chat-path-link");
    expect(links.map((link) => link.textContent)).toEqual(["todo.md"]);
    fireEvent.click(links[0]);
    expect(open).toHaveBeenCalledWith("todo.md");
  });

  it("draws a path as a file reference: glyph, name and line, never as code", () => {
    const open = vi.fn();
    const Glyph = ({ path }: { path: string }) => <svg data-testid="glyph" data-path={path} />;
    render(<ChatPathOpener.Provider value={open}><ChatFileIcon.Provider value={Glyph}>
      <ChatMarkdown text={"See `core/config.py:3134` and `wiki/obsidian-vault/`."} />
    </ChatFileIcon.Provider></ChatPathOpener.Provider>);
    const [file, folder] = screen.getAllByTestId("chat-path-link");
    expect(file.textContent).toBe("config.py · L3134");
    expect(file.querySelector("code")).toBeNull();
    expect(file.dataset.fileRef).toBe("file");
    expect(screen.getByTestId("glyph").dataset.path).toBe("core/config.py");
    // A folder wears the folder glyph and its own name.
    expect(folder.textContent).toBe("obsidian-vault");
    expect(folder.dataset.fileRef).toBe("folder");
    fireEvent.click(file);
    expect(open).toHaveBeenCalledWith("core/config.py", 3134);
  });

  it("tells two files of the same name apart by their folders", () => {
    render(<ChatPathOpener.Provider value={vi.fn()}>
      <ChatMarkdown text={"`society/memory.py:3` differs from `core/memory.py`; `state.py` is alone."} />
    </ChatPathOpener.Provider>);
    expect(screen.getAllByTestId("chat-path-link").map((link) => link.textContent))
      .toEqual(["memory.py · society · L3", "memory.py · core", "state.py"]);
  });

  it("draws a link worded as its file as a reference, at the linked line", () => {
    const open = vi.fn();
    render(<ChatPathOpener.Provider value={open}>
      <ChatMarkdown text={"In [app.ts:42](src/app.ts#L42), see [the notes](<C:/Users/me/notes.md>)."} />
    </ChatPathOpener.Provider>);
    const [reference] = screen.getAllByTestId("chat-path-link");
    expect(reference.textContent).toBe("app.ts · L42");
    fireEvent.click(reference);
    expect(open).toHaveBeenCalledWith("src/app.ts", 42);
    // A link worded as prose stays a link.
    expect(screen.getByText("the notes").closest("[data-testid=chat-path-link]")).toBeNull();
  });

  it("opens a linked local file beside the conversation instead of on the computer", () => {
    const open = vi.fn();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<ChatPathOpener.Provider value={open}>
      <ChatMarkdown text={"See [the notes](<C:/Users/me/notes.md>)."} />
    </ChatPathOpener.Provider>);
    fireEvent.click(screen.getByText("the notes"));
    expect(open).toHaveBeenCalledWith("C:/Users/me/notes.md");
    expect(fetchMock).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("leaves code plain where nothing opens paths (the Dodaios chat)", () => {
    render(<ChatMarkdown text={"Saved `todo.md`."} />);
    expect(screen.queryByTestId("chat-path-link")).toBeNull();
    expect(screen.getByText("todo.md").tagName).toBe("CODE");
  });

  it("keeps a fenced block a code block", () => {
    const open = vi.fn();
    render(<ChatPathOpener.Provider value={open}>
      <ChatMarkdown text={"```\ntodo.md\n```"} />
    </ChatPathOpener.Provider>);
    expect(screen.queryByTestId("chat-path-link")).toBeNull();
  });
});

describe("a name written without its folder", () => {
  it("carries the folders the same answer names in full", () => {
    const open = vi.fn();
    render(<ChatPathOpener.Provider value={open}>
      <ChatMarkdown text={"All files are in `C:\\Users\\me\\Downloads\\logo\\`:\n\n- `logo.png`"} />
    </ChatPathOpener.Provider>);
    fireEvent.click(screen.getByText("logo.png"));
    expect(open).toHaveBeenCalledWith("logo.png", undefined, ["C:/Users/me/Downloads/logo"]);
  });

  it("shows green +N and red −M counts behind changed files, omitting unchanged files and folders", () => {
    const stats = vi.fn((path: string) => {
      if (path === "src/app.ts") return { added: 14, removed: 3 };
      if (path === "src/new.ts") return { added: 8, removed: 0 };
      if (path === "src/old.ts") return { added: 0, removed: 5 };
      if (path === "src/same.ts") return { added: 0, removed: 0 };
      return null;
    });
    render(
      <ChatPathOpener.Provider value={vi.fn()}>
        <ChatFileStat.Provider value={stats}>
          <ChatMarkdown
            text={"Edited `src/app.ts`, added [new.ts](src/new.ts), trimmed `src/old.ts`, checked `src/same.ts` in `src/`."}
          />
        </ChatFileStat.Provider>
      </ChatPathOpener.Provider>,
    );
    const links = screen.getAllByTestId("chat-path-link");
    expect(links).toHaveLength(5);

    const appStat = links[0].querySelector("[data-testid=chat-path-stat]");
    expect(appStat?.textContent).toBe("+14−3");
    expect(appStat?.querySelector(".text-success")?.textContent).toBe("+14");
    expect(appStat?.querySelector(".text-destructive")?.textContent).toBe("−3");

    const newStat = links[1].querySelector("[data-testid=chat-path-stat]");
    expect(newStat?.textContent).toBe("+8");
    expect(newStat?.querySelector(".text-destructive")).toBeNull();

    const oldStat = links[2].querySelector("[data-testid=chat-path-stat]");
    expect(oldStat?.textContent).toBe("−5");
    expect(oldStat?.querySelector(".text-success")).toBeNull();

    expect(links[3].querySelector("[data-testid=chat-path-stat]")).toBeNull();
    expect(links[4].querySelector("[data-testid=chat-path-stat]")).toBeNull();
  });
});

describe("dragging files out of chat output", () => {
  function dragTransfer() {
    const data = new Map<string, string>();
    return {
      effectAllowed: "",
      setData: (type: string, value: string) => { data.set(type, value); },
      getData: (type: string) => data.get(type) ?? "",
      get types() { return [...data.keys()]; },
      files: [],
    };
  }

  it("starts a workspace file drag when dragging a FileRefChip from inline code or a markdown link", () => {
    const resolveDrag = vi.fn((path: string, folders?: string[]) => ({
      path: `C:/Repo/${path}`,
      chatRef: { rawPath: path, folder: "C:/Repo", ...(folders?.length ? { answerFolders: folders } : {}) },
    }));
    render(
      <ChatPathOpener.Provider value={vi.fn()}>
        <ChatPathDrag.Provider value={resolveDrag}>
          <ChatMarkdown text={"See [ThreadTree-wQvvjHd6.js](dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js) and `openPathBeside.ts`."} />
        </ChatPathDrag.Provider>
      </ChatPathOpener.Provider>,
    );
    const [linked, inline] = screen.getAllByTestId("chat-path-link");
    expect(linked.getAttribute("draggable")).toBe("true");
    expect(inline.getAttribute("draggable")).toBe("true");

    const dt1 = dragTransfer();
    fireEvent.dragStart(linked, { dataTransfer: dt1 });
    expect(dt1.types).toContain(WORKSPACE_PATH_TYPE);
    expect(dt1.effectAllowed).toBe("copy");
    expect(extractPaneDrop(dt1 as unknown as DataTransfer)).toEqual({
      paths: ["C:/Repo/dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js"],
      files: [],
      chatRef: { rawPath: "dodaios/ui/web/dist/assets/ThreadTree-wQvvjHd6.js", folder: "C:/Repo" },
    });

    const dt2 = dragTransfer();
    fireEvent.dragStart(inline, { dataTransfer: dt2 });
    expect(extractPaneDrop(dt2 as unknown as DataTransfer)).toEqual({
      paths: ["C:/Repo/openPathBeside.ts"],
      files: [],
      chatRef: { rawPath: "openPathBeside.ts", folder: "C:/Repo" },
    });
  });

  it("allows dragging an absolute local file link even without a thread drag context", () => {
    render(<ChatMarkdown text={"See [the notes](<C:/Users/me/notes.md>)."} />);
    const link = screen.getByText("the notes").closest("a")!;
    expect(link.getAttribute("draggable")).toBe("true");
    const dt = dragTransfer();
    fireEvent.dragStart(link, { dataTransfer: dt });
    expect(extractPaneDrop(dt as unknown as DataTransfer)).toEqual({
      paths: ["C:/Users/me/notes.md"],
      files: [],
    });
  });
});
