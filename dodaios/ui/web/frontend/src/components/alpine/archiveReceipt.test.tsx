import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DiscoveredAgent } from "@/components/agentic/threads/subagents";
import { AgentChatApiError, type AgentChatEvent, type AgentChatSession } from "@/lib/agentChatApi";
import { addDiscovered } from "./discovery";
import { foldSession } from "./evidence";
import { resolveReceipt } from "./archiveReceipt";
import { ReceiptViewer } from "./ReceiptViewer";
import { worldWorkpieces } from "./workpieceSelection";

const api = vi.hoisted(() => ({ projects: vi.fn(), list: vi.fn(), detail: vi.fn(), children: vi.fn() }));
vi.mock("@/lib/agenticIdeApi", async original => ({ ...await original<object>(), fetchIdeProjects: api.projects }));
vi.mock("@/lib/agentChatApi", async original => ({
  ...await original<object>(), fetchAgentChatSessions: api.list, fetchAgentChatSession: api.detail,
}));
vi.mock("@/components/agentic/threads/subagents", async original => ({
  ...await original<object>(), fetchDiscoveredAgents: api.children,
}));
const session: AgentChatSession = {
  session_id: "old", title: "Optics", cwd: "/projects/optics", provider: "local", model: "test",
  effort: "", permission_mode: "", vendor_session: "parent", created_ms: 10, updated_ms: 900,
  message_count: 2, preview: "", outcome: "done", running: false, surface: "agent",
};
function event(seq: number, kind: string, payload: Record<string, unknown> = {}): AgentChatEvent {
  return { seq, kind, ts_ms: seq * 100, payload: { turn_id: "one", ...payload } };
}
const history = [
  event(1, "turn_started"), event(2, "assistant_text", { text: "Original calibration" }),
  event(3, "turn_finished", { status: "done" }), event(4, "turn_started", { turn_id: "two" }),
  event(5, "assistant_text", { turn_id: "two", text: "A later calibration" }), event(6, "turn_finished", { turn_id: "two", status: "done" }),
];
const original = foldSession("optics", session, history).outputs[0];
const receipt = { projectId: "optics", sessionId: session.session_id, outputId: original.id, kind: original.kind, commissioned: true };
const signal = () => new AbortController().signal;
const catalog = [
  { id: "optics", path: "/projects/optics", archived: false },
  { id: "motors", path: "/projects/motors", archived: false },
];
afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  api.projects.mockResolvedValue({ projects: catalog });
  api.list.mockResolvedValue(Array.from({ length: 1000 }, (_, i) => ({ ...session, session_id: "recent-" + i })));
  api.detail.mockResolvedValue({ session, events: history });
  api.children.mockResolvedValue([]);
});

describe("archived workpiece receipts", () => {
  it("keeps the commissioned slot outside the recent window and opens its exact historical version on demand", async () => {
    const recent = Array.from({ length: 5 }, (_, i) => ({ ...original, id: "recent-" + i, sessionId: "recent-" + i }));
    const pieces = worldWorkpieces(recent, { ...receipt, readable: true }, o => o.name, "Original workpiece");
    expect(pieces).toHaveLength(4);
    expect(pieces[3]).toMatchObject({ id: original.id, kind: original.kind, label: "Original workpiece" });
    expect(api.detail).not.toHaveBeenCalled();
    const result = await resolveReceipt(receipt, signal());
    expect(result).toEqual({ status: "available", output: original });
    expect(api.list).not.toHaveBeenCalled();
    expect(api.detail.mock.calls.every(([id]) => id === session.session_id)).toBe(true);
    expect(api.children).not.toHaveBeenCalled();
  });

  it("refuses a reassigned session, mismatched source ID, inaccessible project and an unrelated surface", async () => {
    for (const patch of [{ cwd: "/projects/motors" }, { session_id: "another" }, { surface: "society" }]) {
      api.detail.mockResolvedValue({ session: { ...session, ...patch }, events: history });
      expect(await resolveReceipt(receipt, signal())).toEqual({ status: "unavailable" });
    }
    api.projects.mockResolvedValue({ projects: [{ ...catalog[0], archived: true }] });
    api.detail.mockClear();
    expect(await resolveReceipt(receipt, signal())).toEqual({ status: "unavailable" });
    expect(api.detail).not.toHaveBeenCalled();
  });

  it("preserves nested child identity and rejects an old child after a parent clear or reparenting", async () => {
    const child: DiscoveredAgent = { thread_id: "child", parent_thread_id: "parent", nickname: "Editor", role: "Editor", path: "",
      started_ms: 200, updated_ms: 300, status: "done", summary: "First result", events: [] };
    const nested = { ...child, thread_id: "nested", parent_thread_id: "child", summary: "Exact nested result" };
    api.children.mockResolvedValue([nested, child]);
    const output = addDiscovered("optics", session, history, [nested, child], 0).outputs.find(o => o.body === nested.summary)!;
    const ref = { ...receipt, outputId: output.id, kind: output.kind };
    expect(await resolveReceipt(ref, signal())).toEqual({ status: "available", output });
    api.children.mockResolvedValue([{ ...nested, parent_thread_id: "outsider" }, child]);
    expect(await resolveReceipt(ref, signal())).toEqual({ status: "unavailable" });
    api.children.mockResolvedValue([nested, child]);
    api.detail.mockResolvedValue({ session: { ...session, cleared_seq: 7 }, events: [...history, event(7, "conversation_cleared")] });
    expect(await resolveReceipt(ref, signal())).toEqual({ status: "unavailable" });
    expect(await resolveReceipt(receipt, signal())).toEqual({ status: "unavailable" });
  });

  it("discards a result cleared while it was being read", async () => {
    api.detail.mockResolvedValueOnce({ session, events: history }).mockResolvedValueOnce({
      session: { ...session, cleared_seq: 7 }, events: [event(7, "conversation_cleared")],
    });
    expect(await resolveReceipt(receipt, signal())).toEqual({ status: "unavailable" });
  });

  it("rechecks on reopen, reports revocation and offline errors, and never redisplays a cached body", async () => {
    const show = () => render(<ReceiptViewer receipt={receipt} say={key => key} onClose={() => undefined} />);
    const first = show();
    expect(await screen.findByText("Original calibration", { selector: "pre" })).toBeTruthy();
    first.unmount();
    for (const error of [new AgentChatApiError("denied", 403), new AgentChatApiError("gone", 404), new TypeError("disconnected")]) {
      api.detail.mockRejectedValue(error);
      const dialog = show();
      expect(await screen.findByText(error instanceof TypeError ? "alpine.offline" : "alpine.receipt_unavailable")).toBeTruthy();
      expect(screen.queryByText("Original calibration")).toBeNull();
      dialog.unmount();
    }
  });
});
