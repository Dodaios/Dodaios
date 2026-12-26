/**
 * Pure value/label helpers shared between the front page's `AgentComposer`
 * and the IDE's `ThreadPickers`, kept in a tiny leaf module so importing them
 * in the IDE never pulls the 1,400-line `AgentComposer` component into the
 * `AgenticIdeView` chunk.
 */

/**
 * A model's name without its family's word when the provider's mark already
 * says it: "Claude Opus 5.5" from "Claude Code" reads "Opus 5.5". A name left
 * empty, or not led by that word, or by only a version ("Gemini 3.1 Pro"), stays.
 */
export function shortModelLabel(label: string, providerLabel: string): string {
  const family = providerLabel.trim().split(/\s+/)[0] ?? "";
  if (!family || !label.toLowerCase().startsWith(`${family.toLowerCase()} `)) return label;
  const rest = label.slice(family.length).trim();
  return rest && !/^\d/.test(rest) ? rest : label;
}

const BRAIN_SEP = "\u0001";

/** One value for a provider + model pair in the front page's brain pick. */
export function brainValue(provider: string, model: string): string {
  return `${provider}${BRAIN_SEP}${model}`;
}

export function splitBrainValue(value: string): [string, string] {
  const at = value.indexOf(BRAIN_SEP);
  return at < 0 ? [value, ""] : [value.slice(0, at), value.slice(at + 1)];
}
