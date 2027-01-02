// One model of a provider's list, as the agent-chat catalog sends it
// (dodaios/agent_chat/catalog.py `CuratedModel.to_dict`).

/** One speed tier of a coding CLI's model ("" is always the standard speed). */
export interface ModelSpeed {
  id: string;
  label: string;
  note?: string;
  cost?: "extra" | "allowance";
}

export type ModelBilling = "api" | "subscription" | "free" | "local";
export type ModelCostTier = "free" | "low" | "medium" | "high" | "premium";
export type ModelUseCase = "thinking" | "coding" | "everyday" | "fast";

/** Presentation-only pricing metadata from the backend (AP-21). */
export interface ModelPricing {
  billing: ModelBilling;
  input_per_mtok?: number | null;
  output_per_mtok?: number | null;
  cost_tier?: ModelCostTier | null;
}

export interface CuratedModel {
  id: string;
  label: string;
  /**
   * The effort levels this model takes when narrower than the provider's
   * ladder (agy's Pro: low/high; its Claude models: none). Absent = the
   * provider ladder applies; [] = no effort pick for this model.
   */
  efforts?: string[];
  /** Per-model default effort when it differs from the provider's default. */
  default_effort?: string;
  /** A short note for the picker's hint ("retires 2026-08-31"). */
  note?: string;
  /** The model's family on a CLI that offers several vendors' models (Antigravity). */
  vendor?: string;
  /**
   * The speed tiers this model offers on the signed-in account (Claude
   * Code's fast mode, Codex's Fast / Ultrafast). Absent = no speed pick.
   */
  speeds?: ModelSpeed[];
  /** Catalog capabilities; absent/null means unknown, not unsupported. */
  cloud?: boolean;
  tools?: boolean | null;
  vision?: boolean | null;
  /** Presentation-only pricing and usage hint (AP-21). */
  pricing?: ModelPricing | null;
  use_case?: ModelUseCase | null;
}
