import { useState, type FormEvent } from "react";
import { ArrowRight, Users } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { CreateAgentRequest, StarterTemplate } from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import { FALLBACK_STARTER_TEMPLATES, tr } from "./agentsFormat";

export interface EmptyAgentsHeroProps {
  templates: readonly StarterTemplate[];
  creating: boolean;
  error: string | null;
  onCreateAgent: (input: CreateAgentRequest) => Promise<void>;
  onOpenStarterTeam: (template?: StarterTemplate) => void;
}

export function EmptyAgentsHero({
  templates,
  creating,
  error,
  onCreateAgent,
  onOpenStarterTeam,
}: EmptyAgentsHeroProps) {
  const t = useT();
  const [prompt, setPrompt] = useState("");
  const [pendingTemplateId, setPendingTemplateId] = useState<string | null>(null);

  const cards = templates.length > 0 ? templates.slice(0, 4) : FALLBACK_STARTER_TEMPLATES;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = prompt.trim();
    if (!trimmed || creating) return;
    setPendingTemplateId(null);
    await onCreateAgent({ prompt: trimmed });
  };

  const handleSelectTemplate = async (template: StarterTemplate) => {
    if (creating) return;
    const isTeam = template.is_team || template.id.includes("team");
    if (isTeam) {
      onOpenStarterTeam(template);
      return;
    }
    setPendingTemplateId(template.id);
    try {
      await onCreateAgent({
        template_id: template.id,
        name: template.name,
        description: template.description,
        prompt: template.suggested_prompt || template.description,
      });
    } finally {
      setPendingTemplateId(null);
    }
  };

  return (
    <div
      data-testid="empty-agents-hero"
      className="flex flex-1 items-center justify-center overflow-y-auto bg-background px-6 py-10"
    >
      <div className="w-full max-w-[560px] space-y-6">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="rounded-lg border border-border bg-card p-block shadow-rim"
        >
          <h1 className="text-xl font-medium text-foreground-strong">
            {tr(t, "agents.empty.title", "Create your first agent")}
          </h1>
          <p className="mt-1 text-sm text-foreground-secondary">
            {tr(
              t,
              "agents.empty.subtitle",
              "Describe what this agent should handle, or start from a template.",
            )}
          </p>

          <div className="mt-4">
            <label htmlFor="empty-agent-prompt" className="sr-only">
              {tr(t, "agents.create_modal.prompt_label", "Role and instructions")}
            </label>
            <Textarea
              id="empty-agent-prompt"
              data-testid="empty-agent-prompt"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={3}
              disabled={creating}
              placeholder={tr(
                t,
                "agents.empty.prompt_placeholder",
                "Describe the agent's job, tools, and boundaries...",
              )}
              className="min-h-[96px] resize-none text-base"
            />
          </div>

          {error && (
            <p role="alert" className="mt-3 text-sm text-destructive">
              {error}
            </p>
          )}

          <div className="mt-4 flex items-center justify-end gap-3">
            <Button
              type="submit"
              data-testid="empty-create-agent-btn"
              disabled={creating || prompt.trim().length === 0}
            >
              {creating && pendingTemplateId === null
                ? tr(t, "agents.empty.creating", "Creating...")
                : tr(t, "agents.empty.create_cta", "Create agent")}
            </Button>
          </div>
        </form>

        <div className="space-y-2.5">
          <p className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.empty.templates_heading", "Starter templates")}
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {cards.map((template) => {
              const isTeam = template.is_team || template.id.includes("team");
              const busy = creating && pendingTemplateId === template.id;
              return (
                <button
                  key={template.id}
                  type="button"
                  disabled={creating}
                  data-testid={`starter-template-${template.id}`}
                  onClick={() => void handleSelectTemplate(template)}
                  className={cn(
                    "group flex flex-col justify-between rounded-lg border border-border bg-card p-4 text-left shadow-rim",
                    "transition-colors duration-fast hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    "disabled:pointer-events-none disabled:opacity-50",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="flex items-center gap-1.5 text-sm font-semibold text-foreground-strong">
                      {isTeam && <Users className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
                      <span>{template.name}</span>
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform duration-fast group-hover:translate-x-0.5" />
                  </div>
                  <p className="mt-1.5 text-xs text-foreground-secondary">
                    {busy
                      ? tr(t, "agents.empty.creating", "Creating...")
                      : template.description}
                  </p>
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
