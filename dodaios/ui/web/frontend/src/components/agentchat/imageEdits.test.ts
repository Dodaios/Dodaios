import { beforeEach, expect, it, vi } from "vitest";
import { attachChatFiles, type ChatAttachment } from "@/lib/agentChatApi";
import { createAgentChatStore } from "@/store/agentChat";
import { editRequest, region, relativePoint, submitEdit } from "./imageEdits";

vi.mock("@/lib/agentChatApi", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/agentChatApi")>(),
  attachChatFiles: vi.fn(),
}));

beforeEach(() => vi.resetAllMocks());

it("links each comment to original pixel bounds across zoom, scrolling and reversed drags", () => {
  const first = new DOMRect(100, 40, 400, 200);
  const zoomed = new DOMRect(-200, -120, 800, 400);
  const a = region(relativePoint(first, 200, 90), relativePoint(first, 300, 140));
  const b = region(relativePoint(zoomed, 200, 80), relativePoint(zoomed, 0, -20));
  expect(b).toEqual(a);
  const c = region(relativePoint(zoomed, 400, 180), relativePoint(zoomed, 900, 600));
  const prompt = editRequest("Edit", [{ ...a, comment: " sky " }, { ...c, comment: "sea" }], 1600, 800);
  expect(JSON.parse(prompt.split("\n")[1])).toEqual({ width: 1600, height: 800, regions: [
    { id: 1, xyxy: [400, 200, 800, 400], comment: "sky" },
    { id: 2, xyxy: [1200, 600, 1600, 800], comment: "sea" },
  ] });
});

const files = ["original.png", "regions.png"].map(name => new File(["pixels"], name, { type: "image/png" }));
const attachments = files.map(({ name }) => ({ name, kind: "image", reference: "@" + name } as ChatAttachment));

function setup(surface: "agent" | "jarvis") {
  const store = createAgentChatStore(surface);
  const send = vi.fn().mockResolvedValue("sent");
  store.setState({ activeSessionId: "source", send, opening: false });
  return { target: { store, sessionId: "source" }, send, signal: new AbortController().signal };
}

it.each(["jarvis", "agent"] as const)("sends both references through the originating %s store", async surface => {
  const { target, send, signal } = setup(surface);
  vi.mocked(attachChatFiles).mockResolvedValue(attachments);
  expect(await submitEdit(target, files, "request", signal)).toBe(true);
  expect(attachChatFiles).toHaveBeenCalledWith(expect.objectContaining({ sessionId: "source", surface, files }));
  expect(send).toHaveBeenCalledWith("request", attachments);
});

it("never redirects an edit to a session opened while uploading", async () => {
  const { target, send, signal } = setup("agent");
  vi.mocked(attachChatFiles).mockImplementation(async () => {
    target.store.setState({ activeSessionId: "other" });
    return attachments;
  });
  expect(await submitEdit(target, files, "request", signal)).toBe(false);
  expect(send).not.toHaveBeenCalled();
});

it("refuses partial uploads, cancellation and models without vision", async () => {
  const { target, send, signal } = setup("jarvis");
  vi.mocked(attachChatFiles).mockResolvedValue(attachments.slice(1));
  expect(await submitEdit(target, files, "request", signal)).toBe(false);
  expect(await submitEdit(target, files, "request", AbortSignal.abort())).toBe(false);
  const { draft } = target.store.getState();
  target.store.setState({ liveModels: { [draft.provider]: [{ id: draft.model, label: "", vision: false }] } });
  expect(await submitEdit(target, files, "request", signal)).toBe(false);
  expect(attachChatFiles).toHaveBeenCalledTimes(1);
  expect(send).not.toHaveBeenCalled();
});
