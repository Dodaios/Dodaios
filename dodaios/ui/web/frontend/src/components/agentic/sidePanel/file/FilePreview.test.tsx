import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { clearFilePrefetchCaches } from "@/components/agentic/editor/filePrefetch";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { useSideFileStore } from "@/store/sideFile";
import { FileTab } from "./FileTab";

// Preserve the actual grammar and engine. Only file reads use the fake fetch below.
vi.mock("shiki/onig.wasm?init", () => import("shiki/wasm"));

const engine = vi.hoisted(() => {
  let release!: () => void;
  const ready = new Promise<void>((resolve) => { release = resolve; });
  return { ready, release, loaded: false };
});
vi.mock("./FileEditor", () => ({
  default: ({ text }: { text: string }) => {
    if (!engine.loaded) throw engine.ready;
    return <textarea defaultValue={text} />;
  },
}));

afterEach(() => {
  engine.release();
  cleanup();
  clearFilePrefetchCaches();
  vi.unstubAllGlobals();
});

it("shows selectable file contents before the editor loads and attaches only the latest file", async () => {
  useIdeThreadsStore.setState({ selection: { projectId: "p1", sessionId: "s1" } });
  useIdeChatStore.setState({ workspace: { id: "w1", name: "Repo", path: "/demo" } });
  const read = vi.fn(async (url: string) => {
    const path = new URL(url, "http://localhost").searchParams.get("path");
    return Response.json({
      workspace_id: "w1", path, text: path + "\n  content", version: "v1", size: 12,
      encoding: "utf-8", eol: "\n", binary: false, too_large: false,
    });
  });
  vi.stubGlobal("fetch", read);
  const show = (path: string) => useSideFileStore.getState().show({ path, folder: "/demo", diff: null });
  show("first.ts");
  render(<FileTab />);
  expect((await screen.findByTestId("side-file-preview")).textContent).toBe("first.ts\n  content");
  expect(screen.queryByRole("textbox")).toBeNull();
  act(() => show("second.ts"));
  expect((await screen.findByTestId("side-file-preview")).textContent).toBe("second.ts\n  content");
  await act(async () => { engine.loaded = true; engine.release(); await engine.ready; });
  expect((await screen.findByRole("textbox") as HTMLTextAreaElement).value).toBe("second.ts\n  content");
  expect(screen.queryByTestId("side-file-preview")).toBeNull();
  expect(read).toHaveBeenCalledTimes(2);
});
