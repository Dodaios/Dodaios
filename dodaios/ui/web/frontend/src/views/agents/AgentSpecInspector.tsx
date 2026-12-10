import { useEffect, useMemo, useState, type FormEvent } from "react";
import { ArrowLeft, RotateCcw } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BrandedSelect, type BrandedSelectOption } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import type {
  AgentDetail,
  AgentEvent,
  NetworkPolicy,
  OverviewMetrics,
  RoutineAutonomy,
  RunnerDescriptor,
  ToolOverrideMode,
  ToolPolicy,
  UpdateAgentRequest,
  WorkspaceMode,
} from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import { tr } from "./agentsFormat";
import { InspectorEventLog, VersionDiffViewer } from "./InspectorEventLog";
import { InspectorPolicySection } from "./InspectorPolicySection";
import { InspectorRuntimeSection } from "./InspectorRuntimeSection";

export interface AgentSpecInspectorProps {
  agent: AgentDetail;
  runners: readonly RunnerDescriptor[];
  events: readonly AgentEvent[];
  overview: OverviewMetrics | null;
  onBackToChat: () => void;
  onSave: (agentId: string, patch: UpdateAgentRequest) => Promise<AgentDetail>;
  onRollback: (agentId: string, version: number) => Promise<AgentDetail>;
  onDelete: (agentId: string) => Promise<void>;
}

type InspectorTab = "spec" | "events";

