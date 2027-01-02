import { afterEach, expect, it, vi } from "vitest";

import type { AgentChatSession } from "@/lib/agentChatApi";
import { createAgentChatStore, planReturnMode } from "@/store/agentChat";
import { offeredMode } from "@/store/agentChatDraft";

const modes = ["ask", "accept-edits", "plan", "bypass"];
const row = (id: string) => ({
  id, label: id, connected: true, curated_models: [], default_model: "", effort_levels: [], default_effort: "",
  permission_modes: modes.map((mode) => ({ id: mode, label: mode, description: "" })),
  default_permission_mode: "bypass",
});

afterEach(() => vi.unstubAllGlobals());

it.each(["ask", "plan"])("keeps %s when the person picks another provider in an open chat", async (mode) => {
  const open = {
    session_id: "lead", title: "", provider: "claude-api", model: "", effort: "", cwd: "/w", permission_mode: mode,
    surface: "jarvis", vendor_session: null, created_ms: 1, updated_ms: 2, message_count: 1, preview: "",
  } as unknown as AgentChatSession;
  const patches: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "PATCH") patches.push(JSON.parse(String(init.body)));
    return new Response(JSON.stringify(open), { status: 200 });
  }));
  const store = createAgentChatStore("jarvis", "stance");
  store.setState({
    catalog: { providers: [row("claude-api"), row("openai")], default_cwd: "/w", shell: "" } as never,
    activeSessionId: "lead", activeSession: open, sessions: [open],
    draft: { ...store.getState().draft, provider: "claude-api", permissionMode: mode, buildMode: "ask" },
  });
  await store.getState().setDraft({ provider: "openai" });
  expect(patches).toHaveLength(1);
  expect(patches[0].permission_mode ?? mode).toBe(mode);
});

it("knows a mode nobody picks only for the thread that stands in it", () => {
  const provider = { ...row("codex"), other_modes: [{ id: "sandbox-only", label: "Sandbox only", description: "" }] } as never;
  // An approved plan goes on in it; a new thread of the person's never starts in it.
  expect(planReturnMode({ buildMode: "sandbox-only" }, provider)).toBe("sandbox-only");
  expect(offeredMode("sandbox-only", provider)).toBe("bypass");
  expect(offeredMode("ask", provider)).toBe("ask");
});
