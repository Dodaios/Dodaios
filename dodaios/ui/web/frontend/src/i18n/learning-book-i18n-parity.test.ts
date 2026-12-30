/**
 * The learning book must be complete in every interface language: the lazy
 * `learning_book` chunk holds exactly the keys English holds and keeps every
 * placeholder, the nav label is in every main dictionary, and every key the
 * page builds from a value the backend sends (a loop, a state, a kind, an
 * expectation) exists. That no key reaches the screen unresolved is checked
 * where the page is rendered (views/LearningBookView.test.tsx).
 */
import { describe, expect, it } from "vitest";
import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";
import chunkEn from "./locales/learning_book/en.json";
import chunkDe from "./locales/learning_book/de.json";
import chunkEs from "./locales/learning_book/es.json";
import chunkPt from "./locales/learning_book/pt.json";
import chunkZh from "./locales/learning_book/zh.json";

type Tree = Record<string, unknown>;

function leaves(tree: unknown, prefix = ""): Map<string, unknown> {
  const out = new Map<string, unknown>();
  if (!tree || typeof tree !== "object") return out;
  for (const [key, value] of Object.entries(tree as Tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      for (const [k, v] of leaves(value, path)) out.set(k, v);
    } else {
      out.set(path, value);
    }
  }
  return out;
}

const PLACEHOLDER = /\{\w+\}/g;
const placeholders = (text: unknown) =>
  typeof text === "string" ? (text.match(PLACEHOLDER) ?? []).sort() : [];

const LANGS: [string, Tree, Tree][] = [
  ["en", en as Tree, chunkEn as Tree],
  ["de", de as Tree, chunkDe as Tree],
  ["es", es as Tree, chunkEs as Tree],
  ["pt", pt as Tree, chunkPt as Tree],
  ["zh", zh as Tree, chunkZh as Tree],
];

describe("learning book strings", () => {
  const source = leaves(chunkEn);

  for (const [lang, main, chunk] of LANGS) {
    it(`${lang}: the chunk carries every English key with its placeholders`, () => {
      const target = leaves(chunk);
      expect([...target.keys()].sort()).toEqual([...source.keys()].sort());
      for (const [key, text] of source) {
        expect(placeholders(target.get(key)), `${lang} ${key}`).toEqual(placeholders(text));
        expect(String(target.get(key)).trim(), `${lang} ${key}`).not.toBe("");
      }
    });

    it(`${lang}: the main dictionary names the section as the page does`, () => {
      expect((main.nav as Tree).learning_book).toBe((chunk.learning_book as Tree).title);
    });
  }

  it("every translation differs from English somewhere, so no language is a copy", () => {
    for (const [lang, , chunk] of LANGS.slice(1)) {
      const target = leaves(chunk);
      const same = [...source].filter(([key, text]) => target.get(key) === text).map(([key]) => key);
      // A format string and a word shared between two languages may match.
      expect(same.length, `${lang}: ${same.join(", ")}`).toBeLessThan(6);
    }
  });

  it("German uses real umlauts, never ae/oe/ue stand-ins", () => {
    const texts = [...leaves(chunkDe).values()].map(String);
    expect(texts.join(" ")).toMatch(/[äöüß]/);
    for (const text of texts) {
      expect(text).not.toMatch(/\b(fuer|ueber|Rueck|zurueck|moeglich|naechst|Aenderung|pruef|geaendert|loesch|oeffn|gross)\w*/i);
    }
  });

  it("no string shows a percentage: what the book knows is said in counts", () => {
    for (const [lang, , chunk] of LANGS) {
      for (const [key, text] of leaves(chunk)) expect(String(text), `${lang} ${key}`).not.toMatch(/[%％]/);
    }
  });

  it("the page speaks of learning rounds, never of nights", () => {
    for (const [lang, , chunk] of LANGS) {
      for (const [key, text] of leaves(chunk)) {
        expect(String(text), `${lang} ${key}`).not.toMatch(/\bnights?\b|\bNacht|\bNächte|\bnoche|\bnoite|夜/i);
      }
    }
  });

  it("every key the page builds from a backend value exists in English", () => {
    // The values of the contract: `/api/learning-book` (dodaios/learning_book/).
    const expand: Record<string, string[]> = {
      "learning_book.loop.memory.": ["name", "short"],
      "learning_book.loop_state.": ["running", "paused", "stopped", "unreadable"],
      "learning_book.loop_reason.": ["first_visit", "quiet_start", "readonly"],
      "learning_book.head.": ["paused", "stopped", "unreadable", "unreadable_many"],
      "learning_book.state.": ["on_trial", "in_effect", "taken_back", "archived", "locked"],
      "learning_book.kind.": [
        "memory", "note", "lesson", "check", "parameter", "coding_policy", "folio_policy", "skill", "routine", "agent", "code", "other",
      ],
      "learning_book.expected.": ["none", "admitted", "remembered", "remembered_soul", "recalled", "check", "check_any"],
      "learning_book.proof.": [
        "better", "worse", "unclear", "as_good", "pass", "pass_alone", "cost", "p", "requests", "none",
      ],
      // A check after a change went in: on tasks, or for Folio's rules on decisions drawn by
      // lot, new ones (its trial) or the gate's half of the whole log (a recheck).
      "learning_book.seen.": [
        "held", "not_held", "folio_held_new", "folio_not_held_new", "folio_held_log", "folio_not_held_log", "folio_no_effect",
      ],
      "learning_book.track.learned.": ["title", "empty"],
      "learning_book.track.changed.": ["title", "empty"],
    };
    for (const [prefix, names] of Object.entries(expand)) {
      for (const name of names) expect(source.has(prefix + name), prefix + name).toBe(true);
    }
  });
});
