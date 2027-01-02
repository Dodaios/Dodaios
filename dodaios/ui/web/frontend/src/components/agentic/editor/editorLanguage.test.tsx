import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useEditorLanguage } from "./editorLanguage";

const api = vi.hoisted(() => ({
  load: vi.fn(), cached: vi.fn(), colorize: vi.fn(), setTokensProvider: vi.fn(), getEncodedLanguageId: () => 7,
}));
vi.mock("./syntaxAssets", () => ({ prepareGrammar: api.load, preparedGrammar: api.cached }));
vi.mock("monaco-editor/editor/editor.api", () => ({ editor: api, languages: api }));
vi.mock("monaco-editor/languages/features/json/register", () => ({ jsonDefaults: {} }));
afterEach(cleanup);

it("deduplicates concurrent opens, ignores late completions and reuses installed providers synchronously", async () => {
  let resolve!: (grammar: object) => void;
  api.load.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const first = renderHook((id) => useEditorLanguage(id), { initialProps: "python" });
  const second = renderHook(() => useEditorLanguage("python"));
  expect(first.result.current).toBe(false);
  expect(second.result.current).toBe(false);
  expect(api.load).toHaveBeenCalledTimes(1);
  first.rerender("plaintext");
  expect(first.result.current).toBe(true);
  api.load.mockReturnValueOnce(new Promise(() => { /* This language is still downloading. */ }));
  first.rerender("javascript");
  await act(async () => resolve({}));
  expect(first.result.current).toBe(false);
  expect(second.result.current).toBe(true);
  expect(api.setTokensProvider).toHaveBeenCalledTimes(1);
  first.rerender("python");
  expect(first.result.current).toBe(true);
  expect(api.load).toHaveBeenCalledTimes(2);
});

it("waits for the lazy Monaco tokenizer when there is no TextMate grammar", async () => {
  api.load.mockResolvedValueOnce(null);
  let resolve!: () => void;
  api.colorize.mockReturnValueOnce(new Promise<void>(done => { resolve = done; }));
  const hook = renderHook(() => useEditorLanguage("custom"));
  await act(async () => {});
  expect(api.colorize).toHaveBeenCalledWith("", "custom", {});
  expect(hook.result.current).toBe(false);
  await act(async () => resolve());
  expect(hook.result.current).toBe(true);
});

it("attaches a warm grammar before the first paint without waiting for another task", () => {
  api.cached.mockReturnValueOnce({});
  const hook = renderHook(() => useEditorLanguage("c"));
  expect(hook.result.current).toBe(true);
  expect(api.setTokensProvider).toHaveBeenCalledWith("c", expect.any(Object));
});
