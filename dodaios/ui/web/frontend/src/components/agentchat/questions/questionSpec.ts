import type { LimitResumeInfo, LimitResumePicker } from "@/lib/limitResumeApi";
import type {
  QuestionAnswerState,
  QuestionItem,
  QuestionKind,
  QuestionOption,
} from "../reduce";

/**
 * Payload parsing for agent question cards (`question_required` and its
 * progress/resolved updates), kept out of reduce.ts, which is over the
 * file-size ratchet. Pure functions; the reducer calls them per event.
 */

function str(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : fallback;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function questionOptions(raw: unknown): QuestionOption[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((entry) => {
    if (!entry || typeof entry !== "object") return [];
    const row = entry as Record<string, unknown>;
    const label = str(row.label);
    return label ? [{ label, description: str(row.description) }] : [];
  });
}

function questionAnswer(raw: unknown): QuestionAnswerState | null {
  if (!raw || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const answer: QuestionAnswerState = { text: str(row.answer), optionIndex: num(row.option_index), source: str(row.source, "person") };
  const picks = Array.isArray(row.option_indices) ? row.option_indices.filter((i): i is number => typeof i === "number") : [];
  return picks.length ? { ...answer, optionIndices: picks } : answer;
}

const QUESTION_KINDS: readonly QuestionKind[] = ["single", "multi", "text"];

/** One question off a `question_required` payload, or null when it is unusable. */
export function questionItem(entry: unknown): QuestionItem | null {
  if (!entry || typeof entry !== "object") return null;
  const row = entry as Record<string, unknown>;
  const text = str(row.question);
  const options = questionOptions(row.options);
  const kind = QUESTION_KINDS.includes(row.kind as QuestionKind) ? (row.kind as QuestionKind) : "single";
  if (!text || (!options.length && kind !== "text")) return null;
  return {
    question: text,
    options,
    recommendationReason: str(row.recommendation_reason),
    kind,
    allowCustom: kind === "text" || row.allow_custom !== false,
    // `recommended: null`: the agent recommends nothing, so no option is marked.
    recommendedCount: row.recommended === null || !options.length ? 0
      : kind === "multi" ? Math.max(1, Math.min(options.length, num(row.recommended_count) ?? 1)) : 1,
  };
}

/** The `limit_resume.picker` block, loosely validated; null when unusable. */
function limitResumePicker(raw: unknown): LimitResumePicker | null {
  if (!raw || typeof raw !== "object") return null;
  const row = raw as Record<string, unknown>;
  const providers = Array.isArray(row.providers)
    ? (row.providers as unknown[]).filter((p): p is Record<string, unknown> => Boolean(p) && typeof p === "object")
    : [];
  if (!providers.length) return null;
  return {
    version: num(row.version) ?? 1,
    spent_provider: str(row.spent_provider),
    runner: str(row.runner),
    model: str(row.model),
    other_account:
      row.other_account && typeof row.other_account === "object"
        ? {
            account_id: str((row.other_account as Record<string, unknown>).account_id),
            account_label: str((row.other_account as Record<string, unknown>).account_label),
          }
        : null,
    providers: providers as unknown as LimitResumePicker["providers"],
  };
}

/** The `limit_resume` payload of a `question_required` event, or undefined. */
export function limitResumeInfo(raw: unknown): LimitResumeInfo | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const row = raw as Record<string, unknown>;
  const pendingId = str(row.pending_id);
  if (!pendingId) return undefined;
  return {
    pending_id: pendingId,
    runner: str(row.runner),
    provider: str(row.provider),
    model: str(row.model),
    provider_label: str(row.provider_label),
    model_label: str(row.model_label),
    resets_at: str(row.resets_at),
    picker: limitResumePicker(row.picker),
    retry: row.retry === true,
    retry_state: row.retry_state && typeof row.retry_state === "object"
      ? (row.retry_state as Record<string, unknown>)
      : {},
  };
}

/** The answer slots off a progress/resolved payload; older events carried one flat answer. */
export function questionAnswers(p: Record<string, unknown>, count: number): (QuestionAnswerState | null)[] {
  const raw = Array.isArray(p.answers) ? p.answers : "answer" in p ? [p] : [];
  return Array.from({ length: count }, (_, i) => questionAnswer(raw[i]));
}
