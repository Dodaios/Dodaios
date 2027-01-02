/**
 * Live workspace task dependency graph (DAG) activity panel.
 *
 * Displays each task's execution state, blocked-by dependency badges,
 * ready indicators, produced artifact paths, and prerequisite evidence
 * handoff summaries. Accepts either a live `missionId` (polled via
 * `/api/missions/{id}/dependencies`) or an explicit `tasks` list.
 */
import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock3,
  FileText,
  GitBranch,
  Loader2,
  Lock,
  PlayCircle,
  XCircle,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";

import {
  fetchMissionDependencies,
  missionDependenciesQueryKey,
} from "@/components/missions/api";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { TaskDependencyNode, TaskDependencyStatus } from "@/types/missions";

const POLL_INTERVAL_MS = 5_000;

export interface WorkspaceTaskActivityProps {
  missionId?: string | null;
  tasks?: TaskDependencyNode[];
  className?: string;
}

const STATUS_STYLE: Record<TaskDependencyStatus, string> = {
  pending: "border-border bg-background/50 text-muted-foreground",
  running: "border-primary/40 bg-primary/15 text-primary",
  completed: "border-emerald-500/40 bg-emerald-500/10 text-emerald-400",
  failed: "border-destructive/50 bg-destructive/15 text-destructive",
  cancelled: "border-border bg-muted/40 text-muted-foreground",
};

function StatusIcon({ status }: { status: TaskDependencyStatus }) {
  switch (status) {
    case "completed":
      return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />;
    case "running":
      return <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden="true" />;
    case "failed":
      return <XCircle className="h-3.5 w-3.5 text-destructive" aria-hidden="true" />;
    case "cancelled":
      return <XCircle className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />;
    default:
      return <Clock3 className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />;
  }
}

export function WorkspaceTaskActivity({
  missionId = null,
  tasks: providedTasks,
  className,
}: WorkspaceTaskActivityProps) {
  const t = useT();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const shouldFetch = providedTasks === undefined && Boolean(missionId);
  const query = useQuery({
    queryKey: missionDependenciesQueryKey(missionId),
    queryFn: () => fetchMissionDependencies(missionId as string),
    enabled: shouldFetch,
    refetchInterval: shouldFetch ? POLL_INTERVAL_MS : false,
  });

  const tasks = providedTasks ?? query.data?.tasks ?? [];
  const completedCount = tasks.filter((item) => item.status === "completed").length;

  const toggleHandoff = (taskId: string) => {
    setExpanded((prev) => ({ ...prev, [taskId]: !prev[taskId] }));
  };

  return (
    <section
      aria-label={t("workspace_task_activity.title")}
      data-testid="workspace-task-activity"
      className={cn(
        "rounded-lg border border-border bg-card/60 p-3 text-xs",
        className,
      )}
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-medium text-foreground">
          <GitBranch className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>{t("workspace_task_activity.title")}</span>
        </div>
        {tasks.length > 0 && (
          <span
            data-testid="task-activity-progress"
            className="font-mono text-[11px] text-muted-foreground"
          >
            {fill(t("workspace_task_activity.progress"), {
              completed: completedCount,
              total: tasks.length,
            })}
          </span>
        )}
      </div>

      {shouldFetch && query.isLoading ? (
        <p className="flex items-center gap-1.5 text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          {t("workspace_task_activity.loading")}
        </p>
      ) : shouldFetch && query.isError ? (
        <p className="text-destructive" role="alert">
          {t("workspace_task_activity.load_error")}
        </p>
      ) : tasks.length === 0 ? (
        <p className="text-muted-foreground">{t("workspace_task_activity.empty")}</p>
      ) : (
        <ul className="space-y-2">
          {tasks.map((task) => {
            const isBlocked = task.status === "pending" && task.blocked_by.length > 0;
            const hasHandoff = Boolean(task.prerequisite_handoff?.trim());
            const isOpen = Boolean(expanded[task.task_id]);

            return (
              <li
                key={task.task_id}
                data-testid={`task-dag-node-${task.task_id}`}
                className="rounded-md border border-border/80 bg-background/50 p-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <StatusIcon status={task.status} />
                    <span className="truncate font-medium text-foreground">
                      {task.title || task.task_id}
                    </span>
                    <span className="font-mono text-[10px] text-muted-foreground">
                      {task.task_id}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {task.assigned_runner && (
                      <span className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                        {task.assigned_runner}
                      </span>
                    )}
                    {task.is_ready && (
                      <span
                        data-testid={`task-ready-${task.task_id}`}
                        className="inline-flex items-center gap-1 rounded border border-sky-500/40 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-300"
                      >
                        <PlayCircle className="h-3 w-3" aria-hidden="true" />
                        {t("workspace_task_activity.ready")}
                      </span>
                    )}
                    <span
                      className={cn(
                        "rounded border px-1.5 py-0.5 text-[10px] font-medium",
                        STATUS_STYLE[task.status],
                      )}
                    >
                      {t(`workspace_task_activity.status.${task.status}`)}
                    </span>
                  </div>
                </div>

                {isBlocked && (
                  <div
                    data-testid={`task-blocked-${task.task_id}`}
                    className="mt-1.5 flex flex-wrap items-center gap-1 text-[11px] text-warning"
                  >
                    <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>{t("workspace_task_activity.blocked_by")}</span>
                    {task.blocked_by.map((depId) => (
                      <span
                        key={depId}
                        className="rounded border border-warning/40 bg-warning/10 px-1.5 py-0.5 font-mono text-[10px]"
                      >
                        {depId}
                      </span>
                    ))}
                  </div>
                )}

                {task.failed_upstream.length > 0 && (
                  <div className="mt-1 flex items-center gap-1 text-[11px] text-destructive">
                    <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>
                      {fill(t("workspace_task_activity.failed_upstream"), {
                        deps: task.failed_upstream.join(", "),
                      })}
                    </span>
                  </div>
                )}

                {task.summary && (
                  <p className="mt-1.5 text-muted-foreground">{task.summary}</p>
                )}

                {task.artifacts.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap items-center gap-1">
                    {task.artifacts.map((artifact) => (
                      <span
                        key={artifact}
                        className="inline-flex items-center gap-1 rounded border border-border bg-card px-1.5 py-0.5 font-mono text-[10px] text-foreground"
                      >
                        <FileText className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                        {artifact}
                      </span>
                    ))}
                  </div>
                )}

                {hasHandoff && (
                  <div className="mt-2 border-t border-border/60 pt-1.5">
                    <button
                      type="button"
                      onClick={() => toggleHandoff(task.task_id)}
                      data-testid={`task-handoff-toggle-${task.task_id}`}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground hover:text-foreground"
                    >
                      {isOpen ? (
                        <ChevronDown className="h-3 w-3" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3 w-3" aria-hidden="true" />
                      )}
                      {t("workspace_task_activity.handoff_label")}
                    </button>
                    {isOpen && (
                      <pre
                        data-testid={`task-handoff-body-${task.task_id}`}
                        className="mt-1.5 whitespace-pre-wrap rounded border border-border/60 bg-card/80 p-2 font-mono text-[11px] text-muted-foreground"
                      >
                        {task.prerequisite_handoff}
                      </pre>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
