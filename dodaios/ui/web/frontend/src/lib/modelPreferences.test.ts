import { beforeEach, describe, expect, it } from "vitest";

import { brainValue } from "@/components/agentchat/brainValue";
import type { AgentChatCatalog } from "@/lib/agentChatApi";
import type { CuratedModel } from "@/lib/curatedModel";
import { applyOrder, moveBeside, noteCatalogModels, noteOfferedModels, reorderShown } from "./modelPreferences";

describe("model order", () => {
  it("keeps the person's order and the ranking when they never changed it", () => {
    expect(applyOrder(["carbon", "neon", "opus"], undefined)).toEqual(["carbon", "neon", "opus"]);
    expect(applyOrder(["carbon", "neon", "opus"], ["opus", "carbon", "neon"])).toEqual(["opus", "carbon", "neon"]);
  });

  it("puts a new model beside its ranked neighbour, not at the end", () => {
    // A new top model comes first; one released behind Neon goes behind Neon.
    expect(applyOrder(["xenon", "carbon", "neon", "krypton", "opus"], ["opus", "neon", "carbon"]))
      .toEqual(["xenon", "opus", "neon", "krypton", "carbon"]);
  });

  it("forgets a model that is no longer offered", () => {
    expect(applyOrder(["neon", "opus"], ["gone", "opus", "neon"])).toEqual(["opus", "neon"]);
  });

  it("drops a model before or after another", () => {
    expect(moveBeside(["a", "b", "c"], "c", "a", "before")).toEqual(["c", "a", "b"]);
    expect(moveBeside(["a", "b", "c"], "a", "b", "after")).toEqual(["b", "a", "c"]);
    expect(moveBeside(["a", "b", "c"], "a", "a", "after")).toEqual(["a", "b", "c"]);
    expect(moveBeside(["a", "b"], "elsewhere", "a", "before")).toEqual(["a", "b"]);
  });

  it("moves starred models among themselves and leaves the filtered ones in place", () => {
    expect(reorderShown(["a", "b", "c", "d"], ["d", "b"])).toEqual(["a", "d", "c", "b"]);
    expect(reorderShown(["a", "b"], ["b", "unknown", "a"])).toEqual(["b", "a"]);
  });
});

describe("stars for new models", () => {
  const STARS = "jarvis.chat.favoriteModels";
  const model = (id: string, label: string, vendor?: string): CuratedModel => ({ id, label, vendor });
  const OPUS_55 = model("claude-opus-5-5", "Claude Opus 5.5");
  const OPUS_56 = model("claude-opus-5-6", "Claude Opus 5.6");
  const HAIKU = model("claude-haiku-5-5", "Claude Haiku 5.5");
  const setStars = (...values: string[]) => window.localStorage.setItem(STARS, JSON.stringify(values));
  const stars = () => JSON.parse(window.localStorage.getItem(STARS) ?? "[]") as string[];
  const claude = (id: string) => brainValue("claude-api", id);

  beforeEach(() => window.localStorage.clear());

  it("stars a release, but nothing on the first list it sees", () => {
    setStars(claude(OPUS_55.id));
    noteOfferedModels("claude-api", "claude-cli", [OPUS_55, HAIKU]);
    expect(stars()).toEqual([claude(OPUS_55.id)]);
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56, OPUS_55, HAIKU]);
    expect(stars()).toEqual([claude(OPUS_55.id), claude(OPUS_56.id)]);
  });

  it("does not star a model again after the person took the star off", () => {
    setStars(claude(OPUS_55.id));
    noteOfferedModels("claude-api", "claude-cli", [OPUS_55]);
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56, OPUS_55]);
    setStars(claude(OPUS_55.id));
    // Gone for one read, then back; and later on the provider's other list.
    noteOfferedModels("claude-api", "claude-cli", [OPUS_55]);
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56, OPUS_55]);
    noteOfferedModels("claude-api", "live", [OPUS_55]);
    noteOfferedModels("claude-api", "live", [OPUS_56, OPUS_55]);
    expect(stars()).toEqual([claude(OPUS_55.id)]);
  });

  it("leaves a provider without stars alone", () => {
    setStars(brainValue("codex", "gpt-6.2-sol"));
    noteOfferedModels("claude-api", "claude-cli", [OPUS_55]);
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56, OPUS_55]);
    expect(stars()).toEqual([brainValue("codex", "gpt-6.2-sol")]);
  });

  it("gives no star to an earlier version that joins the list", () => {
    setStars(claude(OPUS_56.id));
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56]);
    noteOfferedModels("claude-api", "claude-cli", [OPUS_56, OPUS_55]);
    expect(stars()).toEqual([claude(OPUS_56.id)]);
  });

  it("stars only starred makers' models where a provider lists several", () => {
    const opus = model("anthropic/claude-opus-5.5", "Claude Opus 5.5");
    const llama = model("meta/llama-5", "Llama 5");
    setStars(brainValue("openrouter", opus.id), brainValue("antigravity", "gemini-4-neon"));
    noteOfferedModels("openrouter", "live", [opus, llama]);
    noteOfferedModels("openrouter", "live", [opus, llama, model("anthropic/claude-opus-5.6", "Claude Opus 5.6"), model("meta/llama-6", "Llama 6")]);
    const neon = model("gemini-4-neon", "Gemini 4 Neon", "gemini");
    noteOfferedModels("antigravity", "agy-cli", [neon]);
    noteOfferedModels("antigravity", "agy-cli", [neon, model("gemini-4-carbon", "Gemini 4 Carbon", "gemini"), model("claude-opus-5-6", "Claude Opus 5.6", "claude")]);
    expect(stars().slice(2)).toEqual([brainValue("openrouter", "anthropic/claude-opus-5.6"), brainValue("antigravity", "gemini-4-carbon")]);
  });

  it("takes no baseline from a shipped list that stands in for a CLI's own", () => {
    const catalog = (models: CuratedModel[], rest: object = {}, loading = false) => ({
      models_loading: loading,
      providers: [{ id: "claude-api", runner: "claude-cli", models_source: "curated", cli_installed: true, curated_models: models, ...rest }],
    }) as unknown as AgentChatCatalog;
    setStars(claude(OPUS_55.id));
    noteCatalogModels(catalog([HAIKU], {}, true));
    noteCatalogModels(catalog([HAIKU], { cli_installed: false }));
    noteCatalogModels(catalog([HAIKU], { models_source: "live" }));
    noteCatalogModels(catalog([OPUS_55, HAIKU]));
    expect(stars()).toEqual([claude(OPUS_55.id)]);
    noteCatalogModels(catalog([OPUS_56, OPUS_55, HAIKU]));
    expect(stars()).toEqual([claude(OPUS_55.id), claude(OPUS_56.id)]);
  });
});
