/**
 * The learning book's sentences: every entry in the same four parts, whatever
 * loop it comes from. The backend sends facts and counts; the words are here.
 *
 * A change of the Self-improvement loop is worded with that page's own helpers
 * and strings (`views/selfImprovement/`, the `self_improvement` chunk), so the
 * book and the page call the same change by the same name.
 */
import { fill } from "@/i18n";
import type { BookEntry, LoopHead } from "@/lib/learningBookApi";
import type { LearnedChange, Measurement, NoteTrack } from "@/lib/selfImprovementApi";
import { claimWords, isPolicy, policyProof, policySentence } from "../selfImprovement/policy";
import { effectWords, fmtValue, lineSentence, paramTitle } from "../selfImprovement/words";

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

export function loopAbout(t: T, loop: string): string {
  return own(t, `loop.${loop}.about`, "");
}

export function loopStateWord(t: T, head: LoopHead): string {
  return own(t, `loop_state.${head.state}`, head.state);
}

/** One sentence under a loop's state, when its state needs one. */
export function loopStateBody(t: T, head: LoopHead): string {
  if (!head.readable) return t("learning_book.loop_body.unreadable");
  if (head.reason) return own(t, `loop_body.${head.reason}`, "");
  if (head.state !== "running") return own(t, `loop_body.${head.loop}_${head.state}`, "");
  return "";
}

/** What a loop's one button says: the opposite of its state, in the loop's own word. */
export function controlWord(t: T, head: LoopHead): string {
  const resumes = head.control?.body?.paused === false;
  if (resumes) return t("learning_book.control.resume");
  return t(head.loop === "self_improvement" ? "learning_book.control.stop" : "learning_book.control.pause");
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
    return entry.source.evidence ? fill(t("learning_book.from.quote"), { quote: entry.source.evidence }) : "";
  }
  if (entry.loop === "folio") return project ? fill(t("learning_book.from.project"), { project }) : "";
  if (entry.loop === "self_build") {
    return count ? fill(t("learning_book.from.requests"), { n: count }) : "";
  }
  if (entry.loop === "self_improvement") {
    if (entry.kind === "note") return t("learning_book.from.own_note");
    return count ? fill(t("learning_book.from.tasks"), { n: count }) : "";
  }
  return entry.source.evidence;
}

/** What it was expected to do. */
export function expectedWords(t: T, entry: BookEntry, locale: string): string {
  const expected = entry.expected;
  const change = entry.loop === "self_improvement" ? changeOf(entry) : null;
  if (change && isPolicy(change)) {
    const claim = claimWords(t, change.policy);
    if (claim) return claim;
  }
  if (!expected) return t("learning_book.expected.none");
  if (expected.kind === "case") return str(expected.text) || t("learning_book.expected.none");
  if (expected.kind === "admitted" && change) {
    const admitted = (change.admitted ?? null) as Measurement | null;
    const proof = isPolicy(change) ? policyProof(t, admitted, locale) : effectWords(t, admitted, locale);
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
    const key = seen.verdict === "accept" ? "learning_book.seen.held" : "learning_book.seen.not_held";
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
