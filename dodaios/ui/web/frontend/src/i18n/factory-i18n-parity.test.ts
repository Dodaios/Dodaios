/**
 * The Factory must be complete in every interface language: its lazy chunk
 * holds exactly the keys English holds and keeps every placeholder, the nav
 * label is in every main dictionary, and the keys the world builds from a
 * value (an order's state, a machine, a graphics level) exist for every value
 * that can occur. A sign painted with a missing key would show the key itself
 * on a machine, where nobody looks for a translation bug.
 */
import { describe, expect, it } from "vitest";

import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";
import chunkEn from "./locales/factory/en.json";
import chunkDe from "./locales/factory/de.json";
import chunkEs from "./locales/factory/es.json";
import chunkPt from "./locales/factory/pt.json";
import chunkZh from "./locales/factory/zh.json";

type Tree = Record<string, unknown>;

function leaves(tree: unknown, prefix = ""): Map<string, unknown> {
  const out = new Map<string, unknown>();
  if (!tree || typeof tree !== "object") return out;
  for (const [key, value] of Object.entries(tree as Tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      for (const [inner, leaf] of leaves(value, path)) out.set(inner, leaf);
    } else {
      out.set(path, value);
    }
  }
  return out;
}

const PLACEHOLDER = /\{\w+\}/g;
const placeholders = (text: unknown) => (typeof text === "string" ? (text.match(PLACEHOLDER) ?? []).sort() : []);

const LANGS: [string, Tree, Tree][] = [
  ["de", de as Tree, chunkDe as Tree],
  ["es", es as Tree, chunkEs as Tree],
  ["pt", pt as Tree, chunkPt as Tree],
  ["zh", zh as Tree, chunkZh as Tree],
];

const english = leaves(chunkEn);

describe("the Factory's strings", () => {
  it("has a nav label in every main dictionary", () => {
    for (const [, main] of [["en", en as Tree, chunkEn as Tree] as [string, Tree, Tree], ...LANGS]) {
      expect(typeof (main.nav as Tree).factory).toBe("string");
    }
  });

  it.each(LANGS)("%s holds exactly the keys English holds", (_lang, _main, chunk) => {
    expect([...leaves(chunk).keys()].sort()).toEqual([...english.keys()].sort());
  });

  it.each(LANGS)("%s keeps every placeholder", (_lang, _main, chunk) => {
    const translated = leaves(chunk);
    for (const [key, value] of english) {
      expect([key, placeholders(translated.get(key))]).toEqual([key, placeholders(value)]);
    }
  });

  it.each(LANGS)("%s leaves no string empty", (_lang, _main, chunk) => {
    for (const [key, value] of leaves(chunk)) {
      expect([key, typeof value === "string" && value.trim().length > 0]).toEqual([key, true]);
    }
  });

  it("is really translated, not a copy of English", () => {
    for (const [lang, , chunk] of LANGS) {
      const translated = leaves(chunk);
      const same = [...english].filter(([key, value]) => translated.get(key) === value).length;
      expect([lang, same < english.size * 0.15]).toEqual([lang, true]);
    }
  });

  it("writes German with its own letters", () => {
    const text = [...leaves(chunkDe).values()].join(" ");
    expect(text).toMatch(/[äöüß]/);
    expect(text).not.toMatch(/\b(?:fuer|ueber|koennen|Aenderung|Pruefung|Auftraege|oeffnen|Rueckfrage)\b/);
  });

  it("has the keys the world builds from a value", () => {
    const built = [
      ...["question", "working", "delivered", "failed", "stopped", "idle"].map((state) => `factory.bench.state.${state}`),
      ...["caster", "press", "inspection", "gripper", "bench", "press_code", "press_image", "press_model"].map((machine) => `factory.machine.${machine}`),
      ...["test", "types", "lint", "build", "gate"].map((kind) => `factory.console.check_kind.${kind}`),
      ...["high", "balanced", "reduced"].flatMap((quality) => [`factory.settings.quality.${quality}`, `factory.settings.quality_note.${quality}`]),
      ...["image", "model", "page"].map((kind) => `factory.viewer.kind.${kind}`),
      ...["first", "inspection", "bench"].map((level) => `factory.hud.level.${level}`),
      ...["orders", "ask", "new", "settings"].map((tab) => `factory.handheld.tab.${tab}`),
      ...["passed", "failed", "unread"].flatMap((verdict) => [`factory.plate.check_${verdict}`, `factory.console.inspection.${verdict}`]),
    ];
    for (const key of built) expect([key, english.has(key)]).toEqual([key, true]);
  });
});
