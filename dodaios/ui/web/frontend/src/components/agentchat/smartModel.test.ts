import { describe, expect, it, vi } from "vitest";

import de from "@/i18n/locales/de.json";
import en from "@/i18n/locales/en.json";
import es from "@/i18n/locales/es.json";
import pt from "@/i18n/locales/pt.json";
import zh from "@/i18n/locales/zh.json";

import {
  PAID_FALLBACK_BLOCKED_KIND,
  isModelFallback,
  modelFallbackText,
} from "./modelFallback";
import {
  SMART_MODEL_MODES,
  fetchSmartModel,
  isSmartModelMode,
  smartModelModeOptions,
} from "./smartModel";

describe("smartModel helpers and 5-locale parity", () => {
  it("validates smart model modes and builds localized mode options", () => {
    expect(SMART_MODEL_MODES).toEqual(["intelligent", "balanced", "fastest"]);
    expect(isSmartModelMode("intelligent")).toBe(true);
    expect(isSmartModelMode("BALANCED")).toBe(true);
    expect(isSmartModelMode("fastest")).toBe(true);
    expect(isSmartModelMode("invalid")).toBe(false);

    const options = smartModelModeOptions((key) => key);
    expect(options.map((o) => o.mode)).toEqual(["intelligent", "balanced", "fastest"]);
    expect(options[0].label).toBe("thread_turn.smart_model.intelligent");
    expect(options[0].tip).toBe("thread_turn.smart_model.intelligent_tip");
  });

  it("fetches smart model selection from the read-only endpoint", async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        provider: "openai",
        runner: "api",
        mode: "fastest",
        model: "gpt-5.4-nano",
        label: "GPT-5.4 Nano",
        reason: "Fastest low-latency model available (fast).",
        source: "curated",
        candidates_considered: 10,
      }),
    });

    const pick = await fetchSmartModel("openai", "fastest", "agent", mockFetch as unknown as typeof fetch);
    expect(pick.model).toBe("gpt-5.4-nano");
    expect(mockFetch).toHaveBeenCalledWith(
      "/api/agent-chat/smart-model?provider=openai&mode=fastest&surface=agent",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("formats paid_fallback_blocked notices and keeps all 5 locales in sync", () => {
    const notice = {
      type: "notice" as const,
      id: "n-1",
      kind: PAID_FALLBACK_BLOCKED_KIND,
      text: "Blocked",
      agentName: "",
      agentId: "",
      status: "blocked",
      tsMs: 0,
      data: { origin_runner: "claude-cli", target_provider: "claude-api" },
      resolved: "",
    };
    expect(isModelFallback(notice)).toBe(true);
    const rendered = modelFallbackText(
      notice,
      () => en.thread_turn.model_fallback.paid_blocked,
      "en",
    );
    expect(rendered).toContain("claude-cli");
    expect(rendered).toContain("claude-api");

    for (const locale of [de, en, es, pt, zh]) {
      expect(locale.thread_turn.model_fallback.paid_blocked).toBeTruthy();
      expect(locale.thread_turn.smart_model.label).toBeTruthy();
      expect(locale.thread_turn.smart_model.intelligent).toBeTruthy();
      expect(locale.thread_turn.smart_model.balanced).toBeTruthy();
      expect(locale.thread_turn.smart_model.fastest).toBeTruthy();
      expect(locale.thread_turn.smart_model.intelligent_tip).toBeTruthy();
      expect(locale.thread_turn.smart_model.balanced_tip).toBeTruthy();
      expect(locale.thread_turn.smart_model.fastest_tip).toBeTruthy();
    }
  });
});
