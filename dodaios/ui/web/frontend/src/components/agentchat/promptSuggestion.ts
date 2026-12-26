/**
 * The coding agent's own guess at the person's next message (`prompt_suggestion`,
 * `dodaios/agent_chat/events.py`): offered greyed in the empty composer and
 * taken with Tab or Right Arrow.
 */

/** The part of a thread's timeline that holds the suggestion. */
export interface SuggestionState {
  /** Gone with the next message, turn or agent output: it was a guess about that moment. */
  promptSuggestion?: string;
}

/** What makes a suggestion stale: the conversation moved on, or a card now asks for the answer. */
const SUGGESTION_ENDS: ReadonlySet<string> = new Set([
  "user_message", "turn_started", "assistant_text", "tool_call", "question_required", "plan_ready",
]);

/**
 * Fold one event's effect on the suggestion. The event may arrive after its
 * turn finished: it belongs to the composer, never to a turn of the timeline.
 */
export function foldSuggestion<T extends SuggestionState>(tl: T, kind: string, payload: Record<string, unknown>): T {
  if (kind === "prompt_suggestion") {
    const text = typeof payload.text === "string" ? payload.text.trim() : "";
    return text ? { ...tl, promptSuggestion: text } : tl;
  }
  if (tl.promptSuggestion === undefined || !SUGGESTION_ENDS.has(kind)) return tl;
  const { promptSuggestion: _stale, ...rest } = tl;
  return rest as T;
}
