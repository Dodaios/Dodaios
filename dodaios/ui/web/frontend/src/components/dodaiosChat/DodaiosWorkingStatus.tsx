import { memo, useContext, useEffect, useMemo, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { activityOf, type Activity } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { ReasoningBlock, ToolBlock, TurnBlock, TurnItem, WaitingAgent } from "@/components/agentchat/reduce";
import { PetMark } from "@/components/pets/PetMark";
import {
  isWaitingForAgentsText,
  petStateForBlocks,
  petStateForTurn,
} from "@/components/pets/dodaiosPetState";
import { useWorkingAct, workCueForToolName, type WorkActivityCue } from "@/components/pets/petWorking";
import { useActivePet } from "@/hooks/usePets";
import { useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import { cn } from "@/lib/utils";

type Translator = (key: string) => string;

export type ActivityMotionKind = PetState;

export interface ResolveLiveStatusOptions {
  /** Full turn item when available, so waitingOn / background state matches the side panel. */
  turn?: TurnItem;
  /** Optional explicit background wait targets when no TurnItem is provided. */
  waitingOn?: readonly string[];
  /** Paced activity matching `usePacedActivity(activityOf(turn))` in the side panel. */
  pacedActivity?: Activity | null;
}

export interface LiveStatusPresentation {
  label: string;
  petState: PetState;
  motionKind: ActivityMotionKind;
  /** True when the label is a generic fallback that benefits from gentle phase cycling. */
  isGenericThinking?: boolean;
}

const THINK_PHASE_KEYS = [
  "work_trace.status_think_1",
  "work_trace.status_think_2",
  "work_trace.status_think_3",
  "work_trace.status_think_4",
] as const;

const THINK_PHASE_FALLBACKS = [
  "Thinking it through",
  "Checking the context",
  "Working out the next step",
  "Putting the answer together",
] as const;

const PHASE_CYCLE_MS = 3200;

function translateOr(t: Translator, key: string, fallback: string): string {
  const value = t(key);
  return !value || value === key ? fallback : value;
}

function formatTemplate(t: Translator, key: string, fallback: string, target: string): string {
  return translateOr(t, key, fallback).replace("{target}", target);
}

function formatServiceName(raw: string): string {
  return raw
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function clipLabel(text: string, maxLen = 54): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).trimEnd()}…`;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function firstString(obj: Record<string, unknown> | null, keys: readonly string[]): string | null {
  if (!obj) return null;
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === "string" && val.trim()) return val.trim();
  }
  return null;
}

function basenameOf(rawPath: string): string {
  const clean = rawPath.replace(/[\\/]+$/, "");
  const parts = clean.split(/[\\/]/);
  return parts[parts.length - 1] || clean;
}

function hostOf(rawUrl: string): string {
  try {
    return new URL(rawUrl).hostname.replace(/^www\./, "");
  } catch {
    return clipLabel(rawUrl, 32);
  }
}

function conciseCommand(rawCmd: string): string {
  const firstLine = rawCmd.split(/\r?\n/)[0]?.trim() ?? "";
  // Strip leading PowerShell/shell cd/Set-Location noise if chained
  const segment = firstLine.split(/[;&|]/).map((s) => s.trim()).find(Boolean) ?? firstLine;
  const words = segment.split(/\s+/).slice(0, 3).join(" ");
  return clipLabel(words, 34);
}

function conciseEndpoint(rawEndpoint: string): string {
  const clean = rawEndpoint.replace(/^\/?api\/v\d+\//i, "").replace(/[_-]+/g, " ").trim();
  const parts = clean.split("/").filter(Boolean);
  return clipLabel(parts.slice(0, 2).join(" ") || clean, 32);
}

function isCleanShortSummary(text: string): boolean {
  if (text.includes("\n") || text.includes("```") || text.startsWith("{") || text.startsWith("[")) {
    return false;
  }
  return text.length >= 3 && text.length <= 68;
}

function isToolRunning(tool: ToolBlock): boolean {
  return (
    tool.output === null &&
    !tool.isError &&
    (!tool.subagent || tool.subagent.status === "running")
  );
}

/**
 * Extract the latest concise topic headline from reasoning blocks (e.g. bold
 * step headings like "**Checking installed coding agents**"). Never returns
 * raw multi-paragraph chain-of-thought dumps.
 */
export function extractReasoningHeadline(blocks: readonly TurnBlock[]): string | null {
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.kind !== "reasoning") continue;
    const headline = headlineFromReasoningBlock(block);
    if (headline) return headline;
  }
  return null;
}

