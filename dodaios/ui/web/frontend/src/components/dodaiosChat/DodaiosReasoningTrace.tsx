import { memo, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

import type { ReasoningBlock } from "@/components/agentchat/reduce";
import { cn } from "@/lib/utils";

/** Format milliseconds into a concise human duration (e.g. "12s", "4m 13s"). */
export function formatThinkingDuration(durationMs: number | null): string | null {
  if (durationMs === null || !Number.isFinite(durationMs) || durationMs < 0) return null;
  const totalSeconds = Math.max(1, Math.round(durationMs / 1000));
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

/**
 * Extract clean, one-line muted reasoning steps from one or more ReasoningBlocks.
 * Strips markdown bold markers and bullet prefixes so the list reads like calm
 * editorial notes rather than raw markdown.
 */
export function extractReasoningSteps(blocks: readonly ReasoningBlock[]): string[] {
  const steps: string[] = [];
  for (const block of blocks) {
    const raw = (block.text || "").trim();
    if (!raw) continue;
    for (const line of raw.split(/\r?\n/)) {
      const cleaned = line
        .trim()
        .replace(/^[-*•]\s+/, "")
        .replace(/^\*\*([^*]+)\*\*:?\s*/, "$1 ")
        .replace(/\*\*([^*]+)\*\*/g, "$1")
        .replace(/\s+/g, " ")
        .trim();
      if (cleaned) steps.push(cleaned);
    }
  }
  return steps;
}

export interface DodaiosReasoningTraceProps {
  blocks: readonly ReasoningBlock[];
  /** True while the turn or any reasoning block is still streaming. */
  live?: boolean;
  defaultOpen?: boolean;
  className?: string;
}

/**
 * Dedicated Dodaios reasoning disclosure.
 *
 * - Collapsed: muted gray one-line clickable trigger showing either the latest
 *   reasoning headline or "Thought for 12s" with a right chevron.
 * - Expanded: subtle dark bordered card with duration header and concise
 *   one-line muted gray reasoning steps.
 */
export const DodaiosReasoningTrace = memo(function DodaiosReasoningTrace({
  blocks,
  live = false,
  defaultOpen = false,
  className,
}: DodaiosReasoningTraceProps) {
  const [open, setOpen] = useState(defaultOpen);
  const isStreaming = live || blocks.some((b) => b.live);

  const earliestStart = useMemo(() => {
    let min = Number.POSITIVE_INFINITY;
    for (const b of blocks) {
      if (b.startedMs && b.startedMs < min) min = b.startedMs;
    }
    return Number.isFinite(min) ? min : null;
  }, [blocks]);

  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!isStreaming || earliestStart === null) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [isStreaming, earliestStart]);

  const totalDurationMs = useMemo(() => {
    let sum = 0;
    let hasKnown = false;
    for (const b of blocks) {
      if (typeof b.durationMs === "number" && b.durationMs >= 0) {
        sum += b.durationMs;
        hasKnown = true;
      }
    }
    if (hasKnown && !isStreaming) return sum;
    if (earliestStart !== null) return Math.max(0, nowMs - earliestStart);
    return null;
  }, [blocks, isStreaming, earliestStart, nowMs]);

  const steps = useMemo(() => extractReasoningSteps(blocks), [blocks]);
  const durationLabel = formatThinkingDuration(totalDurationMs);
  const thoughtHeading = durationLabel
    ? isStreaming
      ? `Thinking for ${durationLabel}`
      : `Thought for ${durationLabel}`
    : isStreaming
      ? "Thinking…"
      : "Thought";

  // Collapsed summary prefers the latest concise reasoning headline when available,
  // falling back to "Thought for 12s".
  const latestHeadline = steps.length > 0 ? steps[steps.length - 1] : null;
  const triggerLabel =
    latestHeadline && latestHeadline.length <= 92
      ? latestHeadline
      : thoughtHeading;

  if (blocks.length === 0) return null;

  return (
    <div className={cn("my-1", className)} data-testid="dodaios-reasoning-trace">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        data-testid="dodaios-reasoning-toggle"
        className="dodaios-trace-trigger"
      >
        <span className="truncate">{triggerLabel}</span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        )}
      </button>

      {open && (
        <div
          className="dodaios-reasoning-card"
          data-testid="dodaios-reasoning-panel"
        >
          <div
            className="mb-2 text-xs font-medium text-muted-foreground/90"
            data-testid="dodaios-reasoning-duration"
          >
            {thoughtHeading}
          </div>
          {steps.length > 0 ? (
            <div className="flex flex-col gap-1.5" data-testid="dodaios-reasoning-steps">
              {steps.map((step, idx) => (
                <p key={idx} className="dodaios-reasoning-step m-0">
                  {step}
                </p>
              ))}
            </div>
          ) : (
            <p className="dodaios-reasoning-step m-0 italic opacity-75">
              {isStreaming ? "Working through the request…" : "Reasoning details were redacted by the model."}
            </p>
          )}
        </div>
      )}
    </div>
  );
});
