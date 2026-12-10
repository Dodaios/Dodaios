import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Users, X } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BrandedSelect, type BrandedSelectOption } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import type {
  CreateAgentRequest,
  CreateTeamRequest,
  RunnerDescriptor,
  StarterTemplate,
} from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import { FALLBACK_STARTER_TEMPLATES, tr } from "./agentsFormat";

export interface CreateAgentModalProps {
  open: boolean;
  initialMode?: "agent" | "team";
  initialTemplate?: StarterTemplate | null;
  templates: readonly StarterTemplate[];
  runners: readonly RunnerDescriptor[];
  onClose: () => void;
  onCreateAgent: (input: CreateAgentRequest) => Promise<void>;
  onCreateTeam: (input: CreateTeamRequest) => Promise<void>;
}

export function CreateAgentModal({
  open,
  initialMode = "agent",
  initialTemplate = null,
  templates,
  runners,
  onClose,
  onCreateAgent,
  onCreateTeam,
}: CreateAgentModalProps) {
  const t = useT();
  const [mode, setMode] = useState<"agent" | "team">(initialMode);
  const [templateId, setTemplateId] = useState<string>("custom");
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [runnerId, setRunnerId] = useState("brain:default");
  const [budgetCap, setBudgetCap] = useState("2.00");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const catalog = templates.length > 0 ? templates : FALLBACK_STARTER_TEMPLATES;
  const singleTemplates = useMemo(() => catalog.filter((tpl) => !tpl.is_team), [catalog]);

  useEffect(() => {
    if (!open) return;
    setMode(initialTemplate?.is_team ? "team" : initialMode);
    setTemplateId(initialTemplate && !initialTemplate.is_team ? initialTemplate.id : "custom");
    setName(initialTemplate?.name ?? "");
    setPrompt(initialTemplate?.suggested_prompt ?? "");
    setRunnerId(
      initialTemplate?.default_runner_id ||
        runners.find((r) => r.available)?.id ||
        "brain:default",
    );
    setBudgetCap("2.00");
    setError(null);
    setSubmitting(false);
  }, [open, initialMode, initialTemplate, runners]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const templateOptions = useMemo<BrandedSelectOption[]>(
    () => [
      { value: "custom", label: tr(t, "agents.create_modal.template_none", "Custom") },
      ...singleTemplates.map((tpl) => ({
        value: tpl.id,
        label: tpl.name,
        description: tpl.description,
      })),
    ],
    [singleTemplates, t],
  );

  const runnerOptions = useMemo<BrandedSelectOption[]>(() => {
    if (runners.length === 0) {
      return [{ value: "brain:default", label: "Default Brain" }];
    }
    return runners.map((r) => ({
      value: r.id,
      label: r.label,
      hint: r.available ? r.kind : tr(t, "agents.inspector.runner_unavailable", "Unavailable"),
      description: r.unavailable_reason ?? undefined,
      disabled: !r.available,
    }));
  }, [runners, t]);

  if (!open) return null;

  const handleTemplateSelect = (val: string) => {
    setTemplateId(val);
    if (val === "custom") return;
    const found = singleTemplates.find((tpl) => tpl.id === val);
    if (found) {
      if (!name.trim()) setName(found.name);
      setPrompt(found.suggested_prompt || found.description);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    const parsedBudget = Number(budgetCap);
    const validBudget =
      Number.isFinite(parsedBudget) && parsedBudget > 0 ? parsedBudget : undefined;
    try {
      if (mode === "team") {
        await onCreateTeam({
          template_id: "starter-team-3",
          ...(name.trim() ? { name: name.trim() } : {}),
          ...(prompt.trim() ? { prompt: prompt.trim() } : {}),
          runner_id: runnerId,
          ...(validBudget !== undefined ? { budget_usd_cap: validBudget } : {}),
        });
      } else {
        await onCreateAgent({
          ...(templateId !== "custom" ? { template_id: templateId } : {}),
          ...(name.trim() ? { name: name.trim() } : {}),
          ...(prompt.trim() ? { prompt: prompt.trim() } : {}),
          runner_id: runnerId,
          ...(validBudget !== undefined ? { budget_usd_cap: validBudget } : {}),
        });
      }
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create.");
    } finally {
      setSubmitting(false);
    }
  };

  const submitDisabled =
    submitting || (mode === "agent" && templateId === "custom" && prompt.trim().length === 0);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="create-agent-modal-title"
      data-testid="create-agent-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 p-4"
    >
      <div className="w-full max-w-[560px] rounded-lg border border-border-strong bg-popover p-block shadow-float">
        <div className="flex items-center justify-between gap-2">
          <h2
            id="create-agent-modal-title"
            className="text-lg font-semibold text-foreground-strong"
          >
            {tr(t, "agents.create_modal.title", "New agent")}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label={tr(t, "agents.create_modal.close", "Close")}
            className="rounded-md p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div
          role="tablist"
          className="mt-4 grid grid-cols-2 gap-1 rounded-md border border-border bg-card p-0.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "agent"}
            data-testid="create-mode-single"
            onClick={() => setMode("agent")}
            className={cn(
              "rounded-control px-3 py-1.5 text-sm font-medium transition-colors duration-fast",
              mode === "agent"
                ? "bg-secondary text-foreground-strong shadow-rim"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {tr(t, "agents.create_modal.mode_single", "Single agent")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "team"}
            data-testid="create-mode-team"
            onClick={() => setMode("team")}
            className={cn(
              "flex items-center justify-center gap-1.5 rounded-control px-3 py-1.5 text-sm font-medium transition-colors duration-fast",
              mode === "team"
                ? "bg-secondary text-foreground-strong shadow-rim"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Users className="h-3.5 w-3.5" />
            <span>{tr(t, "agents.create_modal.mode_team", "Starter team")}</span>
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-4">
          {mode === "team" ? (
            <div
              data-testid="starter-team-preview"
              className="rounded-lg border border-border bg-card p-4 shadow-rim"
            >
              <div className="text-sm font-semibold text-foreground-strong">
                {tr(t, "agents.create_modal.team_preview_title", "Hub-and-Spoke topology")}
              </div>
              <p className="mt-1 text-xs text-foreground-secondary">
                {tr(
                  t,
                  "agents.create_modal.team_preview_body",
                  "Creates 1 coordinator hub agent and 2 specialist agents sharing one team scope.",
                )}
              </p>
              <div className="mt-3 space-y-2">
                <div className="flex items-center justify-between rounded-md border border-border-strong bg-secondary px-3 py-2 text-xs">
                  <span className="font-medium text-foreground-strong">
                    {tr(t, "agents.create_modal.team_role_coordinator", "Coordinator (Hub)")}
                  </span>
                  <span className="font-mono text-muted-foreground">hub</span>
                </div>
                <div className="grid grid-cols-2 gap-2 pl-4">
                  <div className="rounded-md border border-border bg-secondary px-3 py-2 text-xs text-foreground">
                    {tr(t, "agents.create_modal.team_role_researcher", "Research specialist")}
                  </div>
                  <div className="rounded-md border border-border bg-secondary px-3 py-2 text-xs text-foreground">
                    {tr(t, "agents.create_modal.team_role_executor", "Execution specialist")}
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-1.5">
              <span className="text-xs font-medium text-muted-foreground">
                {tr(t, "agents.create_modal.template_label", "Template")}
              </span>
              <BrandedSelect
                value={templateId}
                options={templateOptions}
                onValueChange={handleTemplateSelect}
                ariaLabel={tr(t, "agents.create_modal.template_label", "Template")}
              />
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="create-agent-name" className="text-xs font-medium text-muted-foreground">
              {tr(t, "agents.create_modal.name_label", "Name (optional)")}
            </label>
            <Input
              id="create-agent-name"
              data-testid="create-modal-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={tr(
                t,
                "agents.create_modal.name_placeholder",
                "Leave blank to derive from prompt",
              )}
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="create-agent-prompt"
              className="text-xs font-medium text-muted-foreground"
            >
              {tr(t, "agents.create_modal.prompt_label", "Role and instructions")}
            </label>
            <Textarea
              id="create-agent-prompt"
              data-testid="create-modal-prompt"
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder={tr(
                t,
                "agents.create_modal.prompt_placeholder",
                "Describe what the agent should accomplish and its constraints...",
              )}
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <span className="text-xs font-medium text-muted-foreground">
                {tr(t, "agents.create_modal.runner_label", "Runner")}
              </span>
              <BrandedSelect
                value={runnerId}
                options={runnerOptions}
                onValueChange={setRunnerId}
                ariaLabel={tr(t, "agents.create_modal.runner_label", "Runner")}
              />
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor="create-agent-budget"
                className="text-xs font-medium text-muted-foreground"
              >
                {tr(t, "agents.create_modal.budget_label", "Budget cap (USD)")}
              </label>
              <Input
                id="create-agent-budget"
                type="number"
                min="0.01"
                step="0.01"
                value={budgetCap}
                onChange={(e) => setBudgetCap(e.target.value)}
                className="tabular-nums"
              />
            </div>
          </div>

          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={submitting}>
              {tr(t, "agents.create_modal.cancel", "Cancel")}
            </Button>
            <Button type="submit" disabled={submitDisabled} data-testid="create-modal-submit-btn">
              {submitting
                ? tr(t, "agents.empty.creating", "Creating...")
                : mode === "team"
                  ? tr(t, "agents.create_modal.submit_team", "Create team")
                  : tr(t, "agents.create_modal.submit_single", "Create agent")}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
