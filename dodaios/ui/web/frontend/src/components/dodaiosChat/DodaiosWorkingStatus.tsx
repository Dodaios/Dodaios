import { memo, useMemo } from "react";

import type { ToolBlock, TurnBlock } from "@/components/agentchat/reduce";
import { PetMark } from "@/components/pets/PetMark";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

type Translator = (key: string) => string;

function translateOr(t: Translator, key: string, fallback: string): string {
  const value = t(key);
  return !value || value === key ? fallback : value;
}

function formatServiceName(raw: string): string {
  return raw
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function clipLabel(text: string, maxLen = 56): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).trimEnd()}…`;
}

function isToolRunning(tool: ToolBlock): boolean {
  return (
    tool.output === null &&
    !tool.isError &&
    (!tool.subagent || tool.subagent.status === "running")
  );
}

function labelForRunningTool(tool: ToolBlock, t: Translator): string {
  if (tool.subagent?.activity?.trim()) {
    return clipLabel(tool.subagent.activity);
  }
  if (tool.subagent?.description?.trim()) {
    return clipLabel(tool.subagent.description);
  }

  const rawName = tool.name || "";
  const parts = rawName.split("__");
  const servicePrefix = parts.length > 1 ? parts[0] : null;
  const shortName = parts[parts.length - 1] ?? rawName;
  const lower = shortName.toLowerCase();

  if (/search|grep|find|glob|web|browse|lookup/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_search", "Searching…");
  }
  if (/read|view|open|cat|get_file|fetch|download/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_read", "Reading…");
  }
  if (/edit|patch|update_file|replace/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_edit", "Editing…");
  }
  if (/write|create_file|save/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_write", "Creating files…");
  }
  if (/list|ls|dir|tree/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_list", "Listing files…");
  }
  if (/bash|shell|exec|run_command|terminal|powershell|cmd/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_command", "Running command…");
  }
  if (/memory|remember|recall|dodaios_doc|soul|note/.test(lower)) {
    return translateOr(t, "work_trace.live_activity_memory", "Updating memory…");
  }
  if (servicePrefix && servicePrefix.toLowerCase() !== "dodaios" && servicePrefix.toLowerCase() !== "mcp") {
    const template = translateOr(t, "work_trace.live_integration_used", "Using {service}");
    return template.replace("{service}", formatServiceName(servicePrefix));
  }
  return translateOr(t, "work_trace.live_activity_tools", "Working…");
}

/**
 * Derive a single calm, localized live status line from the currently running
 * turn's blocks without ever exposing raw reasoning dumps or tool traces.
 */
export function resolveLiveStatusLabel(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
): string {
  if (!blocks || blocks.length === 0) {
    return translateOr(t, "work_trace.thinking", "Thinking…");
  }

  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.kind === "tool" && isToolRunning(block)) {
      return labelForRunningTool(block, t);
    }
  }

  const last = blocks[blocks.length - 1];
  if (last.kind === "reasoning") {
    return translateOr(t, "work_trace.thinking", "Thinking…");
  }
  if (last.kind === "tool") {
    return translateOr(t, "work_trace.working", "Working…");
  }

  return translateOr(t, "work_trace.thinking", "Thinking…");
}

export interface DodaiosWorkingStatusProps {
  /** Ordered blocks of the currently running turn. */
  blocks?: readonly TurnBlock[];
  /** Explicit override label (e.g. while awaiting turn start). */
  label?: string;
  className?: string;
  testId?: string;
}

/**
 * Single-line live working indicator for Dodaios Chat:
 * animated Dodaios mascot on the left + smooth shimmering activity label on the right.
 * Replaces persistent reasoning/action trace accordions with a clean chat presence.
 */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  label,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const statusText = useMemo(
    () => (label && label.trim() ? label.trim() : resolveLiveStatusLabel(blocks, t)),
    [blocks, label, t],
  );

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      className={cn("dodaios-working-status", className)}
    >
      <span className="dodaios-working-avatar" aria-hidden>
        <PetMark size={20} state="working" />
      </span>
      <span className="dodaios-status-shimmer" data-testid="dodaios-working-label">
        {statusText}
      </span>
    </div>
  );
});
