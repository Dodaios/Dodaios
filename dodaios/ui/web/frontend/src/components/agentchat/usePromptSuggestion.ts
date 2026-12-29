import { useEffect, useState, type KeyboardEvent } from "react";

/**
 * The suggested next message (promptSuggestion.ts) as an empty message box
 * offers it: Tab or Right Arrow takes it (typed in, not sent), Escape waves it
 * off, and Tab moves the focus again. Every composer answers the same keys.
 */
export function usePromptSuggestion(proposed: string | undefined) {
  const [dismissed, setDismissed] = useState<string>();
  useEffect(() => setDismissed(undefined), [proposed]);
  const suggestion = proposed === dismissed ? undefined : proposed;

  /** Whether the key, pressed in the empty box, was for the suggestion. */
  const onSuggestionKey = (ev: KeyboardEvent, take: (text: string) => void): boolean => {
    if (!suggestion || !["Tab", "ArrowRight", "Escape"].includes(ev.key)) return false;
    if (ev.shiftKey || ev.altKey || ev.ctrlKey || ev.metaKey || ev.nativeEvent.isComposing) return false;
    ev.preventDefault();
    if (ev.key === "Escape") setDismissed(suggestion);
    else take(suggestion);
    return true;
  };
  return { suggestion, onSuggestionKey };
}
