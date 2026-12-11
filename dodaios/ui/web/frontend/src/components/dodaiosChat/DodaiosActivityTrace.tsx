import { memo, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Loader2 } from "lucide-react";

import type { ToolBlock } from "@/components/agentchat/reduce";
import { cn } from "@/lib/utils";

interface StepPresentation {
  verb: string;
  target: string;
  requestText: string | null;
  descriptionText: string | null;
  resultText: string | null;
  running: boolean;
  isError: boolean;
  isAgent: boolean;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function firstString(obj: Record<string, unknown> | null, keys: string[]): string | null {
  if (!obj) return null;
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === "string" && val.trim()) return val.trim();
  }
  return null;
}

function formatInputPayload(input: unknown): string | null {
  if (input === null || input === undefined) return null;
  if (typeof input === "string") return input.trim() || null;
  try {
    const json = JSON.stringify(input, null, 2);
    if (!json || json === "{}" || json === "[]") return null;
    return json;
  } catch {
    return null;
  }
}

function presentToolBlock(tool: ToolBlock): StepPresentation {
  const input = asRecord(tool.input);
  const rawName = tool.name || "action";
  const shortName = rawName.includes("__") ? rawName.split("__").pop() ?? rawName : rawName;
  const lower = shortName.toLowerCase();
  const running = tool.output === null && !tool.isError && (!tool.subagent || tool.subagent.status === "running");

  const descriptionText =
    tool.subagent?.prompt?.trim() ||
    firstString(input, ["description", "prompt", "task", "query", "instruction", "message", "command"]);

  const targetFromInput =
    tool.subagent?.description?.trim() ||
    firstString(input, ["title", "subject", "skill", "file_path", "path", "url", "agent", "name", "query", "command"]);

  let verb = "Ran";
  let target = targetFromInput || shortName;
  let isAgent = Boolean(tool.subagent);

  if (tool.subagent || /spawn|agent|delegate|subagent/.test(lower)) {
    verb = "Spawned agent";
    isAgent = true;
    target = tool.subagent?.description || targetFromInput || shortName;
  } else if (/skill/.test(lower)) {
    verb = "Loaded skill";
    target = targetFromInput || shortName;
  } else if (/read|view|open|cat|get_file/.test(lower)) {
    verb = "Read";
    target = targetFromInput || shortName;
  } else if (/write|edit|patch|update_file|create_file/.test(lower)) {
    verb = "Edited";
    target = targetFromInput || shortName;
  } else if (/search|grep|find|glob|web/.test(lower)) {
    verb = "Searched";
    target = targetFromInput || shortName;
  } else if (/task/.test(lower)) {
    verb = /start/.test(lower) ? "Started task" : "Added task";
    target = targetFromInput || shortName;
  } else if (/bash|shell|exec|run_command|terminal/.test(lower)) {
    verb = "Ran command";
    target = targetFromInput || shortName;
  } else {
    verb = shortName.replace(/[_-]+/g, " ");
    target = targetFromInput ?? "";
  }

  const requestText = descriptionText ? null : formatInputPayload(tool.input);
  const resultText =
    tool.subagent?.summary?.trim() ||
    (typeof tool.output === "string" && tool.output.trim() ? tool.output.trim() : null);

  return {
    verb,
    target,
    requestText,
    descriptionText,
    resultText,
    running,
    isError: tool.isError,
    isAgent,
  };
}

/** Build a calm one-line summary for collapsed tool activity. */
export function summarizeActivity(tools: readonly ToolBlock[], live: boolean): string {
  const total = tools.length;
  if (total === 0) return "";

  let agents = 0;
  let runningCount = 0;
  for (const tool of tools) {
    const p = presentToolBlock(tool);
    if (p.isAgent) agents += 1;
    if (p.running) runningCount += 1;
  }

  const actions = total - agents;
  const parts: string[] = [];

  if (live && runningCount > 0) {
    parts.push(`Running ${runningCount} ${runningCount === 1 ? "action" : "actions"}`);
    const done = total - runningCount;
    if (done > 0) parts.push(`${done} completed`);
    return parts.join(", ");
  }

  if (actions > 0) {
    parts.push(`Ran ${actions} ${actions === 1 ? "action" : "actions"}`);
  }
  if (agents > 0) {
    parts.push(`spawned ${agents} ${agents === 1 ? "agent" : "agents"}`);
  }

  if (parts.length === 0) {
    return `Ran ${total} ${total === 1 ? "step" : "steps"}`;
  }

  // Capitalize first clause cleanly.
  const joined = parts.join(", ");
  return joined.charAt(0).toUpperCase() + joined.slice(1);
}

