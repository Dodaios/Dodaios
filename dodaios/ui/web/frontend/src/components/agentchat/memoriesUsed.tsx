import { ChevronRight } from "lucide-react";

import { fill, useT } from "@/i18n";

/**
 * The long-term memories that went into the prompt for one message.
 *
 * A small line under the person's bubble: how many were used, or that none
 * were. Open, it lists the lines exactly as they were sent. `lines` absent
 * means this message has no record (it predates the record, or the turn does
 * not recall); nothing is shown and nothing is looked up to fill the gap.
 */
export function MemoriesUsed({ lines }: { lines: readonly string[] | undefined }) {
  const t = useT();
  if (!lines) return null;
  const label =
    lines.length === 0
      ? t("agent_chat.memories_used_none")
      : lines.length === 1
        ? t("agent_chat.memories_used_one")
        : fill(t("agent_chat.memories_used_many"), { n: lines.length });
  if (lines.length === 0) {
    return (
      <p
        data-testid="memories-used"
        data-count="0"
        className="self-end pr-1 text-xs text-muted-foreground"
      >
        {label}
      </p>
    );
  }
  return (
    <details
      data-testid="memories-used"
      data-count={String(lines.length)}
      className="group self-end max-w-[85%] pr-1 text-xs text-muted-foreground"
    >
      <summary className="flex cursor-pointer list-none items-center justify-end gap-1 rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden
          className="h-3 w-3 shrink-0 transition-transform group-open:rotate-90"
        />
        {label}
      </summary>
      <ul data-testid="memories-used-list" className="mt-1 space-y-0.5 text-left leading-snug">
        {lines.map((line, index) => (
          <li key={`${index}:${line}`} className="whitespace-pre-wrap break-words">
            {line}
          </li>
        ))}
      </ul>
    </details>
  );
}
