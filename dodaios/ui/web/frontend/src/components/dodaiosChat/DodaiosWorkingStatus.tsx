import { memo, useMemo } from "react";

import type { ToolBlock, TurnBlock } from "@/components/agentchat/reduce";
import { PetMark } from "@/components/pets/PetMark";
import { useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import { cn } from "@/lib/utils";

type Translator = (key: string) => string;

export type ActivityMotionKind = "thinking" | "searching" | "working" | "talking" | "error";

export interface LiveStatusPresentation {
  label: string;
  petState: PetState;
  motionKind: ActivityMotionKind;
}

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

function presentationForRunningTool(tool: ToolBlock, t: Translator): LiveStatusPresentation {
  const rawName = tool.name || "";
  const parts = rawName.split("__");
  const servicePrefix = parts.length > 1 ? parts[0] : null;
  const shortName = parts[parts.length - 1] ?? rawName;
  const lower = shortName.toLowerCase();

  if (tool.subagent?.activity?.trim()) {
    const isSearch = /search|find|scan|browse|such/i.test(tool.subagent.activity);
    return {
      label: clipLabel(tool.subagent.activity),
      petState: isSearch ? "searching" : "working",
      motionKind: isSearch ? "searching" : "working",
    };
  }
  if (tool.subagent?.description?.trim()) {
    const isSearch = /search|find|scan|browse|such/i.test(tool.subagent.description);
    return {
      label: clipLabel(tool.subagent.description),
      petState: isSearch ? "searching" : "working",
      motionKind: isSearch ? "searching" : "working",
    };
  }

  if (/search|grep|find|glob|web|browse|lookup/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_search", "Searching…"),
      petState: "searching",
      motionKind: "searching",
    };
  }
  if (/list|ls|dir|tree/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_list", "Listing files…"),
      petState: "searching",
      motionKind: "searching",
    };
  }
  if (/read|view|open|cat|get_file|fetch|download/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_read", "Reading…"),
      petState: "working",
      motionKind: "working",
    };
  }
  if (/edit|patch|update_file|replace/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_edit", "Editing…"),
      petState: "working",
      motionKind: "working",
    };
  }
  if (/write|create_file|save/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_write", "Creating files…"),
      petState: "working",
      motionKind: "working",
    };
  }
  if (/bash|shell|exec|run_command|terminal|powershell|cmd/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_command", "Running command…"),
      petState: "working",
      motionKind: "working",
    };
  }
  if (/memory|remember|recall|dodaios_doc|soul|note/.test(lower)) {
    return {
      label: translateOr(t, "work_trace.live_activity_memory", "Updating memory…"),
      petState: "thinking",
      motionKind: "thinking",
    };
  }
  if (servicePrefix && servicePrefix.toLowerCase() !== "dodaios" && servicePrefix.toLowerCase() !== "mcp") {
    const template = translateOr(t, "work_trace.live_integration_used", "Using {service}");
    return {
      label: template.replace("{service}", formatServiceName(servicePrefix)),
      petState: "working",
      motionKind: "working",
    };
  }
  return {
    label: translateOr(t, "work_trace.live_activity_tools", "Working…"),
    petState: "working",
    motionKind: "working",
  };
}

/**
 * Derive both the calm localized status line and the matching Dodaios Pet
 * animation state from the currently running turn's blocks.
 */
export function resolveLiveStatus(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
): LiveStatusPresentation {
  if (!blocks || blocks.length === 0) {
    return {
      label: translateOr(t, "work_trace.thinking", "Thinking…"),
      petState: "thinking",
      motionKind: "thinking",
    };
  }

  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.kind === "tool" && isToolRunning(block)) {
      return presentationForRunningTool(block, t);
    }
  }

  const last = blocks[blocks.length - 1];
  if (last.kind === "text" && last.text.trim().length > 0) {
    return {
      label: translateOr(t, "agent_chat.live_reply", "Writing…"),
      petState: "talking",
      motionKind: "talking",
    };
  }
  if (last.kind === "tool" && last.isError) {
    return {
      label: translateOr(t, "work_trace.working", "Working…"),
      petState: "error",
      motionKind: "error",
    };
  }
  if (last.kind === "tool") {
    return {
      label: translateOr(t, "work_trace.working", "Working…"),
      petState: "working",
      motionKind: "working",
    };
  }

  return {
    label: translateOr(t, "work_trace.thinking", "Thinking…"),
    petState: "thinking",
    motionKind: "thinking",
  };
}

/** Convenience wrapper returning just the localized status string. */
export function resolveLiveStatusLabel(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
): string {
  return resolveLiveStatus(blocks, t).label;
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
 * bare, larger animated Dodaios Pet on the left (no circular frame) +
 * smooth shimmering activity label on the right.
 */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  label,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const status = useMemo(() => {
    const resolved = resolveLiveStatus(blocks, t);
    if (label && label.trim()) {
      return { ...resolved, label: label.trim() };
    }
    return resolved;
  }, [blocks, label, t]);

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      data-activity-kind={status.motionKind}
      className={cn("dodaios-working-status", className)}
    >
      <span
        className="dodaios-working-pet"
        data-activity-kind={status.motionKind}
        aria-hidden
      >
        <PetMark size={36} state={status.petState} />
      </span>
      <span className="dodaios-status-shimmer" data-testid="dodaios-working-label">
        {status.label}
      </span>
    </div>
  );
});