export interface DodaiosActivityTraceProps {
  tools: readonly ToolBlock[];
  live?: boolean;
  defaultOpen?: boolean;
  className?: string;
}

/**
 * Dedicated Dodaios tool / agent / API activity disclosure.
 *
 * - Collapsed: subtle muted gray clickable summary row (e.g.
 *   "Ran 6 actions, spawned 2 agents >").
 * - Expanded: clean stacked dark bordered list of steps; clicking any step
 *   with details expands an inline Request / Description / Result panel.
 */
export const DodaiosActivityTrace = memo(function DodaiosActivityTrace({
  tools,
  live = false,
  defaultOpen = false,
  className,
}: DodaiosActivityTraceProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});

  const summary = useMemo(() => summarizeActivity(tools, live), [tools, live]);
  const rows = useMemo(
    () =>
      tools.map((tool) => ({
        tool,
        presentation: presentToolBlock(tool),
      })),
    [tools],
  );

  if (tools.length === 0) return null;

  const toggleStep = (callId: string) => {
    setExpandedSteps((prev) => ({ ...prev, [callId]: !prev[callId] }));
  };

  return (
    <div className={cn("my-2", className)} data-testid="dodaios-activity-trace">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        data-testid="dodaios-activity-toggle"
        className="dodaios-trace-trigger"
      >
        <span className="truncate">{summary}</span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden />
        )}
      </button>

      {open && (
        <div className="dodaios-activity-card" data-testid="dodaios-activity-panel">
          {rows.map(({ tool, presentation }) => {
            const hasDetails = Boolean(
              presentation.descriptionText || presentation.requestText || presentation.resultText,
            );
            const isStepOpen = Boolean(expandedSteps[tool.callId]);

            return (
              <div
                key={tool.callId}
                className="dodaios-activity-row"
                data-testid={`dodaios-activity-step-${tool.callId}`}
              >
                <button
                  type="button"
                  disabled={!hasDetails}
                  data-expandable={hasDetails ? "true" : "false"}
                  aria-expanded={hasDetails ? isStepOpen : undefined}
                  onClick={() => {
                    if (hasDetails) toggleStep(tool.callId);
                  }}
                  className="dodaios-activity-row-btn"
                >
                  {presentation.running && (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" aria-hidden />
                  )}
                  <span className="shrink-0 text-muted-foreground">{presentation.verb}</span>
                  {presentation.target && (
                    <span
                      className={cn(
                        "min-w-0 truncate font-medium",
                        presentation.isError ? "text-destructive" : "text-foreground/90",
                      )}
                    >
                      {presentation.target}
                    </span>
                  )}
                  {hasDetails && (
                    <span className="ml-auto inline-flex shrink-0 items-center text-muted-foreground/75">
                      {isStepOpen ? (
                        <ChevronDown className="h-3.5 w-3.5" aria-hidden />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" aria-hidden />
                      )}
                    </span>
                  )}
                </button>

                {hasDetails && isStepOpen && (
                  <div
                    className="dodaios-activity-detail"
                    data-testid={`dodaios-activity-detail-${tool.callId}`}
                  >
                    {(presentation.descriptionText || presentation.requestText) && (
                      <div className={presentation.resultText ? "mb-3" : undefined}>
                        <div className="dodaios-activity-detail-label">Request</div>
                        {presentation.descriptionText ? (
                          <>
                            <div className="text-[11px] text-muted-foreground/80">Description</div>
                            <pre className="dodaios-activity-detail-pre mt-0.5">
                              {presentation.descriptionText}
                            </pre>
                          </>
                        ) : (
                          <pre className="dodaios-activity-detail-pre mt-0.5">
                            {presentation.requestText}
                          </pre>
                        )}
                      </div>
                    )}

                    {presentation.resultText && (
                      <div>
                        <div
                          className={cn(
                            "dodaios-activity-detail-label",
                            presentation.isError && "text-destructive",
                          )}
                        >
                          {presentation.isError ? "Error" : "Result"}
                        </div>
                        <pre className="dodaios-activity-detail-pre mt-0.5">
                          {presentation.resultText}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
});
