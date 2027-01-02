import type {
  CuratedModel,
  ModelCostTier,
  ModelUseCase,
} from "@/lib/curatedModel";
import type { ModelAccess } from "@/lib/modelAccess";

export type TranslateFn = (key: string) => string;

function fill(template: string, vars: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (_, key: string) => vars[key] ?? `{${key}}`);
}

export interface FormattedModelCost {
  label: string;
  tooltip: string;
  tier?: ModelCostTier;
}

export interface FormattedModelUseCase {
  useCase: ModelUseCase;
  badge: string;
  tip: string;
}

export interface CostFormatOptions {
  access?: ModelAccess;
  extraUsage?: boolean;
}

/** Compact USD rate per 1M tokens: `$4`, `$0.10`, `$0.075`, `$1.25`. */
export function formatTokenRate(usd: number): string {
  if (!Number.isFinite(usd) || usd < 0) return "";
  if (usd === 0) return "$0";
  if (usd >= 10) return `$${Number.isInteger(usd) ? usd : Number(usd.toFixed(2))}`;
  if (usd >= 1) return `$${Number.isInteger(usd) ? usd : usd.toFixed(2).replace(/0$/, "")}`;
  if (usd >= 0.01) {
    const fixed3 = usd.toFixed(3);
    return fixed3.endsWith("0") ? `$${usd.toFixed(2)}` : `$${fixed3}`;
  }
  return `$${Number(usd.toFixed(4))}`;
}

function hasRates(model: CuratedModel): model is CuratedModel & {
  pricing: { input_per_mtok: number; output_per_mtok: number };
} {
  const p = model.pricing;
  return (
    p != null &&
    typeof p.input_per_mtok === "number" &&
    Number.isFinite(p.input_per_mtok) &&
    typeof p.output_per_mtok === "number" &&
    Number.isFinite(p.output_per_mtok)
  );
}

/**
 * Format a model's cost honestly for display alongside its name in a chat picker.
 *
 * Respects live access overrides (`subscription` / `api` / `local`) and
 * `extraUsage` (a subscription login billed outside the included allowance).
 * Returns `null` when a metered API model's rate is unknown — never `$0`.
 */
export function formatModelCost(
  model: CuratedModel,
  opts: CostFormatOptions,
  t: TranslateFn,
): FormattedModelCost | null {
  const pricing = model.pricing;
  const billing =
    opts.access === "local"
      ? "local"
      : opts.access === "subscription"
        ? "subscription"
        : opts.access === "api"
          ? pricing?.billing === "free"
            ? "free"
            : "api"
          : pricing?.billing;

  if (!billing) return null;

  if (billing === "local") {
    return {
      label: t("agent_chat.model_cost_local"),
      tooltip: t("agent_chat.model_cost_local_tooltip"),
      tier: "free",
    };
  }

  if (billing === "free" && opts.access !== "subscription") {
    return {
      label: t("agent_chat.model_cost_free"),
      tooltip: t("agent_chat.model_cost_free_tooltip"),
      tier: "free",
    };
  }

  const rates = hasRates(model)
    ? {
        inStr: formatTokenRate(model.pricing.input_per_mtok),
        outStr: formatTokenRate(model.pricing.output_per_mtok),
      }
    : null;

  if (billing === "subscription") {
    if (opts.extraUsage) {
      return {
        label: rates
          ? fill(t("agent_chat.model_cost_extra_usage_ref"), { in: rates.inStr, out: rates.outStr })
          : t("agent_chat.model_cost_extra_usage"),
        tooltip: rates
          ? `${t("agent_chat.model_cost_extra_usage_tooltip")} (${fill(t("agent_chat.model_cost_per_mtok_tooltip"), { in: rates.inStr, out: rates.outStr })})`
          : t("agent_chat.model_cost_extra_usage_tooltip"),
        tier: pricing?.cost_tier ?? undefined,
      };
    }
    return {
      label: rates
        ? fill(t("agent_chat.model_cost_included_ref"), { in: rates.inStr, out: rates.outStr })
        : t("agent_chat.model_cost_included"),
      tooltip: rates
        ? fill(t("agent_chat.model_cost_included_ref_tooltip"), { in: rates.inStr, out: rates.outStr })
        : t("agent_chat.model_cost_included_tooltip"),
      tier: "free",
    };
  }

  // Metered API: omit honestly when rates are unknown.
  if (!rates) return null;
  if (model.pricing?.input_per_mtok === 0 && model.pricing?.output_per_mtok === 0) {
    return {
      label: t("agent_chat.model_cost_free"),
      tooltip: t("agent_chat.model_cost_free_tooltip"),
      tier: "free",
    };
  }
  return {
    label: fill(t("agent_chat.model_cost_per_mtok_short"), { in: rates.inStr, out: rates.outStr }),
    tooltip: fill(t("agent_chat.model_cost_per_mtok_tooltip"), { in: rates.inStr, out: rates.outStr }),
    tier: pricing?.cost_tier ?? undefined,
  };
}

/** Semantic tone class for a cost pill/label in the picker row. */
export function costToneClass(tier?: ModelCostTier): string {
  switch (tier) {
    case "free":
    case "low":
      return "text-success";
    case "high":
    case "premium":
      return "text-warning";
    default:
      return "text-muted-foreground";
  }
}

/** Localized short badge and quiet second-line usage tip for a model. */
export function formatModelUseCase(
  model: CuratedModel,
  t: TranslateFn,
): FormattedModelUseCase | null {
  switch (model.use_case) {
    case "thinking":
      return {
        useCase: "thinking",
        badge: t("agent_chat.model_use_thinking"),
        tip: t("agent_chat.model_use_thinking_tip"),
      };
    case "coding":
      return {
        useCase: "coding",
        badge: t("agent_chat.model_use_coding"),
        tip: t("agent_chat.model_use_coding_tip"),
      };
    case "everyday":
      return {
        useCase: "everyday",
        badge: t("agent_chat.model_use_everyday"),
        tip: t("agent_chat.model_use_everyday_tip"),
      };
    case "fast":
      return {
        useCase: "fast",
        badge: t("agent_chat.model_use_fast"),
        tip: t("agent_chat.model_use_fast_tip"),
      };
    default:
      return null;
  }
}

/** Extra searchable text (localized badge, tip, billing) for picker filtering. */
export function modelSearchExtras(
  model: CuratedModel,
  opts: CostFormatOptions,
  t: TranslateFn,
): string {
  const parts: string[] = [];
  const useCase = formatModelUseCase(model, t);
  if (useCase) {
    parts.push(useCase.useCase, useCase.badge, useCase.tip);
  }
  const cost = formatModelCost(model, opts, t);
  if (cost) {
    parts.push(cost.label);
  }
  return parts.join(" ");
}
