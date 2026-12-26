import { useMemo, useRef, type KeyboardEvent } from "react";
import type { TimelineItem } from "@/components/agentchat/reduce";
import { isTypedPrompt } from "./ThreadPromptRail";
import { splitLeadingQuotes } from "./threadQuotes";

/** What the person wrote into this thread, oldest first; the same words twice in a row count once. */
export function sentPrompts(items: readonly TimelineItem[]): string[] {
  const prompts: string[] = [];
  for (const item of items) {
    if (!isTypedPrompt(item) || item.author) continue;
    const body = splitLeadingQuotes(item.text).body.trim();
    if (body && body !== prompts[prompts.length - 1]) prompts.push(body);
  }
  return prompts;
}

/**
 * Arrow Up in the empty box brings back what was sent before, one message per
 * press, and Arrow Down goes forward again to the empty box, as in a shell.
 * Once the person changes a recalled message, or moves the caret off its end,
 * it is their draft and the arrows move the caret as always.
 *
 * `fill` writes a message into the box and returns the text the box then holds
 * (its links stand there as names).
 */
export function usePromptRecall(items: readonly TimelineItem[], value: string, fill: (prompt: string) => string) {
  const prompts = useMemo(() => sentPrompts(items), [items]);
  const at = useRef<{ index: number; text: string } | null>(null);

  /** Whether the key was for the recall. */
  return (event: KeyboardEvent<HTMLTextAreaElement>): boolean => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return false;
    if (event.shiftKey || event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return false;
    const box = event.currentTarget;
    const recalled = value !== "" && at.current?.text === value ? at.current : null;
    if (value !== "" && (!recalled || box.selectionStart !== value.length || box.selectionEnd !== value.length)) return false;
    const index = (recalled?.index ?? prompts.length) + (event.key === "ArrowUp" ? -1 : 1);
    if (index < 0) {
      // At the first message: stay there rather than throw the caret to the start.
      if (recalled) event.preventDefault();
      return Boolean(recalled);
    }
    if (index > prompts.length) return false;
    event.preventDefault();
    const text = fill(prompts[index] ?? "");
    at.current = text ? { index, text } : null;
    requestAnimationFrame(() => box.setSelectionRange(text.length, text.length));
    return true;
  };
}
