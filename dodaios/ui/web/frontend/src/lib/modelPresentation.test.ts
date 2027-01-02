import { describe, expect, it } from "vitest";
import en from "@/i18n/locales/en.json";
import pt from "@/i18n/locales/pt.json";
import type { CuratedModel } from "@/lib/curatedModel";
import {
  formatModelCost,
  formatModelUseCase,
  formatTokenRate,
  modelSearchExtras,
} from "./modelPresentation";

function makeT(dict: Record<string, unknown>) {
  return (key: string): string => {
    const parts = key.split(".");
    let cur: unknown = dict;
    for (const part of parts) {
      if (cur && typeof cur === "object" && part in (cur as Record<string, unknown>)) {
        cur = (cur as Record<string, unknown>)[part];
      } else {
        return key;
      }
    }
    return typeof cur === "string" ? cur : key;
  };
}

const tEn = makeT(en);
const tPt = makeT(pt);

describe("formatTokenRate", () => {
  it("formats compact USD rates cleanly", () => {
    expect(formatTokenRate(4)).toBe("$4");
    expect(formatTokenRate(20)).toBe("$20");
    expect(formatTokenRate(1.25)).toBe("$1.25");
    expect(formatTokenRate(0.1)).toBe("$0.10");
    expect(formatTokenRate(0.075)).toBe("$0.075");
    expect(formatTokenRate(0)).toBe("$0");
  });
});

describe("formatModelCost", () => {
  it("formats metered API per-1M rates with tooltip", () => {
    const model: CuratedModel = {
      id: "claude-opus-5-5",
      label: "Claude Opus 5.5",
      pricing: { billing: "api", input_per_mtok: 4, output_per_mtok: 20, cost_tier: "high" },
    };
    const formatted = formatModelCost(model, { access: "api" }, tEn);
    expect(formatted).toEqual({
      label: "$4 / $20",
      tooltip: "$4 in · $20 out per 1M tokens",
      tier: "high",
    });
  });

  it("shows Included with inline reference rate on subscription seats", () => {
    const model: CuratedModel = {
      id: "claude-sonnet-5-5",
      label: "Claude Sonnet 5.5",
      pricing: { billing: "subscription", input_per_mtok: 2, output_per_mtok: 10, cost_tier: "medium" },
    };
    expect(formatModelCost(model, { access: "subscription" }, tEn)).toEqual({
      label: "Included · $2/$10",
      tooltip: "Included in your subscription (API ref: $2 in · $10 out per 1M tokens)",
      tier: "free",
    });
    expect(formatModelCost(model, { access: "subscription" }, tPt)?.label).toBe("Incluído · $2/$10");
    // Toggling the same model to API key switches to metered pricing.
    expect(formatModelCost(model, { access: "api" }, tEn)?.label).toBe("$2 / $10");
  });

  it("shows plain Included when a subscription model has no API reference rate", () => {
    const model: CuratedModel = {
      id: "new-sub-model",
      label: "New Sub Model",
      pricing: { billing: "subscription" },
    };
    expect(formatModelCost(model, { access: "subscription" }, tEn)).toEqual({
      label: "Included",
      tooltip: "Included in your subscription",
      tier: "free",
    });
  });

  it("shows extra usage honestly when billed outside a subscription plan", () => {
    const model: CuratedModel = {
      id: "claude-opus-5-5",
      label: "Claude Opus 5.5",
      pricing: { billing: "subscription", input_per_mtok: 4, output_per_mtok: 20, cost_tier: "high" },
    };
    const formatted = formatModelCost(model, { access: "subscription", extraUsage: true }, tEn);
    expect(formatted?.label).toBe("Extra · $4/$20");
    expect(formatted?.tier).toBe("high");
  });

  it("shows Local and Free honestly and omits unknown API pricing", () => {
    expect(formatModelCost({ id: "llama3", label: "Llama 3", pricing: { billing: "local", cost_tier: "free" } }, { access: "local" }, tEn)?.label).toBe("Local");
    expect(formatModelCost({ id: "x:free", label: "X", pricing: { billing: "free", input_per_mtok: 0, output_per_mtok: 0, cost_tier: "free" } }, { access: "api" }, tPt)?.label).toBe("Grátis");
    expect(formatModelCost({ id: "mystery", label: "Mystery" }, { access: "api" }, tEn)).toBeNull();
  });
});

describe("formatModelUseCase & modelSearchExtras", () => {
  it("returns localized badge, tip, and searchable text", () => {
    const model: CuratedModel = {
      id: "claude-opus-5-5",
      label: "Claude Opus 5.5",
      use_case: "thinking",
      pricing: { billing: "api", input_per_mtok: 4, output_per_mtok: 20, cost_tier: "high" },
    };
    expect(formatModelUseCase(model, tPt)).toEqual({
      useCase: "thinking",
      badge: "Pensar",
      tip: "Raciocínio profundo, arquitetura e planejamento",
    });
    const extras = modelSearchExtras(model, { access: "api" }, tPt);
    expect(extras).toContain("Pensar");
    expect(extras).toContain("Raciocínio profundo");
    expect(extras).toContain("$4 / $20");
    expect(formatModelUseCase({ id: "custom", label: "Custom" }, tEn)).toBeNull();
  });
});
