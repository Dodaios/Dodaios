import { useSpeedConsent, useSpeeds } from "@/components/agentchat/ComposerSpeed";
import { lazy, Suspense, useCallback, useMemo, useRef, useState } from "react";
import { Pause, Plus, Zap } from "lucide-react";
import { brainValue, shortModelLabel, splitBrainValue } from "@/components/agentchat/brainValue";
import { ComposerBrainPicker, type BrainSection } from "@/components/agentchat/ComposerBrainPicker";
import { useModeText } from "@/components/agentchat/useModeText";
import { AgentMark } from "@/components/agentic/AgentMark";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { Combobox, type ComboboxGroup, type ComboboxOption } from "@/components/ui/combobox";
import { useT } from "@/i18n";
import { defaultHarness } from "./threadModel";
import { ConnectAgentRow, canConnect } from "./ConnectAgentRow";
import { ComposerQuotaBar, summarizePlanUsage, usePlanUsages } from "./ThreadPlanUsage";
import { isApiRunner, type CuratedModel, type ModelSpeed } from "@/lib/agentChatApi";
import { isCloudTarget } from "@/lib/agentCloudApi";
import { isProviderEnabled, offeredModels, useSavedDisabledProviders, useSavedHiddenModels } from "@/lib/agentProviderPrefs";
import { effortLadder } from "@/lib/effortLadder";
import { noteOfferedModels } from "@/lib/modelPreferences";
import { rankModels } from "@/lib/modelRanking";
import { formatModelCost, formatModelUseCase, modelSearchExtras } from "@/lib/modelPresentation";
import { ModelCostTag } from "@/components/agentchat/ModelCostTag";
import { planReturnMode, type ComposerDraft, type ProviderOption } from "@/store/agentChat";

/**
 * The picks under a thread's composer: which coding agent and model answer,
 * how hard it thinks and how fast it runs (one menu), and how much it may do
 * without asking. Quiet text buttons until opened; each
 * opens the app's own searchable list.
 */

/** One quiet control in the composer's toolbar: 28 px, medium weight, a lift on hover. */
const TRIGGER = "h-7 w-auto max-w-[240px] gap-1.5 rounded-lg bg-transparent px-2.5 py-0 text-sm font-medium text-foreground-secondary hover:bg-secondary hover:text-foreground";
const AgentInstallDialog = lazy(() => import("@/components/agentic/AgentInstallDialog").then((module) => ({ default: module.AgentInstallDialog })));

/** Existing Devin threads must reach the account gate even after sign-out. */
export function canSubmitToProvider(provider: ProviderOption | null): boolean {
  return Boolean(provider && (provider.connected || (provider.agent === "devin" && provider.cli_installed === true)));
}

