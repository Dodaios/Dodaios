import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Play, Plus, RefreshCw, Trash2, Workflow } from "lucide-react";
import { fetchAccounts, type ApprovedAccount } from "@/lib/accountsApi";
import {
  createWorkflowDef,
  deleteWorkflowDef,
  fetchWorkflows,
  toggleWorkflowEnabled,
  triggerWorkflowRun,
  type WorkflowRunSummary,
  type WorkflowSummary,
} from "@/lib/workflowsApi";
import { BrandedSelect } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";

interface WorkflowAgentOption {
  agent_id: string;
  name: string;
}

export function WorkflowsView() {
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [recentRuns, setRecentRuns] = useState<WorkflowRunSummary[]>([]);
  const [accounts, setAccounts] = useState<ApprovedAccount[]>([]);
  const [agents, setAgents] = useState<WorkflowAgentOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [cron, setCron] = useState("");
  const [accountEmail, setAccountEmail] = useState("");
  const [agentId, setAgentId] = useState("");

  const refresh = useCallback(async (preserveError = false) => {
    if (!preserveError) setError(null);
    try {
      const [wfData, acctData, agentsRes] = await Promise.all([
        fetchWorkflows(),
        fetchAccounts().catch(() => ({ accounts: [] as ApprovedAccount[] })),
        fetch("/api/society/agents").then((r) => (r.ok ? r.json() : { agents: [] })).catch(() => ({ agents: [] })),
      ]);
      setWorkflows(wfData.workflows);
      setRecentRuns(wfData.recent_runs);
      setAccounts(acctData.accounts ?? []);
      setAgents(Array.isArray(agentsRes.agents) ? agentsRes.agents : []);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const hasActiveRun = recentRuns.some((r) => r.state === "pending" || r.state === "running");
    if (!hasActiveRun) return;
    const timer = window.setInterval(() => void refresh(true), 2500);
    return () => window.clearInterval(timer);
  }, [recentRuns, refresh]);

  async function runAction(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await refresh(true);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleCreate() {
    if (!name.trim() || !prompt.trim()) return;
    setError(null);
    try {
      await createWorkflowDef({
        name: name.trim(),
        description: "Account-isolated automation workflow",
        trigger: cron.trim()
          ? { type: "cron", expression: cron.trim(), timezone: "local" }
          : { type: "manual" },
        steps: [{ kind: "brain_prompt", label: "Run task", prompt: prompt.trim() }],
        enabled: true,
        account_email: accountEmail || null,
        agent_id: agentId || null,
      });
      setName("");
      setPrompt("");
      setCron("");
      setAccountEmail("");
      setAgentId("");
      setCreating(false);
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div data-testid="workflows-view" className="flex h-full min-h-0 flex-col overflow-y-auto px-6 py-6">
      <div className="mx-auto w-full max-w-5xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight text-foreground">
              <Workflow className="h-5 w-5 text-primary" />
              Workflows & Automations
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Schedule and run multi-step automations on the shared tool contract with optional per-account isolation.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void refresh()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium hover:bg-secondary"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => setCreating((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90"
            >
              <Plus className="h-3.5 w-3.5" />
              New Workflow
            </button>
          </div>
        </header>

        {error && (
          <div
            role="alert"
            data-testid="workflows-error-banner"
            className="flex items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {creating && (
          <section className="space-y-3 rounded-2xl border border-border bg-card p-4">
            <h2 className="text-sm font-semibold text-foreground">Create Workflow</h2>
            <div className="grid gap-3 sm:grid-cols-3">
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Workflow name (e.g. Morning Inbox Triage)"
                className="h-9 rounded-lg border border-border bg-background px-3 text-xs"
              />
              <BrandedSelect
                ariaLabel="Isolated account"
                value={accountEmail}
                options={[
                  { value: "", label: "Default assistant context" },
                  ...accounts.map((a) => ({
                    value: a.email,
                    label: `Account: ${a.email}`,
                  })),
                ]}
                onValueChange={setAccountEmail}
                className="h-9 rounded-lg border border-border bg-background px-3 text-xs"
              />
              <BrandedSelect
                ariaLabel="Isolated agent"
                value={agentId}
                options={[
                  { value: "", label: "Default assistant" },
                  ...agents.map((ag) => ({
                    value: ag.agent_id,
                    label: `Agent: ${ag.name}`,
                  })),
                ]}
                onValueChange={setAgentId}
                className="h-9 rounded-lg border border-border bg-background px-3 text-xs"
              />
            </div>
            <input
              type="text"
              value={cron}
              onChange={(e) => setCron(e.target.value)}
              placeholder="Optional cron schedule (e.g. 0 8 * * 1-5) — leave empty for manual"
              className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs"
            />
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="What should this workflow do?"
              className="w-full rounded-lg border border-border bg-background p-3 text-xs"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setCreating(false)}
                className="rounded-lg border border-border px-3 py-1.5 text-xs hover:bg-secondary"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleCreate()}
                disabled={!name.trim() || !prompt.trim()}
                className="rounded-lg bg-primary px-4 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-40"
              >
                Save Workflow
              </button>
            </div>
          </section>
        )}

        {loading ? (
          <p className="text-xs text-muted-foreground">Loading workflows…</p>
        ) : workflows.length === 0 ? (
          <div className="rounded-2xl border border-border bg-card p-6 text-center text-xs text-muted-foreground">
            No workflows configured yet. Click New Workflow to create an automation.
          </div>
        ) : (
          <div className="space-y-2.5">
            {workflows.map((wf) => (
              <div
                key={wf.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-foreground">{wf.name}</span>
                    <span className="rounded-full bg-secondary px-2 py-0.5 text-[11px] text-muted-foreground">
                      {wf.trigger_type === "cron" ? wf.cron_expression || "cron" : "manual"}
                    </span>
                    {wf.account_email && (
                      <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] text-primary">
                        {wf.account_email}
                      </span>
                    )}
                    {wf.agent_id && (
                      <span className="rounded-full bg-secondary px-2 py-0.5 text-[11px] text-foreground">
                        agent:{wf.agent_id}
                      </span>
                    )}
                    {wf.last_run_state && (
                      <span className="text-[11px] text-muted-foreground">
                        Last: {wf.last_run_state}
                      </span>
                    )}
                  </div>
                  {wf.description && (
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">{wf.description}</p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <Switch
                    checked={wf.enabled}
                    aria-label={`Toggle ${wf.name}`}
                    onCheckedChange={(checked) =>
                      void runAction(() => toggleWorkflowEnabled(wf.id, checked))
                    }
                  />
                  <button
                    type="button"
                    onClick={() => void runAction(() => triggerWorkflowRun(wf.id))}
                    className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2.5 py-1 text-xs font-medium text-background hover:bg-foreground/90"
                  >
                    <Play className="h-3 w-3" />
                    Run
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete ${wf.name}`}
                    onClick={() => void runAction(() => deleteWorkflowDef(wf.id))}
                    className="rounded-lg border border-border p-1.5 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {recentRuns.length > 0 && (
          <section className="space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Recent Runs
            </h2>
            <div className="divide-y divide-border rounded-xl border border-border bg-card text-xs">
              {recentRuns.slice(0, 8).map((run) => (
                <div key={run.id} className="space-y-0.5 px-3.5 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono text-[11px] text-foreground">{run.id}</span>
                    <span className="text-muted-foreground">{run.trigger}</span>
                    <span className="font-medium text-foreground">{run.state}</span>
                  </div>
                  {run.error && <p className="truncate text-[11px] text-destructive">{run.error}</p>}
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
