import { describe, expect, it } from "vitest";
import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";

type Locale = Record<string, unknown>;

function flatten(node: unknown, prefix = ""): Record<string, string> {
  const out: Record<string, string> = {};
  if (!node || typeof node !== "object") return out;
  for (const [key, value] of Object.entries(node as Record<string, unknown>)) {
    const full = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") out[full] = value;
    else Object.assign(out, flatten(value, full));
  }
  return out;
}

const block = (locale: Locale) => flatten(locale.designs);
const placeholders = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort();

const BUILTIN_KEYS = ["deep_sea", "ember", "forest", "night_sky", "dusk", "paper", "winter"] as const;

describe("designs i18n parity", () => {
  it("defines name and description for every built-in design including winter", () => {
    const source = block(en as Locale);
    for (const id of BUILTIN_KEYS) {
      expect(source[`builtin.${id}.name`]?.trim().length, id).toBeGreaterThan(0);
      expect(source[`builtin.${id}.description`]?.trim().length, id).toBeGreaterThan(0);
    }
  });

  for (const [language, locale] of Object.entries({ de, es, pt, zh })) {
    it(`${language} has the same designs keys and placeholders as en`, () => {
      const source = block(en as Locale);
      const target = block(locale as Locale);
      expect(Object.keys(target).sort()).toEqual(Object.keys(source).sort());
      for (const [key, text] of Object.entries(source)) {
        expect(placeholders(target[key] ?? ""), `${language}.${key}`).toEqual(placeholders(text));
        expect((target[key] ?? "").trim().length, `${language}.${key}`).toBeGreaterThan(0);
      }
    });
  }
});