/** Both Devin rows share one binary, so one install action serves the picker. */
export function DevinInstallOffer({ providers, onInstalled }: {
  providers: ProviderOption[];
  onInstalled: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  if (!providers.some((row) => row.id === "devin" && row.cli_installed === false)) return null;
  return <>
    <button type="button" data-testid="devin-install-offer" onClick={() => setOpen(true)}
      className="rounded-md border border-border px-2 py-1 text-xs text-foreground hover:bg-secondary">
      {t("ide_panes.picker.install")} Devin
    </button>
    {open && <Suspense fallback={null}><AgentInstallDialog agent="devin" displayName="Devin" onClose={() => { setOpen(false); onInstalled(); }} /></Suspense>}
  </>;
}

/** The hairline between two toolbar controls. */
function Separator() {
  return <span aria-hidden className="mx-0.5 hidden h-4 w-px shrink-0 bg-border sm:block" />;
}

/** The name a coding agent goes by, not its API brand ("Claude Code", not "Anthropic Claude"). */
export function agentName(provider: Pick<ProviderOption, "agent" | "label">): string {
  switch (provider.agent) {
    case "claude": return "Claude Code";
    case "codex": return "Codex";
    default: return provider.label;
  }
}

/**
 * A row's own mark: a coding agent's, or the provider's logo for a seat that
 * is an API behind a key. Never a letter in a box.
 */
export function ProviderMark({ provider }: { provider: ProviderOption }) {
  return provider.agent
    ? <AgentMark agent={provider.agent} label={provider.label} logoUrl={provider.logoUrl} variant="plain" size="sm" />
    : <ProviderLogo providerId={provider.id} label={provider.label} size="sm" />;
}

const EFFORTS = new Set(["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "ultracode"]);

/** An effort level in the chat's own words ("" is the agent's default). */
function effortLabel(level: string, t: (key: string) => string): string {
  if (!level) return t("agent_chat.effort_default");
  return EFFORTS.has(level) ? t(`agent_chat.effort_${level}`) : level;
}

/** The models a provider row offers: its live list when it has one, else the curated one. */
export function modelsOf(provider: ProviderOption, liveModels: Record<string, CuratedModel[]>): CuratedModel[] {
  const live = liveModels[provider.id];
  return provider.models_source === "live" && live && live.length ? live : provider.curated_models ?? [];
}

/** What a model the list does not hold is called: "claude-x[1m]" by the name of "claude-x". */
function modelName(id: string, models: CuratedModel[]): string {
  const base = id.replace(/\[1m\]$/i, "");
  return models.find((model) => model.id === base)?.label || id;
}

/** A retired CLI stays listed for whoever has it installed or a thread on it. */
function isOffered(provider: ProviderOption, pick: string): boolean {
  return !provider.successor || provider.cli_installed !== false || provider.id === pick;
}

export function AgentModelPicker({
  providers: listed,
  liveModels,
  draft,
  lockedProvider,
  lockedHint,
  handoverFrom = null,
  subagentModel = "",
  onPick,
  onOpen,
  adding = "",
  testId = "thread-model-picker",
}: {
  providers: ProviderOption[];
  liveModels: Record<string, CuratedModel[]>;
  draft: ComposerDraft;
  /** Non-null while switching to another provider is disabled (e.g. a turn is actively running). */
  lockedProvider: string | null;
  /** Optional hint shown on locked providers; defaults to `ide_threads.hint_new_thread`. */
  lockedHint?: string;
  /** Current provider of an already-started idle thread: other connected providers show a context-handover hint. */
  handoverFrom?: string | null;
  /** The model of the sub-agent open on screen; it stands in for the pick, which cannot change it. */
  subagentModel?: string;
  onPick: (provider: string, model: string) => void;
  /** The list was opened: the moment to ask the CLIs for newer models. */
  onOpen?: () => void;
  /** Adds a further model instead of showing the pick: a plus with this name. */
  adding?: string;
  testId?: string;
}) {
  const t = useT();
  const olderLabel = t("agent_chat.older_models");
  const effectiveLockedHint = lockedHint ?? t("ide_threads.hint_new_thread");
  const handoverHint = t("ide_threads.hint_context_handover");
  const notInstalledHint = t("agent_chat.provider_not_installed");
  const connectFirstHint = t("ide_threads.hint_connect_first");
  const saved = useSavedHiddenModels((state) => state.hidden);
  const [openCount, setOpenCount] = useState(0);
  const planUsages = usePlanUsages(openCount, !draft.computerId);
  const savedDisabled = useSavedDisabledProviders((state) => state.disabled);
  const onCloud = isCloudTarget(draft.computerId);
  const selected = listed.find((row) => row.id === draft.provider);
  const source = selected?.model_source_id;
  const harnesses = listed.filter((row) => row.harness_agent && row.model_source_id === source);
  const seatFor = useCallback((provider: ProviderOption) => {
    if (!provider.model_source_id) return provider;
    if (provider.id === source && selected) return selected;
    return defaultHarness(listed, provider.id) ?? provider;
  }, [listed, selected, source]);
  const [inventory, setInventory] = useState<CuratedModel[] | null>();
  const request = useRef(0);
  const open = () => {
    onOpen?.();
    if (!listed.some((row) => row.model_source_id === "ollama")) return;
    const token = ++request.current;
    setInventory((previous) => previous ?? undefined);
    void fetch("/api/agent-chat/coding-models/ollama").then(async (response) => {
      if (!response.ok) throw new Error("inventory unavailable");
      const rows = await response.json();
      if (!Array.isArray(rows)) throw new Error("invalid inventory");
      noteOfferedModels("ollama", "coding", (rows as CuratedModel[]).filter((model) => model.tools));
      if (token === request.current) setInventory(rows);
    }).catch(() => { if (token === request.current) setInventory(null); });
  };
  const providers = useMemo(() => listed.filter((provider) =>
    (!provider.model_source_id || provider.model_source_id === provider.id) && isOffered(provider, draft.provider) && isProviderEnabled(provider, savedDisabled)), [listed, draft.provider, savedDisabled]);
  const groups = useMemo<ComboboxGroup[]>(() => providers.map((provider) => {
    const seat = seatFor(provider);
    const locked = lockedProvider !== null && seat.id !== lockedProvider;
    const cloudModelLocked = onCloud && provider.id === draft.provider && provider.cloud?.supports_model === false;
    const handover = !locked && handoverFrom !== null && seat.id !== handoverFrom && seat.connected;
    const disabled = !seat.connected || locked || cloudModelLocked || Boolean(provider.harness && draft.computerId);
    const hint = locked
      ? effectiveLockedHint
      : cloudModelLocked && provider.cloud
        ? t("ide_threads.hint_cloud_managed_model").replace("{{cloud}}", provider.cloud.label)
        : !seat.connected
          ? (seat.cli_installed === false ? notInstalledHint : connectFirstHint)
          : handover
            ? handoverHint
            : undefined;
    const access = provider.keyless ? "local" : isApiRunner(provider.runner) ? "api" : "subscription";
    const icon = <ProviderMark provider={provider} />;
    // Whose model a row is, on a quiet second line under its name.
    const owner = (note?: string, tip?: string) => <span className="inline-flex min-w-0 items-center gap-1.5" title={tip}>
      <span className="inline-flex shrink-0 scale-[0.86]">{icon}</span>
      <span className="truncate">{[agentName(provider), provider.account_label, note, tip].filter(Boolean).join(" · ")}</span>
    </span>;
    // Models switched off on the API Keys page stay out; the current pick stays.
    const current = provider.id === draft.provider ? draft.model : "";
    const models = offeredModels(provider, modelsOf(provider, liveModels), current, saved).filter((model) => model.id);
    const toOption = (model: CuratedModel): ComboboxOption => {
      const useCase = formatModelUseCase(model, t);
      const cost = !disabled ? formatModelCost(model, { access }, t) : null;
      const extras = modelSearchExtras(model, { access }, t);
      return {
        value: brainValue(provider.id, model.id),
        label: model.label || model.id,
        // The agent's mark sits beside the trigger, so it names only the model.
        triggerLabel: shortModelLabel(model.label || model.id, agentName(provider)),
        badge: useCase?.badge,
        description: owner(model.note, useCase?.tip),
        hint: hint ?? (cost ? <ModelCostTag cost={cost} /> : undefined),
        searchText: extras ? `${model.id} ${agentName(provider)} ${extras}` : `${model.id} ${agentName(provider)}`,
        disabled,
      };
    };
    if (provider.model_source_id) {
      const shown = offeredModels(provider, inventory ?? [], seat.id === draft.provider ? draft.model : "", saved);
      const options = shown.map((model) => {
        const cloud = model.cloud;
        const location = t(cloud ? "ide_threads.model_cloud" : "ide_threads.model_local");
        const note = model.tools ? location : location + " \u00b7 " + t("ide_threads.model_unavailable");
        return { ...toOption(model), description: owner(note), disabled: disabled || !model.tools };
      });
      const empty = inventory === undefined ? t("ide_threads.model_loading") : inventory === null ? t("ide_threads.model_offline") : t("ide_threads.model_empty");
      return { id: provider.id, label: agentName(provider), options: options.length ? options : [
        { value: brainValue(provider.id, ""), label: empty, disabled: true },
      ] };
    }
    // Newest of each model line first; earlier versions fold away.
    const ranked = rankModels(models);
    return {
      id: provider.id,
      label: agentName(provider),
      options: ranked.current.length || ranked.older.length
        ? ranked.current.map(toOption)
        // A CLI that publishes no model list can only be picked as itself;
        // the row carries the agent's name, never a "Default model" label.
        : [{ value: brainValue(provider.id, ""), label: agentName(provider), description: owner(), hint, disabled, searchText: agentName(provider) }],
      more: ranked.older.length ? { label: olderLabel, options: ranked.older.map(toOption) } : undefined,
    };
  }), [providers, inventory, seatFor, draft.computerId, liveModels, lockedProvider, handoverFrom, draft.provider, draft.model, onCloud, saved, olderLabel, effectiveLockedHint, handoverHint, notInstalledHint, connectFirstHint, t]);
  // The rail on the panel's left: one mark per coding agent, plus favourites.
  const sections = useMemo<BrainSection[]>(() => providers.map((provider) => {
    const reading = !draft.computerId && provider.agent && !isApiRunner(provider.runner)
      ? planUsages[provider.agent]
      : undefined;
    const quota = summarizePlanUsage(reading, t);
    return {
      id: provider.id,
      family: provider.id === "devin-cloud" ? provider.id : provider.family,
      access: provider.keyless ? "local" : isApiRunner(provider.runner) ? "api" : "subscription",
      label: agentName(provider),
      icon: <ProviderMark provider={provider} />,
      muted: !seatFor(provider).connected || (lockedProvider !== null && seatFor(provider).id !== lockedProvider),
      installed: provider.cli_installed,
      // A thread on another SSH computer runs on that computer's login, not on this one's.
      // A provider-cloud thread still uses this computer's subscription login.
      connect: (!draft.computerId || isCloudTarget(draft.computerId)) && canConnect(provider)
        ? <ConnectAgentRow provider={provider} name={agentName(provider)} /> : undefined,
      quota: quota ? { percent: quota.percent, severity: quota.severity, label: quota.summary } : undefined,
      quotaHeader: quota && reading ? <ComposerQuotaBar reading={reading} /> : undefined,
    };
  }), [providers, lockedProvider, draft.computerId, planUsages, seatFor, t]);
  const picked = selected;
  if (subagentModel) {
    return <span data-testid="thread-model-picker-subagent" role="status" aria-label={t("ide_threads.agent_model_aria")}
      className="inline-flex h-8 min-w-0 max-w-[240px] items-center gap-1.5 px-2 text-sm font-medium text-foreground/80">
      {picked && <ProviderMark provider={picked} />}
      <span className="truncate">{subagentModel}</span>
    </span>;
  }
  const cloudManagedModel = onCloud && picked?.cloud?.supports_model === false;
  const cloudLabel = cloudManagedModel && picked?.cloud
    ? t("ide_threads.cloud_managed_model").replace("{{cloud}}", picked.cloud.label)
    : "";
  const cloudTitle = cloudManagedModel && picked?.cloud
    ? t("ide_threads.hint_cloud_managed_model").replace("{{cloud}}", picked.cloud.label)
    : "";
  // A model off the list keeps a readable name. A thread whose agent has not
  // said yet which model it runs shows the agent: one is chosen already.
  const runnerLabel = picked ? agentName(picked) : draft.provider;
  const modelLabel = modelName(draft.model, picked ? modelsOf(picked, liveModels) : []);
  // The mark beside the trigger names a known agent; only an unknown one keeps its name in words.
  const fullLabel = modelLabel ? [runnerLabel, modelLabel].filter(Boolean).join(" · ") : "";
  const fallbackLabel = modelLabel
    ? (picked ? shortModelLabel(modelLabel, runnerLabel) : fullLabel)
    : (lockedProvider !== null || handoverFrom !== null) && runnerLabel ? runnerLabel
    : t(providers.length ? "ide_threads.choose_agent" : "ide_threads.loading_agents");
  const picker = <>
    <ComposerBrainPicker agentRail testId={testId} ariaLabel={adding || t("ide_threads.agent_model_aria")} chevron={!adding}
    value={cloudManagedModel ? "" : brainValue(source ?? draft.provider, draft.model)} groups={groups} sections={sections} currentSection={source ?? draft.provider} onOpen={() => { setOpenCount((count) => count + 1); open(); }}
    onChange={(value) => {
      const [id, model] = splitBrainValue(value);
      const provider = providers.find((row) => row.id === id);
      if (provider) onPick(seatFor(provider).id, model);
    }}
    fallbackLabel={adding ? "" : cloudLabel || fallbackLabel} title={adding || cloudTitle || fullLabel || fallbackLabel} searchPlaceholder={t("ide_threads.search_agents_models")}
    triggerPrefix={adding ? <Plus aria-hidden className="h-3.5 w-3.5" /> : picked ? <ProviderMark provider={providers.find((row) => row.id === source) ?? picked} /> : undefined} />
    {source && harnesses.length > 0 && <Combobox ariaLabel={t("ide_threads.model_harness")} testId="thread-harness-picker"
      value={draft.provider} className={TRIGGER} triggerHint={false} fallbackLabel={selected?.harness ?? ""}
      groups={[{ id: "harness", options: harnesses.map((row) => {
        const agent = row.harness_agent!;
        const label = agentName({ agent, label: row.harness ?? row.label });
        return {
          value: row.id, label,
          icon: <AgentMark agent={agent} label={label} variant="plain" size="sm" />,
          disabled: !row.connected || Boolean(draft.computerId) || lockedProvider !== null,
          hint: !row.connected ? notInstalledHint : lockedProvider ? effectiveLockedHint : undefined,
        };
      }) }]} onChange={(id) => onPick(id, draft.model)} />}
  </>;
  if (handoverFrom !== null && lockedProvider === null) {
    return <span data-testid="thread-mid-switch-trigger" className="inline-flex min-w-0">{picker}</span>;
  }
  return picker;
}

/** The speed tiers the picked model offers ([] = no fast mode for it). */
export function speedsOf(provider: ProviderOption, liveModels: Record<string, CuratedModel[]>, model: string): ModelSpeed[] {
  const row = modelsOf(provider, liveModels).find((entry) => entry.id === model);
  return row?.speeds ?? [];
}

/** Speed rows share the effort menu; this prefix keeps their values apart. */
const SPEED = "speed:";

/** One bolt per step above the standard speed: Fast is one, Ultrafast two. */
function Bolts({ count, testId }: { count: number; testId?: string }) {
  return <span aria-hidden data-testid={testId} data-bolts={count} className="inline-flex shrink-0 items-center -space-x-1 text-accent">
    {Array.from({ length: count }, (_, index) => <Zap key={index} className="h-3.5 w-3.5 fill-current" />)}
  </span>;
}

/**
 * How hard the agent thinks and, where the model has one, its fast mode:
 * one menu with two picks. Claude Code's fast mode reads On / Off; Codex
 * lists the tiers the account has (Fast, Ultrafast). The trigger carries a
 * bolt per step above the standard speed.
 */
export function EffortPicker({ provider, draft, liveModels, onPick, onPickSpeed, separated = false }: {
  separated?: boolean;
  provider: ProviderOption | null;
  draft: ComposerDraft;
  liveModels: Record<string, CuratedModel[]>;
  onPick: (effort: string) => void;
  /** Absent = no fast-mode section (a surface that does not store a speed). */
  onPickSpeed?: (speed: string) => void;
}) {
  const t = useT();
  const levels = useMemo(
    () => (provider ? effortLadder(provider, modelsOf(provider, liveModels), draft.model) : []),
    [provider, liveModels, draft.model],
  );
  const fresh = useSpeeds(Boolean(onPickSpeed && provider?.speed_picker), draft, "agent");
  const speeds = useMemo(
    () => (provider && onPickSpeed && !draft.computerId ? (provider.speed_picker ? fresh : speedsOf(provider, liveModels, draft.model).filter((row) => row.cost)) : []),
    [provider, liveModels, draft.model, draft.computerId, onPickSpeed, fresh],
  );
  const consent = useSpeedConsent(speeds, draft, (id) => onPickSpeed?.(id));
  const hasEffort = !(levels.length === 0 || (levels.length === 1 && levels[0] === ""));
  const cloudEffortUnsupported = isCloudTarget(draft.computerId) && provider?.cloud?.supports_effort === false;
  if (!draft.speed && (cloudEffortUnsupported || (!hasEffort && speeds.length === 0))) return null;
  // A stored tier this model does not offer runs at the standard speed.
  const speedIndex = speeds.findIndex((tier) => tier.id === draft.speed);
  const speed = draft.speed ?? "";
  const bolts = speedIndex >= 0 ? Math.min(speedIndex + 1, 2) : 0;
  const groups: ComboboxGroup[] = [];
  if (hasEffort) {
    groups.push({ id: "effort", options: levels.map((level) => ({ value: level, label: effortLabel(level, t) })) });
  }
  if (speeds.length || draft.speed) {
    // One tier reads as a switch (On / Off); several keep their names (Fast, Ultrafast).
    const stale = draft.speed && speedIndex < 0;
    groups.push({
      id: "speed",
      label: t("agent_chat.speed_group"),
      options: [
        { value: SPEED, label: t("agent_chat.speed_off") },
        ...(stale ? [{ value: SPEED + draft.speed, label: t("agent_chat.speed_unavailable"), disabled: true }] : []),
        ...speeds.map((tier, index) => ({
          value: SPEED + tier.id,
          label: tier.label,
          badge: tier.cost === "extra" ? t("agent_chat.speed_paid") : undefined,
          trailing: <Bolts count={Math.min(index + 1, 2)} />,
        })),
      ],
    });
  }
  return <>
    {separated && <Separator />}
    <Combobox ariaLabel={t("agent_chat.pick_effort")} testId="thread-effort-picker" value={hasEffort ? draft.effort : SPEED + speed}
      groups={groups}
      isChecked={(value) => (value.startsWith(SPEED) ? value === SPEED + speed : value === draft.effort)}
      onChange={(value) => {
        if (!value.startsWith(SPEED)) return onPick(value);
        consent.request(value.slice(SPEED.length));
      }}
      fallbackLabel={hasEffort ? effortLabel(draft.effort, t) : t("agent_chat.speed_group")} triggerHint={false}
      triggerPrefix={bolts ? <Bolts count={bolts} testId="thread-speed-bolts" /> : undefined} className={TRIGGER} />
    {consent.dialog}
  </>;
}

const PLAN = "plan:";

/** Plan mode's mark: two filled bars, the agent holds before it acts. */
function PlanMark({ testId }: { testId?: string }) {
  return <Pause aria-hidden data-testid={testId} className="h-3.5 w-3.5 shrink-0 fill-current text-accent" />;
}

/**
 * What the agent may do without asking, and Plan mode: one menu with two
 * picks, the way the effort menu carries Fast Mode. Plan is not a rung of the
 * ladder here but an Off / On pick under it; while it is on, the trigger wears
 * the plan mark and names the mode Build returns to.
 */
export function AccessPicker({ provider, draft, onPick, onPlan, separated = false }: {
  separated?: boolean;
  provider: ProviderOption | null;
  draft: ComposerDraft;
  onPick: (mode: string) => void;
  /** Absent = no Plan mode section. */
  onPlan?: (on: boolean) => void;
}) {
  const t = useT();
  const modeText = useModeText();
  const all = provider?.permission_modes ?? [];
  const modes = all.filter((mode) => mode.id !== "plan");
  const cloudModeUnsupported = isCloudTarget(draft.computerId) && provider?.cloud?.supports_permission_mode === false;
  if (cloudModeUnsupported || modes.length === 0) return null;
  const hasPlan = Boolean(onPlan) && all.some((mode) => mode.id === "plan");
  const planOn = draft.permissionMode === "plan";
  const value = planOn ? planReturnMode(draft, provider) : draft.permissionMode;
  const groups: ComboboxGroup[] = [{
    id: "access",
    label: t("agent_chat.pick_permission"),
    // A name and one plain line under it. The description is a second line,
    // never a right-hand hint: a sentence-long hint pushed the name out of a
    // narrow list.
    options: modes.map((mode) => ({
      value: mode.id,
      label: mode.label,
      searchText: modeText(mode),
      description: modeText(mode),
    })),
  }];
  if (hasPlan) {
    groups.push({
      id: "plan",
      label: t("ide_threads.plan_group"),
      options: [
        { value: PLAN + "off", label: t("agent_chat.speed_off") },
        { value: PLAN + "on", label: t("agent_chat.speed_on"), trailing: <PlanMark /> },
      ],
    });
  }
  return <>
    {separated && <Separator />}
    <Combobox ariaLabel={t("ide_threads.access_aria")} testId="thread-access-picker" value={value}
      groups={groups}
      isChecked={(option) => (option.startsWith(PLAN) ? option === PLAN + (planOn ? "on" : "off") : option === value)}
      onChange={(option) => {
        if (!option.startsWith(PLAN)) onPick(option);
        else if ((option === PLAN + "on") !== planOn) onPlan?.(!planOn);
      }}
      fallbackLabel={provider?.other_modes?.find((mode) => mode.id === value)?.label || value || t("agent_chat.model_access")} triggerHint={false} panelMinWidth={400}
      triggerPrefix={hasPlan && planOn ? <PlanMark testId="thread-plan-mark" /> : undefined}
      className={TRIGGER} />
  </>;
}
