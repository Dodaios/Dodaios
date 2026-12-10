import { FileText, FolderOpen, ShieldCheck, X } from "lucide-react";
import { useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import type {
  AgentEvent,
  AgentSession,
  AgentSummary,
  ArtifactEntry,
  RunnerDescriptor,
} from "@/lib/agentsApi";
import type { AgentsDrawerTab } from "@/store/agents";
import { cn } from "@/lib/utils";
import { formatBytes, tr } from "./agentsFormat";
import { LiveTraceTab } from "./LiveTraceTab";

export interface ActivityDrawerProps {
  agent: AgentSummary;
  session: AgentSession | null;
  events: readonly AgentEvent[];
  artifacts: readonly ArtifactEntry[];
  runners: readonly RunnerDescriptor[];
  activeTab: AgentsDrawerTab;
  onTabChange: (tab: AgentsDrawerTab) => void;
  onClose: () => void;
  onSteer: (text: string) => Promise<void>;
}

export function ActivityDrawer({
  agent,
  session,
  events,
  artifacts,
  runners,
  activeTab,
  onTabChange,
  onClose,
  onSteer,
}: ActivityDrawerProps) {
  const t = useT();
  const activeRunner = runners.find((r) => r.id === agent.runner_id) ?? null;
  const overrideEntries = Object.entries(agent.tool_overrides ?? {});

  const uploads = artifacts.filter(
    (item) => item.bucket === "uploads" || item.rel_path.startsWith("uploads/"),
  );
  const outputs = artifacts.filter(
    (item) => item.bucket === "outputs" || item.rel_path.startsWith("outputs/"),
  );

  const tabs: Array<{ id: AgentsDrawerTab; label: string }> = [
    { id: "trace", label: tr(t, "agents.drawer.tab_trace", "Trace") },
    { id: "files", label: tr(t, "agents.drawer.tab_files", "Files") },
    { id: "environment", label: tr(t, "agents.drawer.tab_environment", "Environment") },
  ];

  const tierLabel =
    agent.environment.tier === "container_sandbox"
      ? tr(t, "agents.drawer.tier_container", "Tier B · Container sandbox")
      : agent.environment.tier === "remote_ssh"
        ? tr(t, "agents.drawer.tier_ssh", "Tier C · Remote SSH")
        : tr(t, "agents.drawer.tier_local", "Tier A · Managed local workspace");

  const renderArtifactList = (heading: string, items: readonly ArtifactEntry[]) => (
    <section className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-muted-foreground">{heading}</span>
        <span className="text-xs text-muted-foreground tabular-nums">{items.length}</span>
      </div>
      {items.length === 0 ? (
        <p className="rounded-lg border border-border bg-card px-3 py-2.5 text-xs text-muted-foreground">
          {tr(t, "agents.drawer.files_empty", "No files in this directory.")}
        </p>
      ) : (
        <div className="space-y-1.5">
          {items.map((entry) => (
            <div
              key={entry.rel_path}
              className="rounded-lg border border-border bg-card px-3 py-2 shadow-rim"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="flex min-w-0 items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <code
                    className="truncate font-mono text-xs text-foreground-strong"
                    style={{ fontVariantLigatures: "none" }}
                  >
                    {entry.name}
                  </code>
                </span>
                <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
                  {formatBytes(entry.size)}
                </span>
              </div>
              {entry.sha256 && (
                <div
                  className="mt-1 truncate font-mono text-xs text-muted-foreground tabular-nums"
                  style={{ fontVariantLigatures: "none" }}
                  title={entry.sha256}
                >
                  sha256:{entry.sha256.slice(0, 12)}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );

  return (
    <aside
      aria-label={tr(t, "agents.drawer.title", "Activity")}
      data-testid="activity-drawer"
      className="flex h-full w-[380px] shrink-0 flex-col border-l border-border bg-sidebar"
    >
      <div className="flex h-[52px] shrink-0 items-center justify-between gap-2 border-b border-border px-4">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold text-foreground-strong">
            {tr(t, "agents.drawer.title", "Activity")}
          </h2>
          <span className="rounded-control border border-border bg-card px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
            Ctrl+Shift+I
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          data-testid="activity-drawer-close-btn"
          aria-label={tr(t, "agents.drawer.close", "Close activity drawer")}
          className="rounded-md p-1 text-muted-foreground transition-colors duration-fast hover:bg-card hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div
        role="tablist"
        aria-label={tr(t, "agents.drawer.title", "Activity")}
        className="grid shrink-0 grid-cols-3 gap-1 border-b border-border px-4 py-2"
      >
        {tabs.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`activity-tab-${tab.id}`}
              onClick={() => onTabChange(tab.id)}
              className={cn(
                "rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors duration-fast",
                active
                  ? "bg-secondary text-foreground-strong shadow-rim"
                  : "text-muted-foreground hover:bg-card hover:text-foreground",
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {activeTab === "trace" && (
        <LiveTraceTab
          session={session}
          budgetUsdCap={agent.budget_usd_cap}
          events={events}
          onSteer={onSteer}
        />
      )}

      {activeTab === "files" && (
        <div
          className="flex-1 space-y-5 overflow-y-auto px-4 py-3"
          data-testid="activity-files-tab"
        >
          {renderArtifactList(
            tr(t, "agents.drawer.uploads_heading", "Uploads (/session/uploads/)"),
            uploads,
          )}
          {renderArtifactList(
            tr(t, "agents.drawer.outputs_heading", "Outputs (/session/outputs/)"),
            outputs,
          )}
        </div>
      )}

      {activeTab === "environment" && (
        <div
          className="flex-1 space-y-4 overflow-y-auto px-4 py-3"
          data-testid="activity-environment-tab"
        >
          <section className="space-y-2 rounded-lg border border-border bg-card p-3 shadow-rim">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-foreground-strong">
                <FolderOpen className="h-3.5 w-3.5 text-muted-foreground" />
                <span>{tr(t, "agents.drawer.workspace_label", "Workspace")}</span>
              </span>
              <Badge variant="success">{tierLabel}</Badge>
            </div>
            <div className="space-y-1 text-xs">
              <div className="text-muted-foreground">
                {tr(t, "agents.drawer.tier_label", "Execution tier")}
              </div>
              <code
                className="block break-all rounded-md border border-border bg-surface-raised px-2 py-1.5 font-mono text-xs text-foreground"
                style={{ fontVariantLigatures: "none" }}
              >
                {session?.workspace_root || "—"}
              </code>
            </div>
            <div className="grid grid-cols-2 gap-2 pt-1 text-xs">
              <div>
                <div className="text-muted-foreground">
                  {tr(t, "agents.inspector.workspace_mode_label", "Workspace mode")}
                </div>
                <div className="font-medium text-foreground">
                  {agent.environment.workspace_mode}
                </div>
              </div>
              <div>
                <div className="text-muted-foreground">Network</div>
                <div className="font-medium text-foreground">
                  {agent.environment.network_policy}
                </div>
              </div>
            </div>
            {agent.environment.repo_path && (
              <div className="pt-1 text-xs">
                <div className="text-muted-foreground">
                  {tr(t, "agents.inspector.repo_path_label", "Repository path")}
                </div>
                <code
                  className="mt-0.5 block break-all font-mono text-foreground"
                  style={{ fontVariantLigatures: "none" }}
                >
                  {agent.environment.repo_path}
                </code>
              </div>
            )}
          </section>

          <section className="space-y-2 rounded-lg border border-border bg-card p-3 shadow-rim">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-foreground-strong">
                {tr(t, "agents.drawer.capabilities_label", "Runner capabilities")}
              </span>
              <code
                className="font-mono text-xs text-muted-foreground"
                style={{ fontVariantLigatures: "none" }}
              >
                {activeRunner?.label ?? agent.runner_id}
              </code>
            </div>
            {activeRunner ? (
              <div className="grid grid-cols-2 gap-1.5 text-xs">
                {(
                  [
                    [tr(t, "agents.drawer.cap_streaming", "Streaming"), activeRunner.capabilities.streaming],
                    [tr(t, "agents.drawer.cap_steer", "Mid-run steer"), activeRunner.capabilities.mid_run_steer],
                    [tr(t, "agents.drawer.cap_approval", "Tool approval"), activeRunner.capabilities.tool_approval],
                    [tr(t, "agents.drawer.cap_subthreads", "Subthreads"), activeRunner.capabilities.subthreads],
                  ] as const
                ).map(([label, supported]) => (
                  <div
                    key={label}
                    className="flex items-center justify-between rounded-md border border-border bg-secondary px-2 py-1"
                  >
                    <span className="text-foreground-secondary">{label}</span>
                    <span
                      className={cn(
                        "font-medium",
                        supported ? "text-success" : "text-muted-foreground",
                      )}
                    >
                      {supported
                        ? tr(t, "agents.drawer.cap_yes", "Supported")
                        : tr(t, "agents.drawer.cap_no", "Unavailable")}
                    </span>
                  </div>
                ))}
                <div className="col-span-2 flex items-center justify-between rounded-md border border-border bg-secondary px-2 py-1">
                  <span className="text-foreground-secondary">
                    {tr(t, "agents.drawer.cap_cost", "Cost metering")}
                  </span>
                  <span className="font-mono text-foreground">
                    {activeRunner.capabilities.cost_metering}
                  </span>
                </div>
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                {tr(t, "agents.drawer.cap_no", "Unavailable")}
              </p>
            )}
          </section>

          <section className="space-y-2 rounded-lg border border-border bg-card p-3 shadow-rim">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-foreground-strong">
                <ShieldCheck className="h-3.5 w-3.5 text-muted-foreground" />
                <span>{tr(t, "agents.drawer.policy_label", "Tool policy")}</span>
              </span>
              <Badge variant="default">{agent.tool_policy}</Badge>
            </div>

            {overrideEntries.length > 0 && (
              <div className="space-y-1">
                <div className="text-xs text-muted-foreground">
                  {tr(t, "agents.inspector.tool_overrides_label", "Per-tool overrides")}
                </div>
                {overrideEntries.map(([toolName, mode]) => (
                  <div
                    key={toolName}
                    className="flex items-center justify-between rounded-md border border-border bg-secondary px-2 py-1 text-xs"
                  >
                    <code
                      className="truncate font-mono text-foreground"
                      style={{ fontVariantLigatures: "none" }}
                    >
                      {toolName}
                    </code>
                    <span className="shrink-0 font-mono text-muted-foreground">{mode}</span>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-1">
              <div className="text-xs text-muted-foreground">
                {tr(t, "agents.drawer.rules_label", "Review rules")}
              </div>
              {agent.review_rules.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {tr(t, "agents.drawer.no_rules", "No custom review rules.")}
                </p>
              ) : (
                <ul className="space-y-1">
                  {agent.review_rules.map((rule, idx) => (
                    <li
                      key={`${idx}-${rule.slice(0, 16)}`}
                      className="rounded-md border border-border bg-secondary px-2 py-1 text-xs text-foreground"
                    >
                      {rule}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </div>
      )}
    </aside>
  );
}
