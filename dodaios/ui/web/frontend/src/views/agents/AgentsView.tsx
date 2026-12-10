import { useEffect, useMemo, useState } from "react";
import { useLocaleChunk } from "@/i18n";
import type {
  AgentDetail,
  CreateAgentRequest,
  CreateTeamRequest,
  StarterTemplate,
} from "@/lib/agentsApi";
import { useAgentsStore } from "@/store/agents";
import { ActivityDrawer } from "./ActivityDrawer";
import { AgentChatPane } from "./AgentChatPane";
import { AgentRoster } from "./AgentRoster";
import { AgentSpecInspector } from "./AgentSpecInspector";
import { CreateAgentModal } from "./CreateAgentModal";
import { EmptyAgentsHero } from "./EmptyAgentsHero";
import { OpsOverviewView } from "./OpsOverviewView";

/**
 * Dodaios Agents — Rail-Only 3-Tier Glass-Box Workspace.
 *
 * Tier 1: Calm messaging canvas (`AgentChatPane`)
 * Tier 2: Collapsible live trace, files, and environment drawer (`ActivityDrawer`, Ctrl+Shift+I)
 * Tier 3: Operational overview (`OpsOverviewView`) and versioned spec inspector (`AgentSpecInspector`)
 */
export function AgentsView() {
  useLocaleChunk("agents");

  const agents = useAgentsStore((s) => s.agents);
  const teams = useAgentsStore((s) => s.teams);
  const runners = useAgentsStore((s) => s.runners);
  const templates = useAgentsStore((s) => s.templates);
  const overview = useAgentsStore((s) => s.overview);
  const agentDetails = useAgentsStore((s) => s.agentDetails);
  const selectedAgentId = useAgentsStore((s) => s.selectedAgentId);
  const activeView = useAgentsStore((s) => s.activeView);
  const rosterFilter = useAgentsStore((s) => s.rosterFilter);
  const activeSession = useAgentsStore((s) => s.activeSession);
  const events = useAgentsStore((s) => s.events);
  const pendingApprovals = useAgentsStore((s) => s.pendingApprovals);
  const artifacts = useAgentsStore((s) => s.artifacts);
  const drawerOpen = useAgentsStore((s) => s.drawerOpen);
  const drawerTab = useAgentsStore((s) => s.drawerTab);
  const tintEnabled = useAgentsStore((s) => s.tintEnabled);
  const createModalOpen = useAgentsStore((s) => s.createModalOpen);
  const loading = useAgentsStore((s) => s.loading);
  const overviewLoading = useAgentsStore((s) => s.overviewLoading);
  const error = useAgentsStore((s) => s.error);

  const hydrateAll = useAgentsStore((s) => s.hydrateAll);
  const loadOverview = useAgentsStore((s) => s.loadOverview);
  const selectAgent = useAgentsStore((s) => s.selectAgent);
  const setActiveView = useAgentsStore((s) => s.setActiveView);
  const setRosterFilter = useAgentsStore((s) => s.setRosterFilter);
  const setDrawerOpen = useAgentsStore((s) => s.setDrawerOpen);
  const toggleDrawer = useAgentsStore((s) => s.toggleDrawer);
  const setDrawerTab = useAgentsStore((s) => s.setDrawerTab);
  const setTintEnabled = useAgentsStore((s) => s.setTintEnabled);
  const setCreateModalOpen = useAgentsStore((s) => s.setCreateModalOpen);
  const disconnectSession = useAgentsStore((s) => s.disconnectSession);
  const createAgentAction = useAgentsStore((s) => s.createAgent);
  const createTeamAction = useAgentsStore((s) => s.createTeam);
  const updateAgentAction = useAgentsStore((s) => s.updateAgent);
  const rollbackAgentAction = useAgentsStore((s) => s.rollbackAgent);
  const deleteAgentAction = useAgentsStore((s) => s.deleteAgent);
  const sendMessageAction = useAgentsStore((s) => s.sendMessage);
  const uploadAttachmentAction = useAgentsStore((s) => s.uploadAttachment);
  const controlSessionAction = useAgentsStore((s) => s.controlSession);
  const resolveApprovalAction = useAgentsStore((s) => s.resolveApproval);

  const [createMode, setCreateMode] = useState<"agent" | "team">("agent");
  const [createTemplate, setCreateTemplate] = useState<StarterTemplate | null>(null);
  const [heroCreating, setHeroCreating] = useState(false);
  const [heroError, setHeroError] = useState<string | null>(null);
  const [sendingMessage, setSendingMessage] = useState(false);

  useEffect(() => {
    void hydrateAll();
    return () => {
      disconnectSession();
    };
  }, [hydrateAll, disconnectSession]);

  // Global keyboard shortcut: Ctrl+Shift+I / Cmd+Shift+I toggles Tier 2 Activity Drawer.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (
        (e.ctrlKey || e.metaKey) &&
        e.shiftKey &&
        e.key.toLowerCase() === "i" &&
        activeView === "chat" &&
        !createModalOpen
      ) {
        e.preventDefault();
        toggleDrawer();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeView, createModalOpen, toggleDrawer]);

  const selectedSummary = useMemo(
    () => agents.find((a) => a.id === selectedAgentId) ?? agents[0] ?? null,
    [agents, selectedAgentId],
  );

  const selectedDetail: AgentDetail | null = useMemo(() => {
    if (!selectedSummary) return null;
    const cached = agentDetails[selectedSummary.id];
    if (cached) return cached;
    return {
      ...selectedSummary,
      instructions: "",
      skills: [],
      versions: [],
    };
  }, [selectedSummary, agentDetails]);

  const openCreateModal = (mode: "agent" | "team" = "agent", template?: StarterTemplate) => {
    setCreateMode(mode);
    setCreateTemplate(template ?? null);
    setCreateModalOpen(true);
  };

  const handleHeroCreateAgent = async (input: CreateAgentRequest) => {
    setHeroCreating(true);
    setHeroError(null);
    try {
      await createAgentAction(input);
    } catch (err: unknown) {
      setHeroError(err instanceof Error ? err.message : "Failed to create agent.");
    } finally {
      setHeroCreating(false);
    }
  };

  const handleModalCreateAgent = async (input: CreateAgentRequest) => {
    await createAgentAction(input);
  };

  const handleModalCreateTeam = async (input: CreateTeamRequest) => {
    await createTeamAction(input);
  };

  const handleSendMessage = async (text: string, attachments: string[]) => {
    setSendingMessage(true);
    try {
      await sendMessageAction(text, attachments);
    } finally {
      setSendingMessage(false);
    }
  };

  const renderMainStage = () => {
    if (loading && agents.length === 0 && activeView !== "overview") {
      return (
        <div
          data-testid="agents-loading-skeleton"
          className="flex flex-1 items-center justify-center bg-background p-8"
        >
          <div className="w-full max-w-[560px] space-y-4">
            <div className="h-8 w-56 rounded-md bg-sheen/[0.07]" />
            <div className="h-32 w-full rounded-lg bg-sheen/[0.07]" />
            <div className="grid grid-cols-2 gap-3">
              <div className="h-20 rounded-lg bg-sheen/[0.07]" />
              <div className="h-20 rounded-lg bg-sheen/[0.07]" />
            </div>
          </div>
        </div>
      );
    }

    if (activeView === "overview") {
      return (
        <OpsOverviewView
          overview={overview}
          loading={overviewLoading}
          onRefreshWindow={loadOverview}
          onOpenCreate={(mode) => openCreateModal(mode)}
        />
      );
    }

    if (agents.length === 0 || !selectedSummary) {
      return (
        <EmptyAgentsHero
          templates={templates}
          creating={heroCreating}
          error={heroError ?? error}
          onCreateAgent={handleHeroCreateAgent}
          onOpenStarterTeam={(tpl) => openCreateModal("team", tpl)}
        />
      );
    }

    if (activeView === "inspector" && selectedDetail) {
      return (
        <AgentSpecInspector
          agent={selectedDetail}
          runners={runners}
          events={events}
          overview={overview}
          onBackToChat={() => setActiveView("chat")}
          onSave={updateAgentAction}
          onRollback={rollbackAgentAction}
          onDelete={deleteAgentAction}
        />
      );
    }

    return (
      <div className="flex min-h-0 min-w-0 flex-1 bg-background">
        <AgentChatPane
          agent={selectedSummary}
          agents={agents}
          session={activeSession}
          events={events}
          pendingApprovals={pendingApprovals}
          artifacts={artifacts}
          drawerOpen={drawerOpen}
          sending={sendingMessage}
          onToggleDrawer={toggleDrawer}
          onOpenTraceDrawer={() => {
            setDrawerTab("trace");
            setDrawerOpen(true);
          }}
          onOpenInspector={() => {
            if (!overview) void loadOverview();
            setActiveView("inspector");
          }}
          onSendMessage={handleSendMessage}
          onUploadAttachment={uploadAttachmentAction}
          onControlSession={async (action, text) => {
            await controlSessionAction(action, text);
          }}
          onResolveApproval={async (approvalId, decision, saveRule) => {
            await resolveApprovalAction(approvalId, decision, saveRule);
          }}
        />

        {drawerOpen && (
          <ActivityDrawer
            agent={selectedSummary}
            session={activeSession}
            events={events}
            artifacts={artifacts}
            runners={runners}
            activeTab={drawerTab}
            onTabChange={setDrawerTab}
            onClose={() => setDrawerOpen(false)}
            onSteer={async (text) => {
              await controlSessionAction("steer", text);
            }}
          />
        )}
      </div>
    );
  };

  return (
    <div
      data-testid="agents-view"
      className="flex h-full min-h-0 w-full bg-background text-foreground"
    >
      <AgentRoster
        agents={agents}
        teams={teams}
        selectedAgentId={selectedSummary?.id ?? null}
        activeView={activeView}
        filter={rosterFilter}
        tintEnabled={tintEnabled}
        onFilterChange={setRosterFilter}
        onSelectOverview={() => setActiveView("overview")}
        onSelectAgent={(id) => void selectAgent(id, { view: "chat" })}
        onOpenCreate={(mode) => openCreateModal(mode)}
        onToggleTint={setTintEnabled}
      />

      {renderMainStage()}

      <CreateAgentModal
        open={createModalOpen}
        initialMode={createMode}
        initialTemplate={createTemplate}
        templates={templates}
        runners={runners}
        onClose={() => setCreateModalOpen(false)}
        onCreateAgent={handleModalCreateAgent}
        onCreateTeam={handleModalCreateTeam}
      />
    </div>
  );
}

export default AgentsView;
