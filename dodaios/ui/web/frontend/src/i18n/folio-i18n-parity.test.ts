/**
 * Folio must be complete in every interface language: the lazy `folio` chunk
 * holds exactly the keys English holds and keeps every placeholder, the nav
 * label is in every main dictionary, and every key the page builds from a
 * value the backend sends (a mode, a kind, a stage, an outcome) exists. A value
 * added to the contract without its words fails here, not in front of a
 * person. That no key reaches the screen unresolved is checked where the page
 * is rendered (views/FolioView.test.tsx).
 */
import { describe, expect, it } from "vitest";
import en from "./locales/en.json";
import de from "./locales/de.json";
import es from "./locales/es.json";
import pt from "./locales/pt.json";
import zh from "./locales/zh.json";
import chunkEn from "./locales/folio/en.json";
import chunkDe from "./locales/folio/de.json";
import chunkEs from "./locales/folio/es.json";
import chunkPt from "./locales/folio/pt.json";
import chunkZh from "./locales/folio/zh.json";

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

describe("folio strings", () => {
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

    it(`${lang}: the main dictionary names the section consistently`, () => {
      expect((main.nav as Tree).folio).toBe((chunk.folio as Tree).title);
    });
  }

  it("every translation differs from English somewhere, so no language is a copy", () => {
    for (const [lang, , chunk] of LANGS.slice(1)) {
      const target = leaves(chunk);
      const same = [...source].filter(([key, text]) => target.get(key) === text).map(([key]) => key);
      // The product's own name, a format and a few words shared between languages may match.
      expect(same.length, `${lang}: ${same.join(", ")}`).toBeLessThan(12);
    }
  });

  it("German uses real umlauts, never ae/oe/ue stand-ins", () => {
    const texts = [...leaves(chunkDe).values()].map(String);
    expect(texts.join(" ")).toMatch(/[äöüß]/);
    for (const text of texts) {
      expect(text).not.toMatch(/\b(fuer|ueber|Rueck|zurueck|moeglich|naechst|Aenderung|pruef|geaendert|loesch|oeffn|gross)\w*/i);
    }
  });

  it("no string holds a hole where the assistant's name or a value goes", () => {
    // `{name}` is filled by the resolver; every other placeholder by the page (`fill`).
    const known = new Set([
      "name", "detail", "when", "what", "seat", "n", "total", "project", "commits", "threads", "days", "repo", "now",
      "merged", "settled", "clean", "number", "checks", "level", "provider", "trigger", "passes", "fails", "origin", "lessons", "open", "done", "agent",
      // Goals and the record: every number is a count that the page fills in.
      "next", "target", "span", "source", "value", "counted", "recent", "before", "of", "needed", "since", "until",
      "declined", "discarded",
    ]);
    for (const [key, text] of source) {
      for (const token of placeholders(text)) expect(known.has(token.slice(1, -1)), `${key}: ${token}`).toBe(true);
    }
  });

  it("no string shows a percentage: what Folio knows is said in counts", () => {
    for (const [lang, , chunk] of LANGS) {
      for (const [key, text] of leaves(chunk)) expect(String(text), `${lang} ${key}`).not.toMatch(/[%％]/);
    }
  });

  it("every key the page builds from a backend value exists in English", () => {
    // The values of the contract: `/api/folio` (src/lib/folioApi.ts).
    const expand: Record<string, string[]> = {
      "folio.mode.1.": ["name", "text"],
      "folio.mode.2.": ["name", "text", "text_local"],
      "folio.mode.3.": ["name", "text"],
      "folio.kind.": ["fix", "test", "feature", "prototype", "exploration", "chore"],
      "folio.source.": ["issue", "scout", "idea", "person", "signal"],
      "folio.size.": ["small", "medium", "large"],
      "folio.loop.": ["observe", "hypothesize", "experiment", "verify", "learn"],
      "folio.stage.": ["worktree", "coding", "judging", "critic", "pushing", "review", "landing", "done"],
      "folio.journal.kind.": ["nudge", "answer", "judge", "critic", "review"],
      "folio.outcome.": ["merged", "closed", "failed", "declined", "stopped", "rejected", "discarded"],
      "folio.goals.state.": ["open", "met", "missed", "met_at_a_cost", "given_up", "superseded"],
      // A goal as a bet (`goals.py`: TRIGGERS, METRICS, the reason codes; `autopsy.py`: the causes).
      "folio.goals.trigger.": ["below_top_level", "unwanted_proposals", "many_follow_ups"],
      "folio.goals.rail.": ["clean_runs", "started_proposals", "bad_proposals", "median_nudges"],
      "folio.goals.effect.": ["level", "source", "nudges"],
      "folio.goals.reason.": ["project_off", "project_gone", "source_off", "not_this_one", "level_fell", "guardrail_fell"],
      "folio.goals.cause.": ["wrong_goal", "wrong_plan", "execution", "surroundings", "chance", "not_examined"],
      "folio.goals.slot.": ["run", "proposal", "counted_run", "counted_proposal", "waits_run", "waits_proposal", "none_run", "none_proposal"],
      "folio.goals.level.": ["name", "text", "baseline", "progress", "result"],
      "folio.goals.source.": ["name", "text", "baseline", "progress", "result"],
      "folio.goals.nudges.": ["name", "text", "baseline", "progress", "progress_none", "result"],
      "folio.record.outcome.": ["clean", "corrected", "closed", "failed", "declined"],
      "folio.record.progress.": ["too_few", "better", "worse", "same"],
      "folio.record.source.": ["proposed", "started", "declined", "discarded", "merged", "row"],
      "folio.record.state.": ["unknown", "too_few", "learning", "mastered", "losing", "resting"],
      "folio.record.mark.": ["clean", "corrected", "closed", "failed", "declined"],
      "folio.record.standing.": ["losing", "resting"],
      "folio.row.state.": ["open", "pending", "failing", "building", "merged", "failed", "idea", "queued", "check", "lesson"],
      "folio.diff.status.": ["added", "modified", "deleted", "renamed"],
      "folio.review.": ["empty", "empty_mode1", "empty_mode3", "approve", "approve_local", "reject_confirm", "reject_confirm_local"],
      "folio.project.": ["chosen_active", "chosen_quiet", "yours_on", "yours_off"],
      "folio.proposal.": ["prompt_show", "prompt_hide"],
      "folio.proposals.": ["empty", "empty_blocked"],
      "folio.building.": ["empty", "empty_paused"],
      "folio.pause.": ["stop", "resume"],
      "folio.pr.": ["draft"],
      "folio.first.": ["title", "body"],
      "folio.sync.": ["reading", "refreshing"],
      "folio.projects.": ["title", "body"],
    };
    for (const [prefix, suffixes] of Object.entries(expand)) {
      for (const suffix of suffixes) expect(source.has(`${prefix}${suffix}`), `${prefix}${suffix}`).toBe(true);
    }
  });
});
