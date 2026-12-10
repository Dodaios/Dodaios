import { useState } from "react";
import { Plus, Trash2, X } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BrandedSelect, type BrandedSelectOption } from "@/components/ui/select";
import type { RoutineAutonomy, ToolOverrideMode, ToolPolicy } from "@/lib/agentsApi";
import { tr } from "./agentsFormat";

export interface InspectorPolicySectionProps {
  toolPolicy: ToolPolicy;
  toolOverrides: Record<string, ToolOverrideMode>;
  reviewRules: readonly string[];
  routineAutonomy: RoutineAutonomy;
  budgetCap: string;
  changeNote: string;
  deleting: boolean;
  onToolPolicyChange: (policy: ToolPolicy) => void;
  onToolOverridesChange: (next: Record<string, ToolOverrideMode>) => void;
  onReviewRulesChange: (next: string[]) => void;
  onRoutineAutonomyChange: (autonomy: RoutineAutonomy) => void;
  onBudgetCapChange: (value: string) => void;
  onChangeNoteChange: (value: string) => void;
  onDelete: () => Promise<void>;
}

export function InspectorPolicySection({
  toolPolicy,
  toolOverrides,
  reviewRules,
  routineAutonomy,
  budgetCap,
  changeNote,
  deleting,
  onToolPolicyChange,
  onToolOverridesChange,
  onReviewRulesChange,
  onRoutineAutonomyChange,
  onBudgetCapChange,
  onChangeNoteChange,
  onDelete,
}: InspectorPolicySectionProps) {
  const t = useT();
  const [newToolName, setNewToolName] = useState("");
  const [newToolMode, setNewToolMode] = useState<ToolOverrideMode>("always_allow");
  const [newRule, setNewRule] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const toolPolicyOptions: BrandedSelectOption[] = [
    { value: "ask", label: tr(t, "agents.inspector.policy_ask", "Ask on writes") },
    { value: "auto_review", label: tr(t, "agents.inspector.policy_auto_review", "Auto review") },
    { value: "always_ask", label: tr(t, "agents.inspector.policy_always_ask", "Always ask") },
    { value: "bypass_safe", label: tr(t, "agents.inspector.policy_bypass_safe", "Bypass safe reads") },
  ];

  const overrideModeOptions: BrandedSelectOption[] = [
    { value: "always_allow", label: tr(t, "agents.inspector.override_always_allow", "Always allow") },
    { value: "always_ask", label: tr(t, "agents.inspector.override_always_ask", "Always ask") },
  ];

  const autonomyOptions: BrandedSelectOption[] = [
    {
      value: "approval_required",
      label: tr(t, "agents.inspector.autonomy_approval_required", "Approval required"),
    },
    {
      value: "budget_autonomous",
      label: tr(t, "agents.inspector.autonomy_budget_autonomous", "Budget autonomous"),
    },
    {
      value: "manual_only",
      label: tr(t, "agents.inspector.autonomy_manual_only", "Manual only"),
    },
  ];

  const handleAddOverride = () => {
    const trimmed = newToolName.trim();
    if (!trimmed) return;
    onToolOverridesChange({ ...toolOverrides, [trimmed]: newToolMode });
    setNewToolName("");
  };

  const handleAddRule = () => {
    const trimmed = newRule.trim();
    if (!trimmed) return;
    onReviewRulesChange([...reviewRules, trimmed]);
    setNewRule("");
  };

  const handleDeleteClick = () => {
    if (!confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    void onDelete();
  };

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <section className="space-y-3 rounded-lg border border-border bg-card p-block shadow-rim">
        <div className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.tool_policy_label", "Tool policy")}
          </span>
          <BrandedSelect
            value={toolPolicy}
            options={toolPolicyOptions}
            onValueChange={(v) => onToolPolicyChange(v as ToolPolicy)}
            ariaLabel={tr(t, "agents.inspector.tool_policy_label", "Tool policy")}
          />
        </div>

        <div className="space-y-2 pt-1">
          <span className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.tool_overrides_label", "Per-tool overrides")}
          </span>
          <div className="flex items-center gap-2">
            <Input
              value={newToolName}
              onChange={(e) => setNewToolName(e.target.value)}
              placeholder={tr(
                t,
                "agents.inspector.override_tool_placeholder",
                "Tool name (e.g. shell_exec)",
              )}
              className="font-mono text-sm"
              style={{ fontVariantLigatures: "none" }}
            />
            <div className="w-40 shrink-0">
              <BrandedSelect
                value={newToolMode}
                options={overrideModeOptions}
                onValueChange={(v) => setNewToolMode(v as ToolOverrideMode)}
                ariaLabel="Override mode"
              />
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-label={tr(t, "agents.inspector.override_add", "Add override")}
              onClick={handleAddOverride}
            >
              <Plus className="h-3.5 w-3.5" />
            </Button>
          </div>
          {Object.entries(toolOverrides).map(([toolName, mode]) => (
            <div
              key={toolName}
              className="flex items-center justify-between gap-2 rounded-md border border-border bg-secondary px-2.5 py-1.5 text-xs"
            >
              <code
                className="truncate font-mono text-foreground"
                style={{ fontVariantLigatures: "none" }}
              >
                {toolName}
              </code>
              <div className="flex items-center gap-2">
                <span className="font-mono text-muted-foreground">{mode}</span>
                <button
                  type="button"
                  onClick={() => {
                    const next = { ...toolOverrides };
                    delete next[toolName];
                    onToolOverridesChange(next);
                  }}
                  aria-label={`Remove ${toolName}`}
                  className="text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>

        <div className="space-y-2 pt-1">
          <span className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.review_rules_label", "Plain-English review rules")}
          </span>
          <div className="flex items-center gap-2">
            <Input
              value={newRule}
              onChange={(e) => setNewRule(e.target.value)}
              placeholder={tr(t, "agents.inspector.review_rule_placeholder", "Add a review rule...")}
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-label={tr(t, "agents.inspector.review_rule_add", "Add rule")}
              onClick={handleAddRule}
            >
              <Plus className="h-3.5 w-3.5" />
            </Button>
          </div>
          {reviewRules.map((rule, index) => (
            <div
              key={`${index}-${rule.slice(0, 12)}`}
              className="flex items-center justify-between gap-2 rounded-md border border-border bg-secondary px-2.5 py-1.5 text-xs"
            >
              <span className="break-words text-foreground">{rule}</span>
              <button
                type="button"
                onClick={() => onReviewRulesChange(reviewRules.filter((_, i) => i !== index))}
                aria-label={`Remove rule ${index + 1}`}
                className="shrink-0 text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </section>

      <section className="space-y-4 rounded-lg border border-border bg-card p-block shadow-rim">
        <div className="space-y-1.5">
          <span className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.autonomy_label", "Routine autonomy")}
          </span>
          <BrandedSelect
            value={routineAutonomy}
            options={autonomyOptions}
            onValueChange={(v) => onRoutineAutonomyChange(v as RoutineAutonomy)}
            ariaLabel={tr(t, "agents.inspector.autonomy_label", "Routine autonomy")}
          />
        </div>

        <div className="space-y-1.5">
          <label htmlFor="spec-budget" className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.budget_label", "Budget cap (USD)")}
          </label>
          <Input
            id="spec-budget"
            type="number"
            min="0.01"
            step="0.01"
            value={budgetCap}
            onChange={(e) => onBudgetCapChange(e.target.value)}
            className="tabular-nums"
          />
        </div>

        <div className="space-y-1.5">
          <label htmlFor="spec-change-note" className="text-xs font-medium text-muted-foreground">
            {tr(t, "agents.inspector.change_note_label", "Change note")}
          </label>
          <Input
            id="spec-change-note"
            value={changeNote}
            onChange={(e) => onChangeNoteChange(e.target.value)}
            placeholder={tr(
              t,
              "agents.inspector.change_note_placeholder",
              "Summary of this revision...",
            )}
          />
        </div>

        <div className="border-t border-border pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={deleting}
              data-testid="inspector-delete-btn"
              onClick={handleDeleteClick}
              className="text-destructive hover:text-destructive"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>
                {confirmDelete
                  ? tr(t, "agents.inspector.delete_confirm", "Delete this agent and its sessions?")
                  : tr(t, "agents.inspector.delete_cta", "Delete agent")}
              </span>
            </Button>
            {confirmDelete && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setConfirmDelete(false)}
              >
                {tr(t, "agents.create_modal.cancel", "Cancel")}
              </Button>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
