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
 * say, and too few decisions are said to be too few.
 */
import { fill } from "@/i18n";
import { FOLIO_POLICY_SURFACE, type FolioCounts, type LearnedChange, type Measurement } from "@/lib/selfImprovementApi";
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

/** The counts in one sentence: "merged as built in 9 of 24 decisions drawn by lot, the fixed rule in 6 of 24". */
export function folioCounts(t: T, counts: FolioCounts): string {
  if (counts.too_few) return fill(t("self_improvement.folio.too_few"), { n: counts.decisions, need: counts.need });
  return fill(t("self_improvement.folio.counts"), {
    learned: counts.learned.clean,
    fixed: counts.fixed.clean,
    n: counts.decisions,
  });
}

/** Where the range lies, in words; "" while too few decisions say anything. */
export function folioCertainty(t: T, counts: FolioCounts, low: number | null | undefined, high: number | null | undefined): string {
  if (counts.too_few) return "";
  return t(`self_improvement.folio.range_${certainty(low, high)}`);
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
 * counts as mastered more often games the yardstick, and is refused whatever it scores.
 */
export function folioGuard(t: T, counts: FolioCounts | undefined): string {
  if (!counts || !guardFell(counts)) return "";
  return fill(t("self_improvement.folio.guard"), {
    learned: counts.mastered.learned,
    fixed: counts.mastered.fixed,
    of: counts.mastered.of,
  });
}