function headlineFromReasoningBlock(block: ReasoningBlock): string | null {
  const raw = (block.text || "").trim();
  if (!raw) return null;

  // Prefer the latest markdown bold heading (**...**), which Gemini / OpenAI /
  // Anthropic models emit as concise step summaries.
  const boldMatches = Array.from(raw.matchAll(/\*\*([^*\r\n]{3,72})\*\*/g));
  if (boldMatches.length > 0) {
    const latest = boldMatches[boldMatches.length - 1][1]
      .replace(/[:.…]+$/, "")
      .replace(/\s+/g, " ")
      .trim();
    if (latest && !latest.startsWith("{") && !latest.startsWith("[")) {
      return clipLabel(latest, 54);
    }
  }

  // Fallback: if the reasoning block itself is a single short clean line.
  const lines = raw
    .split(/\r?\n/)
    .map((l) => l.replace(/^[-*•#>\s]+/, "").replace(/\*\*/g, "").trim())
    .filter(Boolean);
  if (lines.length === 1 && isCleanShortSummary(lines[0])) {
    return clipLabel(lines[0].replace(/[:.]+$/, ""), 54);
  }

  return null;
}

function labelForRunningTool(tool: ToolBlock, t: Translator): string {
  if (tool.subagent?.activity?.trim()) {
    return clipLabel(tool.subagent.activity);
  }
  if (tool.subagent?.description?.trim()) {
    return clipLabel(tool.subagent.description);
  }

  const input = asRecord(tool.input);
  const rawName = tool.name || "";
  const parts = rawName.split("__");
  const servicePrefix = parts.length > 1 ? parts[0] : null;
  const shortName = parts[parts.length - 1] ?? rawName;
  const lower = shortName.toLowerCase();

  // Explicit human-written summary fields win right away (e.g. toolSummary, description, title).
  const explicitSummary = firstString(input, ["toolSummary", "summary", "description", "title", "subject"]);
  if (explicitSummary && isCleanShortSummary(explicitSummary)) {
    return clipLabel(explicitSummary);
  }

  if (/search|grep|find|glob|web|lookup/.test(lower)) {
    const query = firstString(input, ["query", "pattern", "q", "term", "regex"]);
    if (query) {
      return formatTemplate(t, "work_trace.status_searching_target", "Searching {target}", clipLabel(query, 32));
    }
    return translateOr(t, "work_trace.live_activity_search", "Searching…");
  }

  if (/list|ls|dir|tree/.test(lower)) {
    const dir = firstString(input, ["path", "directory", "dir", "folder"]);
    if (dir) {
      return formatTemplate(t, "work_trace.status_browsing_target", "Scanning {target}", clipLabel(basenameOf(dir), 32));
    }
    return translateOr(t, "work_trace.live_activity_list", "Listing files…");
  }

  if (/read|view|open|cat|get_file/.test(lower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    if (file) {
      return formatTemplate(t, "work_trace.status_reading_target", "Reading {target}", clipLabel(basenameOf(file), 32));
    }
    return translateOr(t, "work_trace.live_activity_read", "Reading…");
  }

  if (/edit|patch|update_file|replace/.test(lower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    if (file) {
      return formatTemplate(t, "work_trace.status_editing_target", "Editing {target}", clipLabel(basenameOf(file), 32));
    }
    return translateOr(t, "work_trace.live_activity_edit", "Editing…");
  }

  if (/write|create_file|save/.test(lower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    if (file) {
      return formatTemplate(t, "work_trace.status_creating_target", "Creating {target}", clipLabel(basenameOf(file), 32));
    }
    return translateOr(t, "work_trace.live_activity_write", "Creating files…");
  }

  if (/fetch|download|browse|navigate|url/.test(lower)) {
    const url = firstString(input, ["url", "href", "uri"]);
    if (url) {
      return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", hostOf(url));
    }
    return translateOr(t, "work_trace.live_activity_read", "Reading…");
  }

  if (/bash|shell|exec|run_command|terminal|powershell|cmd/.test(lower)) {
    const cmd = firstString(input, ["command", "CommandLine", "cmd", "script"]);
    if (cmd) {
      return formatTemplate(t, "work_trace.status_running_target", "Running {target}", conciseCommand(cmd));
    }
    return translateOr(t, "work_trace.live_activity_command", "Running command…");
  }

  if (/dodaios_api/.test(lower)) {
    const endpoint = firstString(input, ["endpoint", "path", "action", "operation", "route"]);
    if (endpoint) {
      return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", conciseEndpoint(endpoint));
    }
  }

  if (/spawn|delegate|agent|worker/.test(lower)) {
    const role = firstString(input, ["role", "agent", "task", "goal", "name"]);
    if (role && isCleanShortSummary(role)) {
      return formatTemplate(t, "work_trace.status_agent_target", "Working on {target}", clipLabel(role, 32));
    }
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

function thinkingPhase(t: Translator, phaseIndex: number, petState: PetState): LiveStatusPresentation {
  const idx = ((phaseIndex % THINK_PHASE_KEYS.length) + THINK_PHASE_KEYS.length) % THINK_PHASE_KEYS.length;
  return {
    label: translateOr(t, THINK_PHASE_KEYS[idx], THINK_PHASE_FALLBACKS[idx]),
    petState,
    motionKind: petState,
    isGenericThinking: true,
  };
}

/**
 * Derive both the calm localized status line and the unified Dodaios Pet
 * animation state from the currently running turn's blocks.
 */
export function resolveLiveStatus(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
  options?: ResolveLiveStatusOptions,
): LiveStatusPresentation {
  const effectiveBlocks = blocks ?? options?.turn?.blocks;
  const petState = options?.turn
    ? petStateForTurn(options.turn, options.pacedActivity)
    : petStateForBlocks(effectiveBlocks, options?.waitingOn);

  if (!effectiveBlocks || effectiveBlocks.length === 0) {
    return thinkingPhase(t, phaseIndex, petState);
  }

  // 1. Active running tool with concrete topic/target wins.
  for (let i = effectiveBlocks.length - 1; i >= 0; i -= 1) {
    const block = effectiveBlocks[i];
    if (block.kind === "tool" && isToolRunning(block)) {
      return {
        label: labelForRunningTool(block, t),
        petState,
        motionKind: petState,
      };
    }
  }

  const last = effectiveBlocks[effectiveBlocks.length - 1];

  // 2. Actively streaming text into a bubble.
  if (last.kind === "text" && last.text.trim().length > 0) {
    return {
      label: translateOr(t, "agent_chat.live_reply", "Writing…"),
      petState,
      motionKind: petState,
    };
  }

  // 3. Concise streamed reasoning headline (e.g. "**Checking installed agents**").
  const headline = extractReasoningHeadline(effectiveBlocks);
  if (headline) {
    return {
      label: headline,
      petState,
      motionKind: petState,
    };
  }

  // 4. Recovering right after a failed tool call.
  if (last.kind === "tool" && last.isError) {
    return {
      label: translateOr(t, "work_trace.working", "Working…"),
      petState,
      motionKind: petState,
    };
  }

  // 5. Fallback: rotate calmly through natural localized thinking phrases so
  //    the status never stays frozen on a single generic word.
  return thinkingPhase(t, phaseIndex, petState);
}

/** Convenience wrapper returning just the localized status string. */
export function resolveLiveStatusLabel(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
): string {
  return resolveLiveStatus(blocks, t, phaseIndex).label;
}

/** Resolve the working-act choreography cue for the currently active turn blocks. */
export function resolveWorkCue(
  blocks: readonly TurnBlock[] | undefined,
  motionKind: ActivityMotionKind,
): WorkActivityCue {
  if (motionKind === "talking") return "talking";
  if (motionKind === "error") return "error";
  if (blocks) {
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const block = blocks[i];
      if (block.kind === "tool" && isToolRunning(block)) {
        return workCueForToolName(block.name || "");
      }
    }
  }
  if (motionKind === "searching") return "searching";
  if (motionKind === "thinking") return "thinking";
  return "coding";
}

function WorkingStatusPet({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const client = useContext(QueryClientContext);
  if (!client) {
    return <PetMark size={48} state={petState} />;
  }
  return <WorkingStatusPetWithActs petState={petState} workCue={workCue} />;
}

function WorkingStatusPetWithActs({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const pet = useActivePet();
  const active = petState === "working" || petState === "thinking" || petState === "searching";
  const { act, onActComplete } = useWorkingAct(pet, active, workCue);
  return <PetMark size={48} state={petState} act={act} onActComplete={onActComplete} />;
}

const MAX_WAITING_NAMES_CHARS = 96;
const MAX_SINGLE_AGENT_NAME_CHARS = 48;

/**
 * Format the aggregated "Waiting for agents (N): ..." status line across all
 * active waited-on agents (main turns, parked waits, and parallel side threads).
 */
export function formatWaitingForAgents(agents: readonly WaitingAgent[]): string {
  const count = agents.length;
  const names = agents.map((a) => a.name.trim()).filter(Boolean);
  if (names.length === 0) {
    return `Waiting for agents (${count})`;
  }
  if (names.length === 1) {
    return `Waiting for agents (1): ${clipLabel(names[0], MAX_SINGLE_AGENT_NAME_CHARS)}`;
  }
  const shown: string[] = [];
  let used = 0;
  for (let i = 0; i < names.length; i += 1) {
    const clipped = clipLabel(names[i], MAX_SINGLE_AGENT_NAME_CHARS);
    const sep = shown.length > 0 ? 2 : 0;
    if (shown.length > 0 && used + sep + clipped.length > MAX_WAITING_NAMES_CHARS) {
      const remaining = names.length - shown.length;
      return `Waiting for agents (${count}): ${shown.join(", ")} +${remaining} more`;
    }
    shown.push(clipped);
    used += sep + clipped.length;
  }
  return `Waiting for agents (${count}): ${shown.join(", ")}`;
}
export interface DodaiosWorkingStatusProps {
  /** Ordered blocks of the currently running turn. */
  blocks?: readonly TurnBlock[];
  /** Aggregated delegated agents currently being waited on across the chat. */
  waitingAgents?: readonly WaitingAgent[];
  /** Full turn item when available, for exact parity with the side-panel header pet. */
  turn?: TurnItem;
  /** Explicit override label (e.g. while awaiting turn start). */
  label?: string;
  className?: string;
  testId?: string;
}

/**
 * Single-line live working indicator for Dodaios Chat:
 * bare, pixel-crisp 48px animated Dodaios Pet on the left (no circular frame) +
 * smooth shimmering, topic-aware activity label on the right.
 */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  waitingAgents,
  turn,
  label,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const [phaseIndex, setPhaseIndex] = useState(0);
  const rawActivity = useMemo(
    () => (turn && turn.status === "running" ? activityOf(turn) : null),
    [turn],
  );
  const pacedActivity = usePacedActivity(rawActivity);

  const status = useMemo(() => {
    const resolved = resolveLiveStatus(blocks, t, phaseIndex, {
      turn,
      pacedActivity: turn ? pacedActivity : undefined,
    });
    if (label && label.trim()) {
      const trimmed = label.trim();
      const petState =
        resolved.petState === "thinking" && isWaitingForAgentsText(trimmed)
          ? "working"
          : resolved.petState;
      return { ...resolved, label: trimmed, petState, motionKind: petState, isGenericThinking: false };
    }
    if (waitingAgents && waitingAgents.length > 0) {
      const waitingPet = petStateForBlocks(
        blocks,
        waitingAgents.map((a) => a.name || a.id),
      );
      return {
        label: formatWaitingForAgents(waitingAgents),
        petState: waitingPet,
        motionKind: waitingPet,
        isGenericThinking: false,
      };
    }
    return resolved;
  }, [blocks, label, waitingAgents, pacedActivity, phaseIndex, t, turn]);

  const workCue = useMemo(
    () => resolveWorkCue(blocks, status.motionKind),
    [blocks, status.motionKind],
  );

  useEffect(() => {
    if (!status.isGenericThinking) return;
    const timer = window.setInterval(() => {
      setPhaseIndex((prev) => (prev + 1) % THINK_PHASE_KEYS.length);
    }, PHASE_CYCLE_MS);
    return () => window.clearInterval(timer);
  }, [status.isGenericThinking]);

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
        <WorkingStatusPet petState={status.petState} workCue={workCue} />
      </span>
      <span className="dodaios-status-shimmer" data-testid="dodaios-working-label">
        {status.label}
      </span>
    </div>
  );
});
