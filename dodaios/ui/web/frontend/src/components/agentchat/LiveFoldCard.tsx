import { useMemo, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, CircleMinus, FileEdit, Loader2, Wrench, XCircle } from "lucide-react";

import type { ToolBlock, TurnItem } from "./reduce";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

const EDIT_TOOL_RE =
  /(?:edit|write|patch|create_file|str_replace|replace_file|modify|update_file|notebook_edit|multi_edit|apply_patch)/i;

const FILE_PATH_KEYS = ["file_path", "path", "target_file", "filename", "file", "AbsolutePath", "TargetFile"] as const;

export interface TurnWorkSummary {
  totalTools: number;
  runningTools: number;
  failedTools: number;
  editedFiles: string[];
  activeLabel: string;
  toolSteps: { callId: string; name: string; status: "running" | "done" | "error" | "stopped" }[];
}

function extractFilePathsFromInput(input: unknown): string[] {
  if (!input || typeof input !== "object") return [];
  const rec = input as Record<string, unknown>;
  const found: string[] = [];
  for (const key of FILE_PATH_KEYS) {
    const val = rec[key];
    if (typeof val === "string" && val.trim()) {
      found.push(val.trim());
    }
  }
  if (Array.isArray(rec.files)) {
    for (const item of rec.files) {
      if (typeof item === "string" && item.trim()) found.push(item.trim());
      else if (item && typeof item === "object") {
        found.push(...extractFilePathsFromInput(item));
      }
    }
  }
  return found;
}

function fileBasename(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/**
 * Summarize a turn's live tool executions and edited files in a runner-agnostic way.
 */
export function summarizeTurnWork(turn: TurnItem): TurnWorkSummary {
  const editedSet = new Set<string>();
  const toolSteps: TurnWorkSummary["toolSteps"] = [];
  let runningTools = 0;
  let failedTools = 0;
  let activeLabel = "";

  for (const block of turn.blocks) {
    if (block.kind === "reasoning" && block.live && !activeLabel) {
      activeLabel = block.text.slice(0, 80) || "thinking";
      continue;
    }
    if (block.kind !== "tool") continue;
    const tool: ToolBlock = block;
    const isRunning = tool.output === null && tool.abandonedMs === undefined && !tool.isError && turn.status === "running";
    const status = tool.isError ? "error" : isRunning ? "running" : tool.output === null ? "stopped" : "done";
    if (isRunning) {
      runningTools += 1;
      activeLabel = turn.toolTitles?.[tool.callId] || tool.name;
    }
    if (tool.isError) failedTools += 1;
    toolSteps.push({ callId: tool.callId, name: turn.toolTitles?.[tool.callId] || tool.name, status });

    if (EDIT_TOOL_RE.test(tool.name)) {
      for (const path of extractFilePathsFromInput(tool.input)) {
        editedSet.add(path);
      }
    }
  }

  return {
    totalTools: toolSteps.length,
    runningTools,
    failedTools,
    editedFiles: Array.from(editedSet),
    activeLabel,
    toolSteps,
  };
}

export interface LiveFoldCardProps {
  turn: TurnItem;
  defaultOpen?: boolean;
  className?: string;
}

/**
 * Collapsible live-work and edited-files summary card for active or finished turns.
 */
export function LiveFoldCard({ turn, defaultOpen = false, className }: LiveFoldCardProps) {
  const t = useT();
  const [open, setOpen] = useState(defaultOpen);
  const summary = useMemo(() => summarizeTurnWork(turn), [turn]);

  if (summary.totalTools === 0 && summary.editedFiles.length === 0) {
    return null;
  }

  const isLive = turn.status === "running";

  return (
    <div
      data-testid="live-fold-card"
      data-status={turn.status}
      className={cn(
        "mb-2 rounded-xl border border-border bg-card/80 text-xs",
        className,
      )}
    >
      <button
        type="button"
        data-testid="live-fold-toggle"
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-secondary/40"
      >
        <span className="flex min-w-0 items-center gap-2">
          {isLive ? (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-orange-500" aria-hidden />
          ) : summary.failedTools > 0 ? (
            <XCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-500" aria-hidden />
          )}
          <span className="truncate font-medium text-foreground">
            {isLive ? t("agent_chat.live_fold_working") : t("agent_chat.live_fold_summary")}
            {isLive && summary.activeLabel ? ` · ${summary.activeLabel}` : ""}
          </span>
        </span>
        <span className="flex shrink-0 items-center gap-2 text-muted-foreground">
          {summary.totalTools > 0 && (
            <span data-testid="live-fold-tool-count" className="inline-flex items-center gap-1 tabular-nums">
              <Wrench className="h-3 w-3" aria-hidden />
              {summary.totalTools} {t("agent_chat.live_fold_tools")}
            </span>
          )}
          {summary.editedFiles.length > 0 && (
            <span data-testid="live-fold-file-count" className="inline-flex items-center gap-1 tabular-nums">
              <FileEdit className="h-3 w-3" aria-hidden />
              {summary.editedFiles.length} {t("agent_chat.live_fold_files_edited")}
            </span>
          )}
          {open ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden />
          )}
        </span>
      </button>

      {open && (
        <div
          data-testid="live-fold-body"
          className="flex flex-col gap-2 border-t border-border px-3 py-2"
        >
          {summary.editedFiles.length > 0 && (
            <div className="flex flex-wrap gap-1.5" data-testid="live-fold-edited-files">
              {summary.editedFiles.map((filePath) => (
                <span
                  key={filePath}
                  title={filePath}
                  className="inline-flex items-center gap-1 rounded-md bg-secondary px-2 py-0.5 font-mono text-[11px] text-foreground"
                >
                  <FileEdit className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden />
                  <span>{fileBasename(filePath)}</span>
                </span>
              ))}
            </div>
          )}

          {summary.toolSteps.length > 0 && (
            <ul className="flex flex-col gap-1" data-testid="live-fold-steps">
              {summary.toolSteps.slice(-6).map((step) => (
                <li key={step.callId} className="flex items-center gap-1.5 text-muted-foreground">
                  {step.status === "running" ? (
                    <Loader2 className="h-3 w-3 shrink-0 animate-spin text-orange-500" aria-hidden />
                  ) : step.status === "error" ? (
                    <XCircle className="h-3 w-3 shrink-0 text-destructive" aria-hidden />
                  ) : step.status === "stopped" ? (
                    <CircleMinus className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden />
                  ) : (
                    <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-500" aria-hidden />
                  )}
                  <span className="truncate font-mono text-[11px]">{step.name}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
