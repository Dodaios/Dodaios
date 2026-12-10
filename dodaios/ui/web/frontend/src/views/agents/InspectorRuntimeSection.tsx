import { useMemo } from "react";
import { useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { BrandedSelect, type BrandedSelectOption } from "@/components/ui/select";
import type {
  NetworkPolicy,
  OverviewMetrics,
  RunnerDescriptor,
  WorkspaceMode,
} from "@/lib/agentsApi";
import { tr } from "./agentsFormat";

export interface InspectorRuntimeSectionProps {
  runners: readonly RunnerDescriptor[];
  runnerId: string;
  modelOverride: string;
  workspaceMode: WorkspaceMode;
  repoPath: string;
  networkPolicy: NetworkPolicy;
  overview: OverviewMetrics | null;
  onRunnerChange: (runnerId: string) => void;
  onModelOverrideChange: (value: string) => void;
  onWorkspaceModeChange: (mode: WorkspaceMode) => void;
  onRepoPathChange: (value: string) => void;
  onNetworkPolicyChange: (policy: NetworkPolicy) => void;
}

export function InspectorRuntimeSection({
  runners,
  runnerId,
  modelOverride,
  workspaceMode,
  repoPath,
  networkPolicy,
  overview,
  onRunnerChange,
  onModelOverrideChange,
  onWorkspaceModeChange,
  onRepoPathChange,
  onNetworkPolicyChange,
}: InspectorRuntimeSectionProps) {
  const t = useT();

  const runnerOptions = useMemo<BrandedSelectOption[]>(() => {
    const list: BrandedSelectOption[] = runners.map((r) => ({
      value: r.id,
      label: r.label,
      hint: r.available
        ? r.kind
        : tr(t, "agents.inspector.runner_unavailable", "Unavailable"),
      description: r.unavailable_reason ?? undefined,
      disabled: !r.available && r.id !== runnerId,
    }));
    if (!list.some((opt) => opt.value === runnerId)) {
      list.unshift({ value: runnerId, label: runnerId, hint: "active" });
    }
    return list;
  }, [runners, runnerId, t]);

  const workspaceOptions: BrandedSelectOption[] = [
    { value: "isolated_dir", label: tr(t, "agents.inspector.mode_isolated_dir", "Isolated directory") },
    { value: "git_worktree", label: tr(t, "agents.inspector.mode_git_worktree", "Git worktree") },
    { value: "attached_repo", label: tr(t, "agents.inspector.mode_attached_repo", "Attached repository") },
  ];

  const networkOptions: BrandedSelectOption[] = [
    { value: "default", label: "Default" },
    { value: "limited", label: "Limited" },
    { value: "none", label: "None" },
  ];

  const activeRunner = runners.find((r) => r.id === runnerId) ?? null;
  const unavailableRunners = runners.filter((r) => !r.available);
  const dockerProbe = overview?.environment_probes.container_sandbox ?? null;

  return (
    <div className="space-y-6">
      <section className="space-y-3 rounded-lg border border-border bg-card p-block shadow-rim">
        <div className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.runner_label", "Runner")}
          </span>
          <BrandedSelect
            value={runnerId}
            options={runnerOptions}
            onValueChange={onRunnerChange}
            ariaLabel={tr(t, "agents.inspector.runner_label", "Runner")}
            testId="inspector-runner-select"
          />
        </div>

        {activeRunner && (
          <div className="flex flex-wrap gap-1.5" data-testid="inspector-runner-capabilities">
            {activeRunner.capabilities.streaming && <Badge variant="accent">Streaming</Badge>}
            {activeRunner.capabilities.mid_run_steer && <Badge variant="default">Mid-run steer</Badge>}
            {activeRunner.capabilities.tool_approval && <Badge variant="default">Tool approval</Badge>}
            {activeRunner.capabilities.subthreads && <Badge variant="default">Subthreads</Badge>}
            <Badge variant="outline">{activeRunner.capabilities.cost_metering}</Badge>
          </div>
        )}

        {unavailableRunners.length > 0 && (
          <div className="space-y-1 border-t border-border pt-2 text-xs text-muted-foreground">
            {unavailableRunners.slice(0, 3).map((r) => (
              <div key={r.id} className="flex items-center justify-between gap-2">
                <span className="truncate font-mono" style={{ fontVariantLigatures: "none" }}>
                  {r.label}
                </span>
                <span className="truncate">
                  {r.unavailable_reason ??
                    tr(t, "agents.inspector.runner_unavailable", "Unavailable")}
                </span>
              </div>
            ))}
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="spec-model" className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.model_label", "Model override")}
          </label>
          <Input
            id="spec-model"
            value={modelOverride}
            onChange={(e) => onModelOverrideChange(e.target.value)}
            placeholder={tr(t, "agents.inspector.model_placeholder", "Default runner model")}
            className="font-mono text-sm"
            style={{ fontVariantLigatures: "none" }}
          />
        </div>
      </section>

      <section className="space-y-3 rounded-lg border border-border bg-card p-block shadow-rim">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-foreground-strong">
            {tr(t, "agents.inspector.environment_heading", "Environment")}
          </h2>
          <Badge variant="success">Tier A Local</Badge>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <span className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.inspector.workspace_mode_label", "Workspace mode")}
            </span>
            <BrandedSelect
              value={workspaceMode}
              options={workspaceOptions}
              onValueChange={(v) => onWorkspaceModeChange(v as WorkspaceMode)}
              ariaLabel={tr(t, "agents.inspector.workspace_mode_label", "Workspace mode")}
            />
          </div>
          <div className="space-y-1.5">
            <span className="text-xs font-medium text-muted-foreground">Network policy</span>
            <BrandedSelect
              value={networkPolicy}
              options={networkOptions}
              onValueChange={(v) => onNetworkPolicyChange(v as NetworkPolicy)}
              ariaLabel="Network policy"
            />
          </div>
        </div>

        {workspaceMode !== "isolated_dir" && (
          <div className="space-y-1.5">
            <label htmlFor="spec-repo" className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.inspector.repo_path_label", "Repository path")}
            </label>
            <Input
              id="spec-repo"
              value={repoPath}
              onChange={(e) => onRepoPathChange(e.target.value)}
              placeholder={tr(t, "agents.inspector.repo_path_placeholder", "/path/to/repository")}
              className="font-mono text-sm"
              style={{ fontVariantLigatures: "none" }}
            />
          </div>
        )}

        <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-secondary px-3 py-2 text-xs">
          <span className="font-medium text-foreground-secondary">
            {tr(t, "agents.inspector.docker_probe_label", "Tier B Docker sandbox")}
          </span>
          <Badge variant={dockerProbe?.available ? "success" : "default"}>
            {dockerProbe?.available
              ? tr(t, "agents.overview.probe_ready", "Ready")
              : dockerProbe?.detail ||
                tr(t, "agents.overview.probe_unavailable", "Unavailable")}
          </Badge>
        </div>
      </section>
    </div>
  );
}
