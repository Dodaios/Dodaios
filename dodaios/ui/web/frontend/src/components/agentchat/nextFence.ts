/**
 * A coding agent's guess at the person's next message (dodaios/agent_chat/turn_prompts.py).
 *
 * A CLI that predicts none itself ends its reply with one fenced block in this
 * language. The server takes it out and offers it as `prompt_suggestion`
 * (promptSuggestion.ts); this hides it while the reply still streams in. The
 * tests on both sides pin the fence name.
 */
const NEXT_FENCE = "jarvis-next";

const BLOCK = new RegExp("\\s*```[ \\t]*" + NEXT_FENCE + "[\\s\\S]*?(?:```|$)", "g");

/** The reply without its guess at the next message, finished or still arriving. */
export function hideNextBlocks(text: string): string {
  return text.includes(NEXT_FENCE) ? text.replace(BLOCK, "") : text;
}
