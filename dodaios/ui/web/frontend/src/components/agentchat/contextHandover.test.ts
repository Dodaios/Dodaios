import { describe, expect, it } from "vitest";
import type { AgentChatSession } from "@/lib/agentChatApi";
import type { ProviderOption } from "@/store/agentChat";
import { EMPTY_TIMELINE, reduceEvent, type NoticeItem, type Timeline, type TurnItem } from "./reduce";
import {
  CONTEXT_HANDOVER_KIND,
  contextHandoverText,
  isContextHandover,
  pendingHandover,
} from "./contextHandover";

const PROVIDERS = [
  {
    id: "claude-api",
    label: "Anthropic Claude",
    agent: "claude",
    runner: "claude-cli",
    connected: true,
    curated_models: [{ id: "claude-fable-5-2", label: "Claude Fable 5.2" }],
  },
  {
    id: "antigravity",
    label: "Antigravity",
    agent: "antigravity",
    runner: "agy-cli",
    connected: true,
    curated_models: [{ id: "gemini-4-neon", label: "Gemini 4 Neon" }],
  },
  {
    id: "deepseek-harness",
    label: "DeepSeek Harness",
    agent: "deepseek-harness",
    runner: "dsh-cli",
    connected: true,
    curated_models: [],
  },
] as unknown as ProviderOption[];

const t = (key: string) =>
  ({
    "thread_turn.context_handover.switched": "Context handed over · {from} → {to}",
    "thread_turn.context_handover.fresh": "Fresh context handover · {to}",
    "thread_turn.context_handover.resume_lost": "Previous session unavailable · context handed over to {to}",
    "thread_turn.context_handover.turn_one": "1 turn",
    "thread_turn.context_handover.turns_many": "{count} turns",
    "thread_turn.context_handover.turns_partial": "{included} of {total} turns",
    "thread_turn.context_handover.tokens": "~{tokens} tokens",
  }[key] ?? key);

function makeNotice(data: Record<string, unknown>, text = "fallback"): NoticeItem {
  return {
    type: "notice",
    id: "n-1",
    kind: CONTEXT_HANDOVER_KIND,
    text,
    agentName: "",
    agentId: "",
    status: "",
    tsMs: 1000,
    data,
    resolved: "",
  };
}

function makeTurn(provider: string, model: string, status: TurnItem["status"] = "done"): TurnItem {
  return {
    type: "turn",
    id: "t1",
    provider,
    model,
    effort: "",
    runner: "claude-cli",
    status,
    blocks: [],
    startedMs: 1000,
    durationMs: 500,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
  };
}

function makeSession(extra: Partial<AgentChatSession> = {}): AgentChatSession {
  return {
    session_id: "s1",
    title: "Auth",
    provider: "antigravity",
    model: "gemini-4-neon",
    effort: "high",
    cwd: "/repo",
    permission_mode: "default",
    surface: "agent",
    vendor_session: "",
    created_ms: 1,
    updated_ms: 2,
    message_count: 1,
    preview: "",
    running: false,
    ...extra,
  };
}

