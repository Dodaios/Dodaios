import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fileKeyOf, useCodeEditorStore } from "@/store/codeEditor";
import { checkDisk, loadFile, loadHead, modelOf, saveFile, setMonaco } from "./editorModels";
import { clearFilePrefetchCaches, peekCachedTextFile } from "./filePrefetch";

const ws = "w1";
const path = "src/app.ts";
const key = fileKeyOf(ws, path);
const store = () => useCodeEditorStore.getState();
const response = (text: string, version: string) =>
  Response.json({ workspace_id: ws, path, text, version, encoding: "utf-8", eol: "\n" });

function model(text: string) {
  let version = 1;
  return {
    getValue: () => text,
    setValue(value: string) { text = value; version++; },
    getAlternativeVersionId: () => version,
    getLineCount: () => 1,
    setEOL: vi.fn(),
    isDisposed: () => false,
    onDidChangeContent: () => ({ dispose: vi.fn() }),
    dispose: vi.fn(),
  };
}

describe("editor read and write ordering", () => {
  const request = vi.fn();
  beforeEach(() => {
    clearFilePrefetchCaches();
    vi.stubGlobal("fetch", request.mockReset());
    setMonaco({
      Uri: { from: (uri: unknown) => uri },
      languages: { getLanguages: () => [] },
      editor: { createModel: model, EndOfLineSequence: { LF: 0 } },
    } as unknown as Parameters<typeof setMonaco>[0]);
  });
  afterEach(() => {
    useCodeEditorStore.setState({ files: {}, tabs: [], active: {}, diffBases: {} });
    vi.unstubAllGlobals();
  });

  it("coalesces overlapping status polls, even when the response is slow", async () => {
    store().openFile(ws, path);
    request.mockResolvedValueOnce(response("on disk", "v1"));
    await loadFile(key);
    request.mockClear().mockResolvedValueOnce(Response.json({ version: "v1" }));
    await Promise.all(Array.from({ length: 20 }, () => checkDisk(key)));
    expect(request).toHaveBeenCalledTimes(1);
    request.mockResolvedValueOnce(Response.json({ version: null }));
    await checkDisk(key);
    expect(store().files[key].deleted).toBe(true);
    expect(peekCachedTextFile(ws, path)).toBeNull();
  });

  it("keeps edits made during a save out of the disk cache and rejects an older status poll", async () => {
    store().openFile(ws, path);
    request.mockResolvedValueOnce(response("old", "v1"));
    await loadFile(key);
    let finish!: (r: Response) => void;
    request.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const pending = checkDisk(key);
    const buffer = modelOf(key)!;
    buffer.setValue("saved");
    request.mockResolvedValueOnce(response("saved", "v2"));
    const saving = saveFile(key);
    buffer.setValue("typed later");
    expect(await saving).toBe(true);
    finish(Response.json({ version: null }));
    await pending;
    expect(peekCachedTextFile(ws, path)?.value).toMatchObject({ text: "saved", version: "v2" });
    expect(buffer.getValue()).toBe("typed later");
    expect(store().files[key]).toMatchObject({ version: "v2", dirty: true, deleted: false });
  });

  it("never overwrites the active comparison with a slower previous revision", async () => {
    const open = (ref: string) => store().openFile(ws, path, { mode: "diff", base: { ref, label: ref } });
    open("1234567");
    let finish!: (r: Response) => void;
    request.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const old = loadHead(key);
    open("89abcde");
    request.mockResolvedValueOnce(Response.json({ text: "new base" }));
    const current = loadHead(key);
    expect(loadHead(key)).toBe(current);
    const first = await current;
    expect(first?.getValue()).toBe("new base");
    finish(Response.json({ text: "previous base" }));
    expect(await old).toBeNull();
    expect(first?.getValue()).toBe("new base");
    expect(request).toHaveBeenCalledTimes(2);
  });
});
