/**
 * The learning book's sentences: every entry in the same four parts, whatever
 * loop it comes from. The backend sends facts and counts; the words are here.
 *
 * A change of the Self-improvement loop is named with that page's own helpers
 * and strings (`views/selfImprovement/`, the `self_improvement` chunk), so the
 * book and the page call the same change by the same name. What it was expected
 * to do is the book's own sentence: every number in it is a count of tasks or
 * requests, never a share or a difference in points (that page has them).
 */
import { fill } from "@/i18n";
import type { BookEntry, LoopHead } from "@/lib/learningBookApi";
import type { LearnedChange, Measurement, NoteTrack } from "@/lib/selfImprovementApi";
import { folioCounts, folioTitle, folioValues, isFolioRule } from "../selfImprovement/folioRules";
import { claimWords, isPolicy, policySentence } from "../selfImprovement/policy";
import { certainty, fmtValue, lineSentence, paramTitle } from "../selfImprovement/words";

type T = (key: string) => string;

/** A string of the book, or `fallback` when the catalog has no such key. */
function own(t: T, key: string, fallback: string): string {
  const full = `learning_book.${key}`;
  const found = t(full);
  return found !== full ? found : fallback;
}

function num(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** The loop's name: the three pages keep their navigation labels. */
export function loopName(t: T, loop: string): string {
  if (loop === "self_build") return t("nav.self_build");
  if (loop === "self_improvement") return t("nav.self_improvement");
  if (loop === "folio") return t("nav.folio");
  return own(t, `loop.${loop}.name`, loop);
}

/** The short word a filter pill carries for a loop. */
export function loopShort(t: T, loop: string): string {
  return own(t, `loop.${loop}.short`, loopName(t, loop));
}

/** A loop's state in a word or two; a state with a reason of its own says that instead. */
export function loopStateWord(t: T, head: LoopHead): string {
  const reason = head.reason ? own(t, `loop_reason.${head.reason}`, "") : "";
  return reason || own(t, `loop_state.${head.state}`, head.state);
}

/** What a loop's one button says: the opposite of its state, in the loop's own word. */
export function controlWord(t: T, head: LoopHead): string {
  // A loop that is paused or stopped can only be resumed by its button, whatever its route's body.
  const resumes = head.state === "paused" || head.state === "stopped";
  if (resumes) return t("learning_book.control.resume");
  return t(head.loop === "self_improvement" ? "learning_book.control.stop" : "learning_book.control.pause");
}

/** Who ended an entry, where its loop says; "" where it does not. */
export function endedByWords(t: T, entry: BookEntry): string {
  if (entry.ended_by === "assistant") return t("learning_book.ended.assistant");
  if (entry.ended_by === "person") return t("learning_book.ended.person");
  return "";
}

export function kindWord(t: T, kind: string): string {
  return own(t, `kind.${kind}`, t("learning_book.kind.other"));
}

export function stateWord(t: T, state: string): string {
  return own(t, `state.${state}`, state);
}

/** The loop's own row of a self-improvement change, as that page types it. */
function changeOf(entry: BookEntry): LearnedChange | null {
  const change = entry.facts.change;
  if (!change || typeof change !== "object") return null;
  const row = change as Partial<LearnedChange>;
  return typeof row.target === "string" && typeof row.surface === "string" ? (row as LearnedChange) : null;
}

/** What it is, in one sentence. */
export function whatWords(t: T, entry: BookEntry, locale: string): string {
  const change = entry.loop === "self_improvement" ? changeOf(entry) : null;
  if (change) {
    if (isPolicy(change)) return policySentence(t, change);
    if (change.surface === "coding_policy") return t("learning_book.what.coding_policy");
    if (isFolioRule(change)) {
      // A value of Folio's rules: its own title, and an order in its names.
      const title = folioTitle(t, change.target, change.doc ?? "");
      if (change.after === undefined || change.after === null) return title;
      return `${title}: ${folioValues(t, change.before ?? change.default, change.after, locale)}`;
    }
    if (entry.kind === "note") return entry.what || t("self_improvement.stack.note_title");
    const sentence = lineSentence(t, change.target, change.after);
    if (sentence) return sentence;
    const title = paramTitle(t, change.target, change.doc ?? "");
    if (change.after === undefined || change.after === null) return title;
    const before = change.before ?? change.default;
    const values = fill(t("self_improvement.stack.values"), {
      before: fmtValue(before, locale),
      after: fmtValue(change.after, locale),
    });
    // A title taken from the setting's own description may end its sentence.
    return `${title.replace(/[.。]$/, "")}: ${values}`;
  }
  return entry.what || kindWord(t, entry.kind);
}

/** The evidence an entry rests on, after the loop's name; "" when the loop keeps none. */
export function evidenceWords(t: T, entry: BookEntry): string {
  const count = entry.source.count;
  const project = str(entry.facts.project_name);
  if (entry.loop === "memory") {
    // A how-to the assistant wrote for itself rests on a tool that failed, not on words of the person.
    if (entry.facts.note === "how_to") return t("learning_book.from.own_note");
    return entry.source.evidence ? fill(t("learning_book.from.quote"), { quote: entry.source.evidence }) : "";
  }
  if (entry.loop === "folio") return project ? fill(t("learning_book.from.project"), { project }) : "";
  if (entry.loop === "self_build") {
    return count ? fill(t("learning_book.from.requests"), { n: count }) : "";
  }
  if (entry.loop === "self_improvement") {
    if (entry.kind === "note") return t("learning_book.from.own_note");
    // Folio's rules are measured on its decisions drawn by lot, not on tasks.
    if (entry.kind === "folio_policy") return count ? fill(t("learning_book.from.decisions"), { n: count }) : "";
    return count ? fill(t("learning_book.from.tasks"), { n: count }) : "";
  }
  return entry.source.evidence;
}

/** A count of `share` of `n`: a share the loop keeps, said as how many of how many. */
function countOf(share: unknown, n: number): number | null {
  return typeof share === "number" && Number.isFinite(share) && n > 0 ? Math.round(share * n) : null;
}

/**
 * The measurement that let a change in, in counts: on how many tasks (or, for a
 * coding rule, requests) it was measured and which way it went. The difference
 * itself is a score in points and stays on the Self-improvement page.
 */
export function proofWords(t: T, found: Measurement | null | undefined): string {
  const n = typeof found?.n === "number" && found.n > 0 ? Math.round(found.n) : 0;
  if (!found || !n) return t("learning_book.proof.none");
  // A value of Folio's rules: replayed decisions in counts, against the fixed rule.
  if (found.counts) return folioCounts(t, found.counts);
  if (found.metric) {
    // A coding rule's trial: requests with it, against requests without it.
    const m = typeof found.n_reference === "number" ? Math.round(found.n_reference) : 0;
    if (found.metric === "pass") {
      const passed = countOf(found.arms?.candidate?.pass, n);
      const without = countOf(found.arms?.reference?.pass, m);
      if (passed !== null && without !== null) return fill(t("learning_book.proof.pass"), { passed, n, without, m });
      if (passed !== null) return fill(t("learning_book.proof.pass_alone"), { passed, n });
    }
    if (found.metric === "cost" || found.metric === "p") return fill(t(`learning_book.proof.${found.metric}`), { n, m });
    return fill(t("learning_book.proof.requests"), { n, m });
  }
  if (typeof found.low !== "number" || typeof found.high !== "number") return t("learning_book.proof.none");
  const where = certainty(found.low, found.high);
  if (where !== "unclear") return fill(t(`learning_book.proof.${where}`), { n });
  const cheaper = typeof found.cost_diff === "number" && found.cost_diff < 0;
  return fill(t(cheaper ? "learning_book.proof.as_good" : "learning_book.proof.unclear"), { n });
}

/** What it was expected to do. */
export function expectedWords(t: T, entry: BookEntry): string {
  const expected = entry.expected;
  const change = entry.loop === "self_improvement" ? changeOf(entry) : null;
  if (change && isPolicy(change)) {
    const claim = claimWords(t, change.policy);
    if (claim) return claim;
  }
  if (!expected) return t("learning_book.expected.none");
  if (expected.kind === "case") return str(expected.text) || t("learning_book.expected.none");
  if (expected.kind === "admitted" && change) {
    const proof = proofWords(t, (change.admitted ?? null) as Measurement | null);
    return fill(t("learning_book.expected.admitted"), { proof });
  }
  if (expected.kind === "remembered") {
    return t(expected.target === "soul" ? "learning_book.expected.remembered_soul" : "learning_book.expected.remembered");
  }
  if (expected.kind === "check") {
    const trigger = str(expected.trigger);
    return trigger
      ? fill(t("learning_book.expected.check"), { trigger })
      : t("learning_book.expected.check_any");
  }
  return own(t, `expected.${expected.kind}`, t("learning_book.expected.none"));
}

/**
 * A value of Folio's rules, checked again: on the decisions drawn by lot since it went in
 * (its trial), on the gate's half of the whole log (a kept value, after an app update), or
 * taken back without a replay because it had no effect in this version.
 */
function folioSeen(t: T, entry: BookEntry, held: boolean, n: number): string {
  const split = changeOf(entry)?.last_check?.split ?? "trial";
  if (split === "check") return t("learning_book.seen.folio_no_effect");
  const where = split === "recheck" ? "log" : "new";
  return fill(t(`learning_book.seen.folio_${held ? "held" : "not_held"}_${where}`), { n });
}

/** What was seen so far: counts, or that nothing measured it. */
export function seenWords(t: T, entry: BookEntry): string {
  const seen = entry.observed;
  if (!seen.measured) {
    // A build that was never used and a check that never ran say so in their own count.
    if (seen.kind === "uses") return t("learning_book.seen.uses_none");
    if (seen.kind === "runs") return t("learning_book.seen.runs_none");
    return t("learning_book.seen.not_measured");
  }
  if (seen.kind === "runs") {
    return fill(t("learning_book.seen.runs"), { passes: num(seen.passes), runs: num(seen.runs) });
  }
  if (seen.kind === "uses") {
    const outcomes = (seen.outcomes ?? {}) as Record<string, unknown>;
    const uses = num(seen.uses);
    const judged = num(outcomes.accepted) + num(outcomes.corrected) + num(outcomes.ignored);
    const head = fill(t("learning_book.seen.uses"), { uses });
    if (!judged) return head;
    const tail = fill(t("learning_book.seen.outcomes"), {
      accepted: num(outcomes.accepted),
      corrected: num(outcomes.corrected),
      ignored: num(outcomes.ignored),
      uses,
    });
    return `${head} ${tail}`;
  }
  if (seen.kind === "check") {
    if (entry.kind === "folio_policy") return folioSeen(t, entry, seen.verdict === "accept", num(seen.n));
    const key = `learning_book.seen.${seen.verdict === "accept" ? "held" : "not_held"}`;
    return fill(t(key), { n: num(seen.n) });
  }
  if (seen.kind === "track") {
    const track = seen as unknown as Pick<NoteTrack, "shown" | "shown_through" | "min_requests">;
    if (typeof track.shown_through !== "number") {
      return fill(t("learning_book.seen.track_few"), { shown: num(track.shown), min: num(track.min_requests) });
    }
    return fill(t("learning_book.seen.track"), { shown: num(track.shown), through: track.shown_through });
  }
  return t("learning_book.seen.not_measured");
}
