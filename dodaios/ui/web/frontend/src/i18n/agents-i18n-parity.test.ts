/**
 * Parity and hygiene guard for the lazy `agents` locale chunk across all 5
 * shipped UI languages (en, de, es, pt, zh).
 */
import { afterEach, describe, expect, it } from "vitest";
import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";
import chunkEn from "./locales/agents/en.json";
import chunkDe from "./locales/agents/de.json";
import chunkEs from "./locales/agents/es.json";
import chunkPt from "./locales/agents/pt.json";
import chunkZh from "./locales/agents/zh.json";
import { isLocaleChunkLoaded, loadLocaleChunk, useI18nStore } from "./index";

type Tree = Record<string, unknown>;

function leaves(tree: unknown, prefix = ""): Map<string, string> {
  const out = new Map<string, string>();
  if (!tree || typeof tree !== "object") return out;
  for (const [key, value] of Object.entries(tree as Tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      for (const [k, v] of leaves(value, path)) out.set(k, v);
    } else {
      out.set(path, String(value));
    }
  }
  return out;
}

const PLACEHOLDER = /\{\w+\}/g;
const placeholders = (text: string) => [...new Set(text.match(PLACEHOLDER) ?? [])].sort();

const LANGS: [string, Tree, Tree][] = [
  ["en", en as Tree, chunkEn as Tree],
  ["de", de as Tree, chunkDe as Tree],
  ["es", es as Tree, chunkEs as Tree],
  ["pt", pt as Tree, chunkPt as Tree],
  ["zh", zh as Tree, chunkZh as Tree],
];

afterEach(() => {
  useI18nStore.getState().setUi("en", { push: false });
});

describe("agents lazy locale chunk", () => {
  const source = leaves(chunkEn);

  for (const [lang, main, chunk] of LANGS) {
    it(`${lang}: carries every English key, matching placeholders, and non-empty strings`, () => {
      const target = leaves(chunk);
      expect([...target.keys()].sort()).toEqual([...source.keys()].sort());
      for (const [key, enText] of source) {
        const val = target.get(key) ?? "";
        expect(val.trim(), `${lang}:${key}`).not.toBe("");
        expect(placeholders(val), `${lang}:${key}`).toEqual(placeholders(enText));
        expect(val, `${lang}:${key} must not collide with assistant {name}`).not.toContain("{name}");
      }
      expect((main.nav as Tree).agents).toBe((chunk.agents as Tree).title);
    });
  }

  it("German uses real umlauts and ß, never ASCII stand-ins", () => {
    const texts = [...leaves(chunkDe).values()];
    expect(texts.join(" ")).toMatch(/[äöüßÄÖÜ]/);
    for (const text of texts) {
      expect(text).not.toMatch(
        /\b(fuer|ueber|Rueck|zurueck|moeglich|naechst|Aenderung|pruef|geaendert|loesch|oeffn|gross)\w*/i,
      );
    }
  });

  it("loads only the active language on demand", async () => {
    useI18nStore.getState().setUi("en", { push: false });
    await loadLocaleChunk("agents", "en");
    expect(isLocaleChunkLoaded("agents", "en")).toBe(true);
    expect(isLocaleChunkLoaded("agents", "zh")).toBe(false);
  });
});
