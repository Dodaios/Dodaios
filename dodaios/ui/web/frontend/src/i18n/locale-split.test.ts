import { afterEach, describe, expect, it } from "vitest";
import en from "./locales/en.json";
import {
  DEFERRED_LOCALE_PARTITIONS,
  classifyLocaleNamespace,
} from "./localePartitions";
import {
  isLocaleChunkLoaded,
  loadDeferredLocalePartition,
  loadLocaleChunk,
  useI18nStore,
} from "./index";

afterEach(() => {
  useI18nStore.getState().setUi("en", { push: false });
});

describe("locale catalog partitioning & active-language chunk loading", () => {
  it("keeps the startup core partition slim (< 75 KB) and partitions every namespace", () => {
    const valid = new Set<string>(["core", ...DEFERRED_LOCALE_PARTITIONS]);
    const coreObj: Record<string, unknown> = {};
    const deferredCounts: Record<string, number> = {};

    for (const [ns, value] of Object.entries(en)) {
      const partition = classifyLocaleNamespace(ns);
      expect(valid.has(partition), `unknown partition for ${ns}`).toBe(true);
      if (partition === "core") {
        coreObj[ns] = value;
      } else {
        deferredCounts[partition] = (deferredCounts[partition] ?? 0) + 1;
      }
    }

    const coreBytes = Buffer.byteLength(JSON.stringify(coreObj), "utf8");
    expect(coreBytes).toBeLessThan(75 * 1024);
    expect(Object.keys(deferredCounts).length).toBeGreaterThanOrEqual(4);
  });

  it("loads only the active language for lazy chunks instead of all five", async () => {
    useI18nStore.getState().setUi("en", { push: false });
    await loadLocaleChunk("custom_cli", "en");
    expect(isLocaleChunkLoaded("custom_cli", "en")).toBe(true);
    expect(isLocaleChunkLoaded("custom_cli", "zh")).toBe(false);
    expect(isLocaleChunkLoaded("custom_cli", "pt")).toBe(false);
  });

  it("hydrates deferred locale partitions on demand", async () => {
    await expect(loadDeferredLocalePartition("settings", "de")).resolves.toBeUndefined();
    useI18nStore.getState().setUi("de", { push: false });
    const { translate } = await import("./index");
    expect(translate("settings_view.languages_group_title")).not.toBe(
      "settings_view.languages_group_title",
    );
  });
});
