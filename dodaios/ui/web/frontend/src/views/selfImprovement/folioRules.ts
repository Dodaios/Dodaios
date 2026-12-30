/**
 * Words for Folio's own rules on the Self-improvement page.
 *
 * Folio picks its next work by a few numbers and two orders (dodaios/folio/policy.py).
 * A learner may change one of them a round, from Folio's decision log; the gate lets a
 * change in only when, replayed on decisions drawn by lot, it starts work that merges as
 * built more often than the fixed rule (docs/folio.md, "Folio changes its own rules").
 *
 * A replay counts decisions, not tasks, so everything here is said in counts, "x of n",
 * never in points. A range that includes zero is "not certain yet", whatever the counts
 * say, and too few decisions are said to be too few only where a decision was made on
 * too few.
 */
import { fill } from "@/i18n";
import { FOLIO_POLICY_SURFACE, type FolioCounts, type FolioRest, type LearnedChange, type Measurement } from "@/lib/selfImprovementApi";
import { certainty, fmtValue, paramKey } from "./words";

type T = (key: string) => string;

export function isFolioRule(change: Pick<LearnedChange, "surface">): boolean {
  return change.surface === FOLIO_POLICY_SURFACE;
}

/** A value's plain title from the page's strings; the kernel's English sentence when it has none. */
export function folioTitle(t: T, name: string, doc = ""): string {
  const key = `self_improvement.folio.setting.${paramKey(name)}`;
  const title = t(key);
  return title !== key ? title : doc || name;
}

function itemWord(t: T, item: string): string {
  const key = `self_improvement.folio.item.${paramKey(item)}`;
  const word = t(key);
  return word !== key ? word : item;
}

/**
 * A value as the person reads it: a number as a number, an order as its names, first
 * one first ("issues, then found in the code, then …").
 */
export function folioValue(t: T, value: unknown, locale: string): string {
  if (Array.isArray(value)) return value.map((item) => itemWord(t, String(item))).join(t("self_improvement.folio.then"));
  return fmtValue(value, locale);
}

/** "{before} → {after}" for one changed value. */
export function folioValues(t: T, before: unknown, after: unknown, locale: string): string {
  return fill(t("self_improvement.stack.values"), { before: folioValue(t, before, locale), after: folioValue(t, after, locale) });
}

/** Was the reference the rules in effect without the value (a kept value's check), not the fixed rule? */
function againstWithout(counts: FolioCounts | undefined): boolean {
  return counts?.against === "without";
}

/**
 * The counts in one sentence: "merged as built in 9 of 24 decisions drawn by lot, the fixed
 * rule in 6 of 24", or "..., without it in 6 of 24" for a kept value's check.
 */
export function folioCounts(t: T, counts: FolioCounts): string {
  if (counts.too_few) return fill(t("self_improvement.folio.too_few"), { n: counts.decisions, need: counts.need });
  return fill(t(againstWithout(counts) ? "self_improvement.folio.counts_without" : "self_improvement.folio.counts"), {
    learned: counts.learned.clean,
    fixed: counts.fixed.clean,
    n: counts.decisions,
  });
}

/** Where the range lies, in words, against the reference the counts name; "" while too few decisions say anything. */
export function folioCertainty(t: T, counts: FolioCounts, low: number | null | undefined, high: number | null | undefined): string {
  if (counts.too_few) return "";
  const where = certainty(low, high);
  return t(`self_improvement.folio.range_${where}${where !== "unclear" && againstWithout(counts) ? "_without" : ""}`);
}

/** A change's measurement in one line: the counts and where the range lies. */
export function folioProof(t: T, found: Measurement | null | undefined): string {
  if (!found?.counts) return t("self_improvement.effect.none");
  const where = folioCertainty(t, found.counts, found.low, found.high);
  const counts = folioCounts(t, found.counts);
  return where ? `${counts}, ${where}` : counts;
}

/** Did the guardrail fall: would the rule start work the fixed rule counts as mastered more often? */
export function guardFell(counts: FolioCounts | undefined): boolean {
  return Boolean(counts && counts.mastered.learned > counts.mastered.fixed);
}

/**
 * The guardrail in counts, only when it fell: a rule that starts work the fixed rule
 * counts as mastered more often games the yardstick. A fact, "x of n"; what came of it is
 * said by the state beside it.
 */
export function folioGuard(t: T, counts: FolioCounts | undefined): string {
  if (!counts || !guardFell(counts)) return "";
  return fill(t(againstWithout(counts) ? "self_improvement.folio.guard_without" : "self_improvement.folio.guard"), {
    learned: counts.mastered.learned,
    fixed: counts.mastered.fixed,
    of: counts.mastered.of,
  });
}

/** What a measurement replayed, by where it was made (`split`): the gate's half, the decisions since a value went in, or the gate's half of the whole log. */
export function folioMeasuredOn(t: T, found: Measurement, when: string): string {
  const split = ["gate", "trial", "recheck", "check"].includes(found.split) ? found.split : "gate";
  return fill(t(`self_improvement.folio.measured_on_${split}`), { n: found.n, when });
}

/** Why a value has no effect in this version, in a sentence of the page's own language. */
export function folioRest(t: T, rest: FolioRest | null | undefined, locale: string): string {
  if (!rest) return "";
  const { fields } = rest;
  if (rest.code === "outside" || rest.code === "step") {
    const range = { low: fmtValue(fields.low, locale), high: fmtValue(fields.high, locale), step: fmtValue(fields.step, locale) };
    return fill(t(`self_improvement.folio.rest.${rest.code}`), range);
  }
  if (rest.code === "beside") {
    const others = (fields.together ?? []).map((other) => `${folioTitle(t, other.name)} (${folioValue(t, other.value, locale)})`);
    return fill(t("self_improvement.folio.rest.beside"), { others: others.join("; ") });
  }
  const known = ["unknown", "unreadable", "order", "number", "whole"].includes(rest.code) ? rest.code : "unknown";
  return t(`self_improvement.folio.rest.${known}`);
}
