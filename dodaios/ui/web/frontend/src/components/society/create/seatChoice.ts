/**
 * What the "New agent" dialog offers under "Model": a provider, the way the
 * agent pays for it (subscription, API key or a local model) and a model.
 *
 * The seats come from the same join the chat's model picker uses
 * (`modelSeats`). Seats of one brand are folded into one provider with one "access" choice each:
 * OpenAI's ChatGPT subscription (`openai-codex`) and its API key (`openai`)
 * are two rows in the catalog but one provider to a person. Claude is ONE
 * row that can pay both ways; the backend says which ways work right now
 * (`/api/society/model-access`) and the choice is stored as a reserved
 * `account_id` (`dodaios/agent_chat/catalog.py` → `ACCESS_ACCOUNTS`).
 *
 * Only what is connected on this machine is listed (maintainer, 2026-09-02):
 * an access that does not work is not shown, never greyed out.
 *
 * Pure: no fetch, no store, so it is unit-tested with plain rows.
 */
import type { CuratedModel } from "@/lib/agentChatApi";
import { rankModels } from "@/lib/modelRanking";
import { modelAccessFamily } from "@/lib/modelAccess";
import { apiModels } from "../chat/modelChoices";
import type { BrainKind, BrainSeat } from "./brainPicker";

/** Mirrors `API_KEY_ACCOUNT` in `dodaios/agent_chat/catalog.py`. */
export const API_KEY_ACCOUNT = "api-key";
/** Mirrors `SUBSCRIPTION_ACCOUNT` in `dodaios/agent_chat/catalog.py`. */
export const SUBSCRIPTION_ACCOUNT = "subscription";

export interface AccessOption {
  kind: BrainKind;
  /** The catalog row the agent is created on, with the models it offers. */
  seat: BrainSeat;
  /** The `account_id` this access is stored as: a reserved value on a dual
   *  row, else "" (the CLI's active login, or no login at all). */
  accountId: string;
}

export interface ProviderChoice {
  id: string;
  label: string;
  /** The provider id whose logo stands for this brand. */
  logo: string;
  /** A coding CLI's own mark (`AgentMark`) when the brand is that CLI. */
  mark?: string;
  logoUrl?: string;
  /** Subscription first, then API key, then local. */
  options: AccessOption[];
}

const KIND_ORDER: Record<BrainKind, number> = { subscription: 0, api: 1, local: 2 };

/** A brand's own name and logo where its rows name a product instead. */
const BRANDS: Record<string, { label: string; logo: string }> = {
  claude: { label: "Anthropic Claude", logo: "claude-api" },
  openai: { label: "OpenAI", logo: "openai" },
  xai: { label: "xAI Grok", logo: "grok" },
  gemini: { label: "Google Gemini", logo: "gemini" },
};

function brandOf(seat: BrainSeat): string {
  const family = seat.provider.family || seat.provider.id;
  return modelAccessFamily(family);
}

function optionsFor(seat: BrainSeat, ways: readonly string[] | undefined): AccessOption[] {
  if (!ways) return [{ kind: seat.kind, seat, accountId: "" }];
  // A dual row: the backend named the ways that work right now.
  const viaKey: BrainSeat = {
    ...seat,
    kind: "api",
    accounts: [],
    provider: { ...seat.provider, curated_models: apiModels(seat.provider.curated_models) },
  };
  const options: AccessOption[] = [];
  // The subscription is the vendor CLI, which must be installed.
  if (ways.includes("subscription") && seat.provider.cli_installed !== false) {
    options.push({ kind: "subscription", seat: { ...seat, kind: "subscription" }, accountId: SUBSCRIPTION_ACCOUNT });
  }
  if (ways.includes("api")) options.push({ kind: "api", seat: viaKey, accountId: API_KEY_ACCOUNT });
  return options;
}

/**
 * What an access costs on top of what is already paid for: 0 a plan (a
 * subscription billed to the plan), 1 a model on this machine, 2 an API key,
 * billed per use. A fresh agent never starts on a 2 while a 0 or a 1 is
 * connected.
 */
export function costRank(option: AccessOption): number {
  if (option.kind === "subscription") return 0;
  if (option.kind === "local") return 1;
  return 2;
}

/** True when this access bills every use: the dialog then says so in plain sight. */
export function billedPerUse(option: AccessOption | null): boolean {
  return Boolean(option && costRank(option) === 2);
}

/** The access to use: ``kind`` when it is offered, else the cheapest. */
export function pickableOption(choice: ProviderChoice | null, kind = ""): AccessOption | null {
  const open = choice?.options ?? [];
  const asked = open.find((option) => option.kind === kind);
  if (asked) return asked;
  return open.reduce<AccessOption | null>((best, option) => (!best || costRank(option) < costRank(best) ? option : best), null);
}

/**
 * The providers to offer, cheapest access first: a provider with a plan
 * already paid for comes before a local model, and both before an API key
 * billed per use, then by name. The first entry is what a fresh agent starts on.
 */
export function providerChoices(
  seats: BrainSeat[],
  access: Record<string, readonly string[]> = {},
): ProviderChoice[] {
  const byBrand = new Map<string, ProviderChoice>();
  for (const seat of seats) {
    const id = brandOf(seat);
    let choice = byBrand.get(id);
    if (!choice) {
      const brand = BRANDS[id];
      choice = {
        id,
        label: brand?.label ?? seat.provider.label,
        logo: brand?.logo ?? seat.provider.id,
        mark: brand ? undefined : seat.provider.agentMark || undefined,
        logoUrl: brand ? undefined : seat.provider.logoUrl,
        options: [],
      };
      byBrand.set(id, choice);
    }
    for (const option of optionsFor(seat, access[seat.provider.id])) {
      // One row per way of paying: the first seat of a kind wins.
      if (!choice.options.some((known) => known.kind === option.kind)) choice.options.push(option);
    }
  }
  const best = (choice: ProviderChoice) => Math.min(...choice.options.map(costRank));
  return [...byBrand.values()]
    .filter((choice) => choice.options.length > 0)
    .map((choice) => ({ ...choice, options: [...choice.options].sort((a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind]) }))
    .sort((a, b) => best(a) - best(b) || a.label.localeCompare(b.label));
}

/** The models an access offers, newest of each line first. */
export function accessModels(option: AccessOption | null): CuratedModel[] {
  if (!option) return [];
  const models = option.seat.provider.curated_models;
  // Local tags contain parameter sizes, context sizes and user hashes, which
  // are not comparable release versions. Preserve the server's catalog order.
  if (option.kind === "local") return models;
  const ranked = rankModels(models);
  return [...ranked.current, ...ranked.older];
}

/** The model a fresh agent starts on: the row's own default when it lists it, else the first. */
export function defaultModel(option: AccessOption | null): string {
  const models = accessModels(option);
  const preferred = option?.seat.provider.default_model ?? "";
  if (models.some((model) => model.id === preferred)) return preferred;
  return models[0]?.id ?? "";
}