describe("contextHandover helpers", () => {
  it("formats switched, fresh, partial, and resume-lost handover notices", () => {
    const switched = makeNotice({
      reason: "provider_switch",
      from_label: "Claude Fable 5.2",
      to_label: "Gemini 4 Neon",
      turns_included: 4,
      turns_total: 4,
      omitted_turns: 0,
      estimated_tokens: 3400,
    });
    expect(isContextHandover(switched)).toBe(true);
    expect(contextHandoverText(switched, t, "en-US")).toBe(
      "Context handed over · Claude Fable 5.2 → Gemini 4 Neon · 4 turns · ~3.4k tokens",
    );

    const partial = makeNotice({
      reason: "fresh_session",
      from_label: "Gemini 4 Neon",
      to_label: "Gemini 4 Neon",
      turns_included: 5,
      turns_total: 12,
      omitted_turns: 7,
      estimated_tokens: 15200,
    });
    expect(contextHandoverText(partial, t, "en-US")).toBe(
      "Fresh context handover · Gemini 4 Neon · 5 of 12 turns · ~15k tokens",
    );

    const lost = makeNotice({
      reason: "resume_lost",
      to_label: "Gemini 4 Neon",
      turns_included: 1,
      turns_total: 1,
      omitted_turns: 0,
      estimated_tokens: 420,
    });
    expect(contextHandoverText(lost, t, "en-US")).toBe(
      "Previous session unavailable · context handed over to Gemini 4 Neon · 1 turn · ~420 tokens",
    );
  });

  it("never arms Continue for an independent fork, even across providers", () => {
    const fork = makeSession({ forked_from: "parent", vendor_session: "" });
    for (const provider of [fork.provider, "claude-api"]) {
      const timeline = { ...EMPTY_TIMELINE, items: [makeTurn(provider, "")] };
      expect(pendingHandover(fork, timeline, PROVIDERS, {})).toBeNull();
      expect(pendingHandover({ ...fork, cleared_seq: 10 }, timeline, PROVIDERS, {})).toBeTruthy();
    }
  });

  it("detects armed cross-provider and fresh-session handovers accurately", () => {
    const timeline: Timeline = {
      ...EMPTY_TIMELINE,
      items: [makeTurn("claude-api", "claude-fable-5-2")],
    };
    const cross = pendingHandover(makeSession(), timeline, PROVIDERS, {});
    expect(cross).toEqual(
      expect.objectContaining({
        kind: "provider_switch",
        fromLabel: "Claude Fable 5.2",
        toLabel: "Gemini 4 Neon",
        turns: 1,
      }),
    );

    // Same provider with cleared vendor_session -> fresh session handover.
    const fresh = pendingHandover(
      makeSession({ provider: "claude-api", model: "claude-fable-5-2", vendor_session: "" }),
      timeline,
      PROVIDERS,
      {},
    );
    expect(fresh?.kind).toBe("fresh_session");

    // Same provider with live vendor_session -> no handover pending.
    expect(
      pendingHandover(
        makeSession({ provider: "claude-api", model: "claude-fable-5-2", vendor_session: "conv-1" }),
        timeline,
        PROVIDERS,
        {},
      ),
    ).toBeNull();

    // Stateless runner on same provider -> no handover banner noise.
    const dshTimeline: Timeline = {
      ...EMPTY_TIMELINE,
      items: [makeTurn("deepseek-harness", "")],
    };
    expect(
      pendingHandover(
        makeSession({ provider: "deepseek-harness", model: "", vendor_session: "" }),
        dshTimeline,
        PROVIDERS,
        {},
      ),
    ).toBeNull();

    // Running turn -> no handover banner.
    expect(pendingHandover(makeSession({ running: true }), timeline, PROVIDERS, {})).toBeNull();
  });

  it("clears stale context window readings on provider switch or context_handover notice", () => {
    let tl: Timeline = {
      ...EMPTY_TIMELINE,
      context: { used: 80_000, window: 200_000, model: "claude-fable-5-2" },
    };
    tl = reduceEvent(tl, {
      seq: 2,
      ts_ms: 2000,
      kind: "session_updated",
      payload: { provider: "antigravity", model: "gemini-4-neon", vendor_session: "" },
    });
    expect(tl.context).toBeUndefined();

    tl = { ...tl, context: { used: 12_000, window: 200_000, model: "claude-fable-5-2" } };
    tl = reduceEvent(tl, {
      seq: 3,
      ts_ms: 3000,
      kind: "notice",
      payload: { kind: CONTEXT_HANDOVER_KIND, to_label: "Gemini 4 Neon", text: "handed over" },
    });
    expect(tl.context).toBeUndefined();
    expect(tl.items.some((item) => item.type === "notice" && item.kind === CONTEXT_HANDOVER_KIND)).toBe(true);
  });
});