export function AgentSpecInspector({
  agent,
  runners,
  events,
  overview,
  onBackToChat,
  onSave,
  onRollback,
  onDelete,
}: AgentSpecInspectorProps) {
  const t = useT();
  const [tab, setTab] = useState<InspectorTab>("spec");
  const [selectedVersion, setSelectedVersion] = useState<number>(agent.current_version);
  const [name, setName] = useState(agent.name);
  const [description, setDescription] = useState(agent.description);
  const [instructions, setInstructions] = useState(agent.instructions);
  const [runnerId, setRunnerId] = useState(agent.runner_id);
  const [modelOverride, setModelOverride] = useState(agent.model_override ?? "");
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>(
    agent.environment.workspace_mode,
  );
  const [repoPath, setRepoPath] = useState(agent.environment.repo_path ?? "");
  const [networkPolicy, setNetworkPolicy] = useState<NetworkPolicy>(
    agent.environment.network_policy,
  );
  const [toolPolicy, setToolPolicy] = useState<ToolPolicy>(agent.tool_policy);
  const [toolOverrides, setToolOverrides] = useState<Record<string, ToolOverrideMode>>({
    ...agent.tool_overrides,
  });
  const [reviewRules, setReviewRules] = useState<string[]>([...agent.review_rules]);
  const [routineAutonomy, setRoutineAutonomy] = useState<RoutineAutonomy>(agent.routine_autonomy);
  const [budgetCap, setBudgetCap] = useState(String(agent.budget_usd_cap));
  const [changeNote, setChangeNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    setSelectedVersion(agent.current_version);
    setName(agent.name);
    setDescription(agent.description);
    setInstructions(agent.instructions);
    setRunnerId(agent.runner_id);
    setModelOverride(agent.model_override ?? "");
    setWorkspaceMode(agent.environment.workspace_mode);
    setRepoPath(agent.environment.repo_path ?? "");
    setNetworkPolicy(agent.environment.network_policy);
    setToolPolicy(agent.tool_policy);
    setToolOverrides({ ...agent.tool_overrides });
    setReviewRules([...agent.review_rules]);
    setRoutineAutonomy(agent.routine_autonomy);
    setBudgetCap(String(agent.budget_usd_cap));
    setChangeNote("");
    setErrorMessage(null);
  }, [agent]);

  const sortedVersions = useMemo(
    () => [...agent.versions].sort((a, b) => b.version - a.version),
    [agent.versions],
  );

  const selectedVersionRecord = useMemo(
    () => sortedVersions.find((v) => v.version === selectedVersion) ?? sortedVersions[0] ?? null,
    [sortedVersions, selectedVersion],
  );

  const comparisonBaseRecord = useMemo(() => {
    if (!selectedVersionRecord) return null;
    if (selectedVersionRecord.version !== agent.current_version) {
      return sortedVersions.find((v) => v.version === agent.current_version) ?? null;
    }
    return sortedVersions.find((v) => v.version < selectedVersionRecord.version) ?? null;
  }, [selectedVersionRecord, sortedVersions, agent.current_version]);

  const versionOptions = useMemo<BrandedSelectOption[]>(
    () =>
      sortedVersions.map((v) => ({
        value: String(v.version),
        label: `v${v.version}${
          v.version === agent.current_version
            ? ` (${tr(t, "agents.inspector.version_current", "Current")})`
            : ""
        }`,
        hint: v.change_note || undefined,
      })),
    [sortedVersions, agent.current_version, t],
  );

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    setSaving(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const parsedBudget = Number(budgetCap);
      const trimmedModel = modelOverride.trim();
      const patch: UpdateAgentRequest = {
        name: name.trim() || agent.name,
        description: description.trim(),
        instructions,
        runner_id: runnerId,
        ...(trimmedModel
          ? { model_override: trimmedModel }
          : agent.model_override
            ? { model_override: null, clear_model_override: true }
            : {}),
        environment: {
          tier: agent.environment.tier,
          workspace_mode: workspaceMode,
          repo_path: workspaceMode === "isolated_dir" ? null : repoPath.trim() || null,
          network_policy: networkPolicy,
          pinned_packages: agent.environment.pinned_packages,
        },
        tool_policy: toolPolicy,
        tool_overrides: toolOverrides,
        review_rules: reviewRules,
        routine_autonomy: routineAutonomy,
        ...(Number.isFinite(parsedBudget) && parsedBudget > 0
          ? { budget_usd_cap: parsedBudget }
          : {}),
        ...(changeNote.trim() ? { change_note: changeNote.trim() } : {}),
      };
      const updated = await onSave(agent.id, patch);
      setStatusMessage(`Saved v${updated.current_version}`);
      setChangeNote("");
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to save agent specification.");
    } finally {
      setSaving(false);
    }
  };

  const handleRollback = async () => {
    if (!selectedVersionRecord || selectedVersionRecord.version === agent.current_version) return;
    setRollingBack(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const updated = await onRollback(agent.id, selectedVersionRecord.version);
      setStatusMessage(
        `Rolled back to v${selectedVersionRecord.version} (now v${updated.current_version})`,
      );
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Rollback failed.");
    } finally {
      setRollingBack(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    setErrorMessage(null);
    try {
      await onDelete(agent.id);
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Delete failed.");
      setDeleting(false);
    }
  };

  const viewingHistorical =
    selectedVersionRecord !== null && selectedVersionRecord.version !== agent.current_version;

  return (
    <div
      data-testid="agent-spec-inspector"
      className="flex-1 min-w-0 overflow-y-auto bg-background"
    >
      <div className="mx-auto w-full max-w-page space-y-6 px-7 py-6">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-center gap-3">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="inspector-back-btn"
              onClick={onBackToChat}
            >
              <ArrowLeft className="h-4 w-4" />
              <span>{tr(t, "agents.inspector.back_to_chat", "Back to chat")}</span>
            </Button>
            <h1 className="text-lg font-semibold text-foreground-strong">{agent.name}</h1>
            <span className="rounded-control border border-border bg-secondary px-1.5 py-0.5 font-mono text-xs text-muted-foreground tabular-nums">
              v{agent.current_version}
            </span>
          </div>

          <div
            role="tablist"
            aria-label={tr(t, "agents.inspector.title", "Inspector")}
            className="inline-flex rounded-md border border-border bg-card p-0.5"
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === "spec"}
              data-testid="inspector-tab-spec"
              onClick={() => setTab("spec")}
              className={cn(
                "rounded-control px-3 py-1 text-xs font-medium transition-colors duration-fast",
                tab === "spec"
                  ? "bg-secondary text-foreground-strong shadow-rim"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {tr(t, "agents.inspector.tab_spec", "Specification")}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "events"}
              data-testid="inspector-tab-events"
              onClick={() => setTab("events")}
              className={cn(
                "rounded-control px-3 py-1 text-xs font-medium tabular-nums transition-colors duration-fast",
                tab === "events"
                  ? "bg-secondary text-foreground-strong shadow-rim"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {tr(t, "agents.inspector.tab_events", "Event log")} ({events.length})
            </button>
          </div>
        </header>

        {tab === "events" ? (
          <InspectorEventLog events={events} />
        ) : (
          <form onSubmit={(e) => void handleSave(e)} className="space-y-6">
            {sortedVersions.length > 0 && selectedVersionRecord && (
              <section className="space-y-3 rounded-lg border border-border bg-card p-block shadow-rim">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <span className="text-sm font-semibold text-foreground-strong">
                      {tr(t, "agents.inspector.version_label", "Version")}
                    </span>
                    <div className="w-48">
                      <BrandedSelect
                        value={String(selectedVersionRecord.version)}
                        options={versionOptions}
                        onValueChange={(val) => setSelectedVersion(Number(val))}
                        ariaLabel={tr(t, "agents.inspector.version_label", "Version")}
                        testId="inspector-version-select"
                      />
                    </div>
                  </div>

                  {viewingHistorical && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={rollingBack}
                      data-testid="inspector-rollback-btn"
                      onClick={() => void handleRollback()}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>
                        {rollingBack
                          ? tr(t, "agents.inspector.rolling_back", "Rolling back...")
                          : fill(tr(t, "agents.inspector.rollback_cta", "Rollback to v{version}"), {
                              version: selectedVersionRecord.version,
                            })}
                      </span>
                    </Button>
                  )}
                </div>

                {(viewingHistorical || sortedVersions.length > 1) && (
                  <VersionDiffViewer
                    baseVersion={comparisonBaseRecord}
                    targetVersion={selectedVersionRecord}
                  />
                )}
              </section>
            )}

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <section className="space-y-4 rounded-lg border border-border bg-card p-block shadow-rim">
                <div className="space-y-1.5">
                  <label htmlFor="spec-name" className="text-xs font-medium text-muted-foreground">
                    Name
                  </label>
                  <Input id="spec-name" value={name} onChange={(e) => setName(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="spec-desc" className="text-xs font-medium text-muted-foreground">
                    Description
                  </label>
                  <Input
                    id="spec-desc"
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor="spec-instructions"
                    className="text-xs font-medium text-muted-foreground"
                  >
                    {tr(t, "agents.inspector.instructions_label", "Instructions")}
                  </label>
                  <Textarea
                    id="spec-instructions"
                    data-testid="inspector-instructions-input"
                    value={instructions}
                    onChange={(e) => setInstructions(e.target.value)}
                    rows={8}
                    className="font-mono text-sm"
                    style={{ fontVariantLigatures: "none" }}
                  />
                </div>
              </section>

              <InspectorRuntimeSection
                runners={runners}
                runnerId={runnerId}
                modelOverride={modelOverride}
                workspaceMode={workspaceMode}
                repoPath={repoPath}
                networkPolicy={networkPolicy}
                overview={overview}
                onRunnerChange={setRunnerId}
                onModelOverrideChange={setModelOverride}
                onWorkspaceModeChange={setWorkspaceMode}
                onRepoPathChange={setRepoPath}
                onNetworkPolicyChange={setNetworkPolicy}
              />
            </div>

            <InspectorPolicySection
              toolPolicy={toolPolicy}
              toolOverrides={toolOverrides}
              reviewRules={reviewRules}
              routineAutonomy={routineAutonomy}
              budgetCap={budgetCap}
              changeNote={changeNote}
              deleting={deleting}
              onToolPolicyChange={setToolPolicy}
              onToolOverridesChange={setToolOverrides}
              onReviewRulesChange={setReviewRules}
              onRoutineAutonomyChange={setRoutineAutonomy}
              onBudgetCapChange={setBudgetCap}
              onChangeNoteChange={setChangeNote}
              onDelete={handleDelete}
            />

            {errorMessage && (
              <p role="alert" className="text-sm text-destructive">
                {errorMessage}
              </p>
            )}

            <div className="flex items-center justify-end gap-3 border-t border-border pt-4">
              {statusMessage && (
                <span className="text-xs font-medium text-success">{statusMessage}</span>
              )}
              <Button type="submit" disabled={saving} data-testid="inspector-save-btn">
                {saving
                  ? tr(t, "agents.inspector.saving", "Saving...")
                  : tr(t, "agents.inspector.save_cta", "Save new version")}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
