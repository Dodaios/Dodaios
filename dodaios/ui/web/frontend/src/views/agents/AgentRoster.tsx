import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, LayoutGrid, Plus, Users } from "lucide-react";
import { useT } from "@/i18n";
import { Switch } from "@/components/ui/switch";
import type { AgentSummary, TeamSummary } from "@/lib/agentsApi";
import type { AgentsStageView, RosterFilter } from "@/store/agents";
import { cn } from "@/lib/utils";
import {
  agentNeedsAttention,
  agentTintVar,
  statusDotClass,
  statusLabel,
  tr,
} from "./agentsFormat";

export interface AgentRosterProps {
  agents: readonly AgentSummary[];
  teams: readonly TeamSummary[];
  selectedAgentId: string | null;
  activeView: AgentsStageView;
  filter: RosterFilter;
  tintEnabled: boolean;
  onFilterChange: (filter: RosterFilter) => void;
  onSelectOverview: () => void;
  onSelectAgent: (agentId: string) => void;
  onOpenCreate: (mode?: "agent" | "team") => void;
  onToggleTint: (enabled: boolean) => void;
}

export function AgentRoster({
  agents,
  teams,
  selectedAgentId,
  activeView,
  filter,
  tintEnabled,
  onFilterChange,
  onSelectOverview,
  onSelectAgent,
  onOpenCreate,
  onToggleTint,
}: AgentRosterProps) {
  const t = useT();
  const [collapsedTeams, setCollapsedTeams] = useState<Record<string, boolean>>({});

  const attentionCount = useMemo(
    () => agents.filter((agent) => agentNeedsAttention(agent)).length,
    [agents],
  );

  const visibleAgents = useMemo(
    () => (filter === "attention" ? agents.filter(agentNeedsAttention) : agents),
    [agents, filter],
  );

  const agentsById = useMemo(() => {
    const map = new Map<string, AgentSummary>();
    for (const agent of visibleAgents) {
      map.set(agent.id, agent);
    }
    return map;
  }, [visibleAgents]);

  const teamGroups = useMemo(() => {
    const claimed = new Set<string>();
    const groups = teams
      .map((team) => {
        const members: AgentSummary[] = [];
        for (const memberId of team.member_ids) {
          const found = agentsById.get(memberId);
          if (found) {
            members.push(found);
            claimed.add(found.id);
          }
        }
        for (const agent of visibleAgents) {
          if (agent.team_id === team.id && !claimed.has(agent.id)) {
            members.push(agent);
            claimed.add(agent.id);
          }
        }
        members.sort((a, b) => {
          const aHub = a.id === team.hub_agent_id || a.team_role === "coordinator" ? 0 : 1;
          const bHub = b.id === team.hub_agent_id || b.team_role === "coordinator" ? 0 : 1;
          if (aHub !== bHub) return aHub - bHub;
          return a.name.localeCompare(b.name);
        });
        return { team, members };
      })
      .filter((group) => filter === "all" || group.members.length > 0);

    const standalone = visibleAgents.filter((agent) => !claimed.has(agent.id));
    return { groups, standalone };
  }, [teams, agentsById, visibleAgents, filter]);

  const toggleTeam = (teamId: string) => {
    setCollapsedTeams((prev) => ({ ...prev, [teamId]: !prev[teamId] }));
  };

  const renderAgentRow = (agent: AgentSummary, indented = false) => {
    const isSelected = activeView !== "overview" && selectedAgentId === agent.id;
    const attention = agentNeedsAttention(agent);
    const roleLabel =
      agent.team_role === "coordinator"
        ? tr(t, "agents.roster.coordinator_badge", "Coordinator")
        : agent.team_role === "specialist"
          ? tr(t, "agents.roster.specialist_badge", "Specialist")
          : null;
    const statusText = statusLabel(agent.status, t);

    return (
      <button
        key={agent.id}
        type="button"
        onClick={() => onSelectAgent(agent.id)}
        data-testid={`roster-agent-${agent.id}`}
        aria-current={isSelected ? "page" : undefined}
        className={cn(
          "group relative flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-base font-medium transition-colors duration-fast",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          indented && "pl-6",
          isSelected
            ? "bg-accent-soft text-foreground-strong"
            : "text-foreground hover:bg-card",
        )}
      >
        {isSelected && (
          <span
            aria-hidden="true"
            className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-accent"
          />
        )}
        {tintEnabled && (
          <span
            aria-hidden="true"
            className="h-3.5 w-1 shrink-0 rounded-full"
            style={{ backgroundColor: `hsl(var(${agentTintVar(agent)}) / 0.72)` }}
          />
        )}
        <span
          aria-label={statusText}
          title={statusText}
          className={cn("h-2 w-2 shrink-0 rounded-full", statusDotClass(agent.status))}
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium">{agent.name}</span>
          {roleLabel && (
            <span className="block truncate text-xs font-normal text-muted-foreground">
              {roleLabel}
            </span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-1.5 tabular-nums">
          {agent.pending_approvals > 0 ? (
            <span
              className="text-xs font-medium text-warning"
              title={tr(t, "agents.roster.status.waiting_approval", "Approval required")}
            >
              {agent.pending_approvals}
            </span>
          ) : attention && agent.status === "error" ? (
            <span
              className="text-xs font-medium text-destructive"
              aria-label={tr(t, "agents.roster.status.error", "Error")}
            >
              !
            </span>
          ) : (
            <span className="font-mono text-xs text-muted-foreground">
              v{agent.current_version}
            </span>
          )}
        </span>
      </button>
    );
  };

  return (
    <aside
      aria-label={tr(t, "agents.title", "Agents")}
      data-testid="agent-roster"
      className="flex h-full w-[260px] shrink-0 flex-col border-r border-border bg-sidebar"
    >
      <div className="space-y-2 border-b border-border p-3">
        <button
          type="button"
          onClick={onSelectOverview}
          data-testid="roster-overview-btn"
          aria-current={activeView === "overview" ? "page" : undefined}
          className={cn(
            "relative flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors duration-fast",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            activeView === "overview"
              ? "bg-accent-soft text-foreground-strong"
              : "text-foreground hover:bg-card",
          )}
        >
          {activeView === "overview" && (
            <span
              aria-hidden="true"
              className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-accent"
            />
          )}
          <LayoutGrid className="h-4 w-4 shrink-0 text-muted-foreground" />
          <span className="truncate">{tr(t, "agents.roster.overview", "Overview")}</span>
        </button>

        <button
          type="button"
          onClick={() => onOpenCreate("agent")}
          data-testid="roster-new-agent-btn"
          className={cn(
            "flex w-full items-center justify-center gap-2 rounded-md border border-border bg-card px-3 py-1.5 text-sm font-medium text-foreground shadow-rim",
            "transition-colors duration-fast hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          <Plus className="h-4 w-4 shrink-0" />
          <span>{tr(t, "agents.roster.new_agent", "New agent")}</span>
        </button>

        <div
          role="group"
          aria-label={tr(t, "agents.roster.agents_heading", "Agents")}
          className="grid grid-cols-2 gap-1 rounded-md border border-border bg-card p-0.5"
        >
          <button
            type="button"
            onClick={() => onFilterChange("all")}
            aria-pressed={filter === "all"}
            data-testid="roster-filter-all"
            className={cn(
              "rounded-control px-2 py-1 text-xs font-medium tabular-nums transition-colors duration-fast",
              filter === "all"
                ? "bg-secondary text-foreground-strong shadow-rim"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {tr(t, "agents.roster.filter_all", "All")} ({agents.length})
          </button>
          <button
            type="button"
            onClick={() => onFilterChange("attention")}
            aria-pressed={filter === "attention"}
            data-testid="roster-filter-attention"
            className={cn(
              "flex items-center justify-center gap-1.5 rounded-control px-2 py-1 text-xs font-medium tabular-nums transition-colors duration-fast",
              filter === "attention"
                ? "bg-secondary text-foreground-strong shadow-rim"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {attentionCount > 0 && (
              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-warning" />
            )}
            <span>
              {tr(t, "agents.roster.filter_attention", "Attention")} ({attentionCount})
            </span>
          </button>
        </div>
      </div>

      <div className="sidebar-list-scroller flex-1 space-y-4 overflow-y-auto px-2 py-3">
        {teamGroups.groups.length > 0 && (
          <section
            aria-label={tr(t, "agents.roster.teams_heading", "Teams")}
            className="space-y-1"
          >
            <div className="flex items-center justify-between px-2.5 pb-1">
              <span className="text-xs font-medium text-muted-foreground">
                {tr(t, "agents.roster.teams_heading", "Teams")}
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {teamGroups.groups.length}
              </span>
            </div>
            {teamGroups.groups.map(({ team, members }) => {
              const collapsed = Boolean(collapsedTeams[team.id]);
              return (
                <div key={team.id} className="space-y-0.5">
                  <button
                    type="button"
                    onClick={() => toggleTeam(team.id)}
                    aria-expanded={!collapsed}
                    data-testid={`roster-team-${team.id}`}
                    className="flex w-full items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-sm font-medium text-foreground-secondary transition-colors duration-fast hover:bg-card hover:text-foreground"
                  >
                    {collapsed ? (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <Users className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1 truncate">{team.name}</span>
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {members.length}
                    </span>
                  </button>
                  {!collapsed && (
                    <div className="space-y-0.5">
                      {members.map((member) => renderAgentRow(member, true))}
                    </div>
                  )}
                </div>
              );
            })}
          </section>
        )}

        <section
          aria-label={tr(t, "agents.roster.agents_heading", "Agents")}
          className="space-y-0.5"
        >
          <div className="flex items-center justify-between px-2.5 pb-1">
            <span className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.roster.agents_heading", "Agents")}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">
              {teamGroups.standalone.length}
            </span>
          </div>
          {teamGroups.standalone.length > 0 ? (
            teamGroups.standalone.map((agent) => renderAgentRow(agent, false))
          ) : teamGroups.groups.length === 0 ? (
            <p className="px-2.5 py-2 text-xs text-muted-foreground">
              {filter === "attention"
                ? tr(t, "agents.roster.empty_attention", "No agents need attention.")
                : tr(t, "agents.roster.empty_list", "No agents yet.")}
            </p>
          ) : null}
        </section>
      </div>

      <div className="flex items-center justify-between border-t border-border px-3 py-2.5">
        <label
          htmlFor="agents-roster-tint-toggle"
          className="cursor-pointer text-xs font-medium text-muted-foreground"
        >
          {tintEnabled
            ? tr(t, "agents.roster.tint_subtle", "Subtle tint")
            : tr(t, "agents.roster.tint_monochrome", "Monochrome")}
        </label>
        <Switch
          id="agents-roster-tint-toggle"
          checked={tintEnabled}
          onCheckedChange={onToggleTint}
          aria-label={tr(t, "agents.roster.tint_label", "Roster surface")}
        />
      </div>
    </aside>
  );
}
