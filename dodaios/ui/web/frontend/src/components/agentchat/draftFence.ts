/**
 * An agent's end-of-turn outbound draft block (dodaios/agent_chat/draft_cards.py).
 *
 * When an agent prepares an outbound email, message, social post, calendar
 * invite, share, or phone call without calling a gated send tool directly, it
 * ends its reply with one fenced block in this language; the server turns it
 * into a `draft_required` card. The reply shows without the raw fence —
 * including while the block is still streaming in. The fence name is pinned
 * to the server's by a parity test.
 */
export const DRAFT_FENCE = "jarvis-draft";

const COMPLETE = new RegExp("```[ \\t]*" + DRAFT_FENCE + "[ \\t]*\\r?\\n[\\s\\S]*?```", "g");
const STREAMING = new RegExp("```[ \\t]*" + DRAFT_FENCE + "[\\s\\S]*$");

/** The reply without its outbound draft blocks, finished or still arriving. */
export function hideDraftBlocks(text: string): string {
  if (!text.includes(DRAFT_FENCE)) return text;
  return text.replace(COMPLETE, "").replace(STREAMING, "").replace(/\n{3,}/g, "\n\n").trimEnd();
}
