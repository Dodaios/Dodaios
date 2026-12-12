import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, FlaskConical, Loader2, LogOut } from "lucide-react";
import { useStatusLightStore } from "@/components/layout/statusLightStore";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { BaseUrlField, ProviderTestControl } from "@/components/providers/ProviderTierSection";
import { SubscriptionConnectButton, useSubscriptionWaiting } from "@/components/providers/SubscriptionConnectButton";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  deleteSecret,
  setCodexBinaryPath,
  switchSubagentProvider,
  testAgentCli,
  type AgentCliTestResult,
  type ProviderDescriptor,
  type SectionHealth,
} from "@/hooks/useProviders";
import { useT } from "@/i18n";
import { fetchAgentChatCatalog, fetchProviderModels, type CuratedModel } from "@/lib/agentChatApi";
import { APIKEYS_TAB_EVENT, requestedApiKeysProvider, takeRequestedApiKeysProvider } from "@/lib/apiKeysTab";
import {
  AGENT_PROVIDER_PREFS_KEY,
  EMPTY_AGENT_PROVIDER_PREFS,
  fetchAgentProviderPrefs,
  saveAgentProviderPrefs,
  toggled,
  useSavedDisabledProviders,
  useSavedHiddenModels,
  type AgentProviderPrefs,
} from "@/lib/agentProviderPrefs";
import type { AgentRowStatus, ProviderFamily, SubscriptionKind, useProviderFamilies } from "@/lib/providerFamilies";
import { SUBSCRIPTION_CLI, disconnectSubscription, useSubscriptionLogins } from "@/lib/subscriptionLogin";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { KeyField } from "./KeyField";
import { MissionBilling, type ProviderNamer } from "./MissionBilling";
import { SubscriptionAccounts } from "./SubscriptionAccounts";
import { accessPatch, familyAccess, nextDefault, onPatch, withPatch, type Access, type FamilyAccess } from "./agentAccess";
import { resolveProviderTrouble, type ProviderTrouble } from "./providerTrouble";
import { familyState, type FamilyState } from "./providers/familyState";
import {
  DetailHeader,
  ListRow,
  MasterDetail,
  ModelList,
  ModelListRow,
  Segmented,
  SettingsRow,
  SettingsSection,
} from "./settingsUi";

type FamiliesData = ReturnType<typeof useProviderFamilies>;

/** "codex-cli 0.160.0" → "v0.160.0"; anything without a version number as given. */
export function shortVersion(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const match = raw.match(/\d+\.\d+(?:\.\d+)?/);
  return match ? `v${match[0]}` : raw;
}

const SOCIETY_CATALOG_KEY = ["agent-chat", "catalog", "society"] as const;

function familyMatchesProvider(family: ProviderFamily, providerId: string): boolean {
  if (!providerId) return false;
  return (
    family.id === providerId
    || family.agent_ids.includes(providerId)
    || family.provider_ids.includes(providerId)
    || family.hidden_ids.includes(providerId)
  );
}

/**
 * The agents' provider choices and the one action that changes them: save a
 * patch, refresh every picker that reads them, and keep the default worker
 * on a company that is still on.
 */
function useAgentProviders(entriesFor: (prefs: AgentProviderPrefs) => FamilyAccess[], primary: string, onChanged: () => Promise<void>) {
  const t = useT();
  const client = useQueryClient();
  const pushToast = useEventStore((s) => s.pushToast);
  const prefsQuery = useQuery({ queryKey: AGENT_PROVIDER_PREFS_KEY, queryFn: fetchAgentProviderPrefs, staleTime: 30_000 });
  const prefs = prefsQuery.data ?? EMPTY_AGENT_PROVIDER_PREFS;
  const [busy, setBusy] = useState<string | null>(null);

  async function makeDefault(row: AgentRowStatus, label: string, quiet = false) {
    window.dispatchEvent(new CustomEvent("jarvis:provider-selection-pending", { detail: { section: "subagents", provider: row.jarvis } }));
    try {
      const result = await switchSubagentProvider(row.jarvis);
      if (!quiet || result.restart_required) {
        pushToast(
          "success",
          t(result.restart_required ? "providers_page.default_switched_restart" : "providers_page.default_switched").replace("{0}", label),
        );
      }
      window.dispatchEvent(new CustomEvent("jarvis:agent-switched"));
    } catch (cause) {
      window.dispatchEvent(new CustomEvent("jarvis:provider-switch-failed", { detail: { section: "subagents", provider: row.jarvis } }));
      pushToast("error", (cause as Error).message);
    }
  }

  async function save(familyId: string, patch: Partial<AgentProviderPrefs>) {
    if (busy) return;
    setBusy(familyId);
    try {
      const saved = await saveAgentProviderPrefs(patch);
      client.setQueryData(AGENT_PROVIDER_PREFS_KEY, saved);
      useSavedHiddenModels.setState({ hidden: saved.hidden_models });
      useSavedDisabledProviders.setState({ disabled: saved.disabled });
      void client.invalidateQueries({ queryKey: SOCIETY_CATALOG_KEY });
      void client.invalidateQueries({ queryKey: ["society", "providers"] });
      const next = nextDefault(entriesFor(withPatch(prefs, saved)), primary, familyId);
      if (next) await makeDefault(next, next.label ?? next.jarvis, true);
      await onChanged();
    } catch (cause) {
      pushToast("error", (cause as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function chooseDefault(row: AgentRowStatus, label: string) {
    if (busy) return;
    setBusy(row.jarvis);
    try {
      await makeDefault(row, label);
      await onChanged();
    } finally {
      setBusy(null);
    }
  }

  return { prefs, ready: prefsQuery.isSuccess, busy, save, chooseDefault };
}

type AgentProviders = ReturnType<typeof useAgentProviders>;

/**
 * The Agents tab: every company the assistant's agents can run on, as one
 * list beside the selected company's settings. Any number of companies are
 * on at once — each one connected is one more seat an agent can sit on.
 * Inside a company the person picks how it is reached (subscription or API
 * key) and which of its models the agents are offered.
 */
export function AgentsTab({
  data,
  providers,
  health,
  onProvidersChanged,
}: {
  data: FamiliesData;
  providers: ProviderDescriptor[];
  health: Record<string, SectionHealth | undefined>;
  onProvidersChanged: () => void;
}) {
  const t = useT();
  const { families, subscriptions, agents, reload } = data;
  const refresh = async () => {
    onProvidersChanged();
    await reload();
  };
  const states = useMemo<Record<string, FamilyState>>(() => {
    const ctx = { providers, subscriptions, agents, health };
    return Object.fromEntries((families ?? []).map((f) => [f.id, familyState(f, ctx)]));
  }, [families, providers, subscriptions, agents, health]);
  const mapping = agents?.mapping ?? [];
  const catalogQuery = useQuery({
    queryKey: SOCIETY_CATALOG_KEY,
    queryFn: () => fetchAgentChatCatalog("society"),
    staleTime: 60_000,
  });
  const cliInstalledById = useMemo<Record<string, boolean | null>>(() => {
    const map: Record<string, boolean | null> = {};
    for (const row of catalogQuery.data?.providers ?? []) {
      map[row.id] = row.cli_installed ?? null;
    }
    return map;
  }, [catalogQuery.data]);
  // Every coding-agent provider in backend popularity order (Claude Code, Codex,
  // Antigravity, Grok Build, Ollama 5th, then remaining coding agents and API
  // providers down to the generic local server).
  const listed = useMemo(
    () =>
      (families ?? []).filter(
        (f) =>
          Boolean(f.cli_agent)
          || (mapping.some((row) => f.agent_ids.includes(row.jarvis)) && (f.subscription || f.key_slot || f.local)),
      ),
    [families, mapping],
  );
  const cliInstalledFor = (f: ProviderFamily): boolean | null | undefined => {
    for (const id of f.agent_ids) {
      if (id in cliInstalledById) return cliInstalledById[id];
    }
    return undefined;
  };
  const entriesFor = (prefs: AgentProviderPrefs) =>
    listed.map((f) => familyAccess(f, mapping, prefs, states[f.id], cliInstalledFor(f)));
  const control = useAgentProviders(entriesFor, agents?.brain_primary ?? "", refresh);
  const entries = entriesFor(control.prefs);
  const light = useStatusLightStore((s) => s.light);
  const troubles = useMemo<Record<string, ProviderTrouble | null>>(
    () => Object.fromEntries(listed.map((f) => [f.id, resolveProviderTrouble(light, (id) => familyMatchesProvider(f, id), t)])),
    [listed, light, t],
  );

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [focusTick, setFocusTick] = useState(0);
  useEffect(() => {
    const onRequest = () => setFocusTick((count) => count + 1);
    window.addEventListener(APIKEYS_TAB_EVENT, onRequest);
    return () => window.removeEventListener(APIKEYS_TAB_EVENT, onRequest);
  }, []);
  useEffect(() => {
    if (!entries.length) return;
    const asked = requestedApiKeysProvider();
    if (asked) {
      const match = entries.find((fa) => familyMatchesProvider(fa.family, asked));
      if (match) {
        takeRequestedApiKeysProvider();
        setSelectedId(match.family.id);
        return;
      }
    }
    if (selectedId) return;
    const primary = entries.find((fa) => fa.rows.some((row) => row.is_active_brain));
    setSelectedId((primary ?? entries.find((fa) => fa.on) ?? entries[0]).family.id);
  }, [entries, selectedId, focusTick]);
  const selected = entries.find((fa) => fa.family.id === selectedId) ?? null;
  const providerName = useCallback<ProviderNamer>(
    (provider) => {
      const family = (families ?? []).find(
        (f) => f.id === provider || f.agent_ids.includes(provider) || f.provider_ids.includes(provider),
      );
      return family ? { label: displayName(family), logoId: logoOf(family) } : null;
    },
    [families],
  );

  return (
    <div className="flex flex-col gap-10" data-testid="apikeys-agents">
      <SettingsSection title={t("providers_page.agent_providers_title")} plain data-testid="agents-providers">
        <MasterDetail
          testId="agent-provider-list"
          list={entries.map((fa) => (
            <ProviderListRow
              key={fa.family.id}
              entry={fa}
              state={states[fa.family.id]}
              trouble={troubles[fa.family.id] ?? null}
              selected={fa.family.id === selectedId}
              onSelect={() => setSelectedId(fa.family.id)}
              control={control}
            />
          ))}
          detail={
            selected && states[selected.family.id] ? (
              <ProviderDetail
                key={selected.family.id}
                entry={selected}
                state={states[selected.family.id]}
                trouble={troubles[selected.family.id] ?? null}
                control={control}
                onChanged={refresh}
              />
            ) : null
          }
        />
      </SettingsSection>
      <MissionBilling providerName={providerName} />
    </div>
  );
}

/** One entry per company, named and marked as the company, whichever access it uses. */
function displayName(family: ProviderFamily): string {
  return family.label;
}

function logoOf(family: ProviderFamily): string {
  return family.logo_id;
}

/** The line under a company's name: how it is reached, or what it still needs. */
function entryStatus(entry: FamilyAccess, state: FamilyState | undefined, t: (key: string) => string): string {
  if (entry.access === "local") return t("providers_page.status_local");
  if (entry.access === "cli") {
    return entry.ready ? t("providers_page.voice_ready") : t("providers_page.not_installed");
  }
  if (entry.access === "subscription") {
    if (!state?.subscription) return t("providers_page.subscription_unknown");
    if (state.subscriptionOn) {
      return state.account
        ? t("providers_page.status_subscription_as").replace("{0}", state.account)
        : t("providers_page.status_subscription");
    }
    if (!state.subscription.installed) return t("providers_page.not_installed");
    return t("providers_page.not_signed_in");
  }
  if (entry.family.key_present) return t("providers_page.status_key");
  if (state?.viaProject) return t("providers_page.status_project");
  return t("providers_page.key_missing_short");
}

function ProviderListRow({
  entry,
  state,
  trouble,
  selected,
  onSelect,
  control,
}: {
  entry: FamilyAccess;
  state: FamilyState | undefined;
  trouble: ProviderTrouble | null;
  selected: boolean;
  onSelect: () => void;
  control: AgentProviders;
}) {
  const t = useT();
  const family = entry.family;
  const name = displayName(family);
  const label = t("providers_page.agents_use_for").replace("{0}", name);
  return (
    <ListRow
      testId={`agent-provider-${family.id}`}
      icon={<ProviderLogo providerId={logoOf(family)} label={name} size="sm" className="h-5 w-5" />}
      name={name}
      version={entry.access === "subscription" ? shortVersion(state?.subscription?.version) : null}
      status={entryStatus(entry, state, t)}
      dot={state?.failing || trouble ? "error" : null}
      selected={selected}
      dimmed={!entry.enabled}
      onSelect={onSelect}
      trailing={
        <Switch
          checked={entry.enabled}
          disabled={!control.ready || control.busy !== null}
          onCheckedChange={(on) => void control.save(family.id, onPatch(entry, on, control.prefs))}
          aria-label={label}
          title={label}
        />
      }
    />
  );
}

function ProviderDetail({
  entry,
  state,
  trouble,
  control,
  onChanged,
}: {
  entry: FamilyAccess;
  state: FamilyState;
  trouble: ProviderTrouble | null;
  control: AgentProviders;
  onChanged: () => Promise<void>;
}) {
  const t = useT();
  const family = entry.family;
  const name = displayName(family);
  const subscription = entry.access === "subscription";
  const keyed = entry.access === "api_key";
  // A keyed gateway you host (LiteLLM) declares supports_base_url. The local
  // OpenAI-compatible server does too, and is handled with its optional key
  // below. Ollama has its own URL controls and does not use an API key.
  const hostedGateway = keyed
    ? state.members.find((member) => member.supports_base_url)
    : undefined;
  const localOpenAi = entry.access === "local"
    ? state.members.find((member) =>
        entry.rows.some((row) => row.jarvis === member.id)
        && member.supports_base_url
        && member.secret_keys.length > 0)
    : undefined;
  const testCard = keyed
    ? TEST_TIER_ORDER.map((tier) => state.members.find((m) => m.tier === tier && m.auth_mode === "api_key")).find(Boolean)
    : undefined;

  return (
    <div data-testid={`agent-provider-detail-${family.id}`} className="space-y-6">
      <div className="space-y-2.5">
        <DetailHeader
          icon={<ProviderLogo providerId={logoOf(family)} label={name} size="sm" className="h-5 w-5" />}
          name={name}
          version={subscription ? shortVersion(state.subscription?.version) : null}
        />
        {(trouble || state.failing) && (
          <div
            role="alert"
            data-testid="provider-trouble-banner"
            className="flex items-start gap-2.5 rounded-lg border border-warning/40 bg-warning/10 px-3.5 py-2.5 text-sm text-foreground"
          >
            <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <div className="min-w-0 space-y-0.5">
              <p className="m-0 font-medium text-foreground-strong">
                {trouble ? trouble.headline : state.failing}
              </p>
              {trouble?.detail && trouble.detail !== trouble.headline && (
                <p className="m-0 text-xs text-muted-foreground [overflow-wrap:anywhere]">{trouble.detail}</p>
              )}
            </div>
          </div>
        )}
        <SettingsSectionCard>
          {entry.choices.length > 1 && (
            <SettingsRow
              title={t("providers_page.access_title")}
              control={
                <Segmented<Access>
                  size="xs"
                  testId="agent-provider-access"
                  label={t("providers_page.access_title")}
                  value={entry.access}
                  disabled={!control.ready || control.busy !== null}
                  onChange={(access) => void control.save(family.id, accessPatch(entry, access, control.prefs))}
                  options={entry.choices.map((choice) => ({ value: choice, label: t(`providers_page.access_${choice}`) }))}
                />
              }
            />
          )}
          {subscription && family.subscription && <SubscriptionAccountRow family={family} state={state} />}
          {hostedGateway && (
            <div className="px-4 py-3">
              <BaseUrlField descriptor={hostedGateway} onChanged={onChanged} />
            </div>
          )}
          {keyed && family.key_slot && (
            <KeyField
              slot={family.key_slot}
              present={family.key_present}
              providerLabel={family.label}
              dashboardUrl={family.dashboard_url}
              description={state.viaProject && !family.key_present ? t("providers_page.status_project") : undefined}
              onChanged={onChanged}
            />
          )}
          {entry.access === "local" && (
            <SettingsRow title={t("providers_page.local_title")} />
          )}
          {entry.access === "cli" && (
            <SettingsRow
              title={t("providers_page.runtime")}
              status={entry.ready ? t("providers_page.voice_ready") : t("providers_page.not_installed")}
            />
          )}
          {localOpenAi?.supports_base_url && (
            <div className="px-4 py-3">
              <BaseUrlField descriptor={localOpenAi} onChanged={onChanged} />
            </div>
          )}
          {localOpenAi?.secret_keys.map((slot) => (
            <KeyField
              key={slot}
              slot={slot}
              present={Boolean(localOpenAi.secrets_set[slot])}
              providerLabel={localOpenAi.label}
              description={t("apikeys_view.local_optional_key_hint")}
              onChanged={onChanged}
              testId="local-openai-key"
            />
          ))}
          {entry.rows.map((row) => (
            <DefaultRow
              key={row.jarvis}
              row={row}
              label={family.local ? row.label ?? family.label : name}
              entry={entry}
              control={control}
            />
          ))}
          {keyed && family.key_present && testCard && (
            <SettingsRow
              title={t("providers_page.key_test_label")}
              control={<ProviderTestControl providerId={testCard.id} providerLabel={testCard.label} section={testCard.tier} active={testCard.active} />}
            />
          )}
        </SettingsSectionCard>
      </div>

      {entry.modelIds.map((providerId) => {
        const row = entry.rows.find((r) => r.jarvis === providerId);
        return (
          <AgentModels
            key={providerId}
            providerId={providerId}
            title={entry.modelIds.length > 1 ? `${t("providers_page.models_title")} · ${row?.label ?? providerId}` : t("providers_page.models_title")}
            control={control}
            familyId={family.id}
          />
        );
      })}

      {subscription && family.subscription && state.subscription?.installed && (
        <SettingsSection title={t("providers_page.runtime")}>
          <BinaryPathRow
            kind={family.subscription.kind}
            path={"binary_path" in state.subscription ? state.subscription.binary_path ?? "" : ""}
            onChanged={onChanged}
          />
          <SettingsRow
            title={t("providers_page.cli_check")}
            control={<CliTest endpoint={SUBSCRIPTION_CLI[family.subscription.kind].test} onChanged={onChanged} />}
          />
        </SettingsSection>
      )}

      {subscription && family.subscription && <SubscriptionAccounts kind={family.subscription.kind} />}

      {keyed && <SeparateKeys family={family} onChanged={onChanged} />}
    </div>
  );
}

function SubscriptionAccountRow({ family, state }: { family: ProviderFamily; state: FamilyState }) {
  const t = useT();
  const kind = family.subscription!.kind;
  const installed = state.subscription?.installed ?? false;
  const card = state.members.find((m) => m.id === family.subscription!.provider_id);
  const step = useSubscriptionLogins((logins) => logins.steps[kind]);
  const waiting = useSubscriptionWaiting(kind);

  const line = !state.subscription
    ? t("providers_page.subscription_unknown")
    : state.subscriptionOn
      ? state.account
        ? t("providers_page.authenticated_as").replace("{0}", state.account)
        : t("providers_page.authenticated")
      : !installed
        ? card?.install_hint || t("providers_page.subscription_install")
        : t("providers_page.not_signed_in");

  return (
    <SettingsRow
      data-testid={`subscription-account-${kind}`}
      title={t("providers_page.account")}
      status={waiting ?? line}
      control={
        state.subscriptionOn ? (
          <Button
            size="sm"
            variant="outline"
            data-testid="subscription-disconnect"
            disabled={Boolean(step)}
            onClick={() => void disconnectSubscription(kind, t)}
          >
            {step === "logout" ? <Loader2 className="animate-spin" /> : <LogOut />}
            {t("providers_page.disconnect")}
          </Button>
        ) : (
          <SubscriptionConnectButton kind={kind} installed={installed} />
        )
      }
    />
  );
}

/**
 * Whether the tasks the assistant hands off by itself go here. Every company
 * that is on can run an agent; one of them takes the tasks nobody assigned.
 */
function DefaultRow({ row, label, entry, control }: { row: AgentRowStatus; label: string; entry: FamilyAccess; control: AgentProviders }) {
  const t = useT();
  const isDefault = row.is_active_brain && entry.on;
  return (
    <SettingsRow
      data-testid={`agent-default-row-${row.jarvis}`}
      title={t("providers_page.default_title")}
      status={!entry.ready ? t("providers_page.agents_needs_access") : undefined}
      control={
        isDefault ? (
          <span className="inline-flex items-center gap-1.5 text-sm font-medium text-foreground">
            <Check aria-hidden="true" className="h-4 w-4 text-accent" />
            {t("providers_page.default_on")}
          </span>
        ) : (
          <Button
            size="sm"
            variant="outline"
            data-testid={`agent-make-default-${row.jarvis}`}
            disabled={!entry.on || control.busy !== null}
            onClick={() => void control.chooseDefault(row, label)}
          >
            {control.busy === row.jarvis && <Loader2 className="animate-spin" />}
            {t("providers_page.default_make")}
          </Button>
        )
      }
    />
  );
}

/**
 * The models a provider offers the agents, each with a switch: a model
 * switched off is left out of every agent's model picker.
 */
function AgentModels({ providerId, title, control, familyId }: { providerId: string; title: string; control: AgentProviders; familyId: string }) {
  const t = useT();
  const catalog = useQuery({ queryKey: SOCIETY_CATALOG_KEY, queryFn: () => fetchAgentChatCatalog("society"), staleTime: 60_000 });
  const row = catalog.data?.providers.find((p) => p.id === providerId);
  const live = useQuery({
    queryKey: ["society", "model-menu", "live", providerId],
    queryFn: async (): Promise<CuratedModel[]> =>
      (await fetchProviderModels(providerId)).map((model) => ({ id: model.id, label: model.label ?? model.name ?? model.id })),
    enabled: row?.models_source === "live",
    staleTime: 10 * 60_000,
    retry: false,
  });
  if (!row) return null;
  const models = [...new Map((row.models_source === "live" && live.data?.length ? live.data : row.curated_models)
    .filter((model) => model.id)
    .map((model) => [model.id, model])).values()];
  const hidden = new Set(control.prefs.hidden_models[providerId] ?? []);
  const shown = models.filter((model) => !hidden.has(model.id)).length;
  const loading = row.models_source === "live" && live.isPending;
  const setHidden = (ids: string[]) =>
    void control.save(familyId, { hidden_models: { ...control.prefs.hidden_models, [providerId]: ids } });
  const busy = !control.ready || control.busy !== null;

  return (
    <SettingsSection title={title} plain data-testid={`agent-models-${providerId}`}>
      {models.length === 0 ? (
        <div className="rounded-xl border border-border/60 bg-card/40 px-4 py-3 text-xs text-muted-foreground">
          {loading ? t("providers_page.models_loading") : t("providers_page.models_none")}
        </div>
      ) : (
        <ModelList
          header={t("providers_page.models_count").replace("{0}", String(shown)).replace("{1}", String(models.length))}
          action={
            <Button
              size="sm"
              variant="ghost"
              className="h-7 text-xs"
              disabled={busy}
              onClick={() => setHidden(shown === 0 ? [] : models.map((model) => model.id))}
            >
              {shown === 0 ? t("providers_page.models_show_all") : t("providers_page.models_hide_all")}
            </Button>
          }
        >
          {models.map((model) => (
            <ModelListRow
              key={model.id}
              name={model.label || model.id}
              id={model.id}
              note={model.note ?? (model.efforts?.length ? t("providers_page.models_reasoning") : null)}
              muted={hidden.has(model.id)}
              control={
                <Switch
                  checked={!hidden.has(model.id)}
                  disabled={busy}
                  onCheckedChange={(on) => setHidden(toggled([...hidden], [model.id], on))}
                  aria-label={model.label || model.id}
                />
              }
            />
          ))}
        </ModelList>
      )}
    </SettingsSection>
  );
}

/** A plain card (no section title) for the rows under a detail header. */
function SettingsSectionCard({ children }: { children: ReactNode }) {
  return (
    <div className="overflow-hidden rounded-xl border border-border/60 bg-card/40 [&>*+*]:border-t [&>*+*]:border-border/50">
      {children}
    </div>
  );
}

/** Where the CLI binary lives. Codex lets the user point at another one. */
function BinaryPathRow({ kind, path, onChanged }: { kind: SubscriptionKind; path: string; onChanged: () => Promise<void> }) {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const editable = kind === "codex";
  const [draft, setDraft] = useState(path);
  useEffect(() => setDraft(path), [path]);

  async function commit() {
    const next = draft.trim();
    if (!editable || next === path) return;
    try {
      await setCodexBinaryPath(next);
      await onChanged();
    } catch (cause) {
      pushToast("error", (cause as Error).message);
      setDraft(path);
    }
  }

  return (
    <SettingsRow
      title={t("providers_page.binary_path")}
      control={
        <Input
          value={draft}
          readOnly={!editable}
          spellCheck={false}
          aria-label={t("providers_page.binary_path")}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={() => void commit()}
          onKeyDown={(event) => {
            if (event.key === "Enter") void commit();
          }}
          className={cn("h-8 font-mono text-sm sm:w-72", !editable && "text-muted-foreground")}
        />
      }
    />
  );
}

/** A live check of the CLI: found where, which version, signed in as whom. */
function CliTest({ endpoint, onChanged }: { endpoint: string; onChanged: () => Promise<void> }) {
  const t = useT();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AgentCliTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setRunning(true);
    setError(null);
    try {
      setResult(await testAgentCli(endpoint));
      await onChanged();
    } catch (cause) {
      setResult(null);
      setError((cause as Error).message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <span className="flex min-w-0 items-center gap-3">
      {(result || error) && (
        <span
          role="status"
          title={error ?? result?.message}
          className={cn("max-w-[16rem] truncate text-xs", error || (result && !result.ok) ? "text-destructive" : "text-muted-foreground")}
        >
          {error ?? result?.message}
        </span>
      )}
      <Button size="sm" variant="outline" disabled={running} onClick={() => void run()}>
        {running ? <Loader2 className="animate-spin" /> : <FlaskConical />}
        {t("providers_page.test")}
      </Button>
    </span>
  );
}

const TEST_TIER_ORDER: ProviderDescriptor["tier"][] = ["brain", "realtime", "tts", "stt", "dictation"];

/** Features that still hold a key of their own, each with a way back onto the main key. */
function SeparateKeys({ family, onChanged }: { family: ProviderFamily; onChanged: () => Promise<void> }) {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const [merging, setMerging] = useState<string | null>(null);
  if (family.separate_keys.length === 0) return null;

  async function merge(slot: string) {
    setMerging(slot);
    try {
      await deleteSecret(slot);
      window.dispatchEvent(new CustomEvent("jarvis:secret-configured", { detail: { key: slot, action: "delete" } }));
      pushToast("info", t("providers_page.separate_merged_toast").replace("{0}", family.label));
      await onChanged();
    } catch (cause) {
      pushToast("error", (cause as Error).message);
    } finally {
      setMerging(null);
    }
  }

  return (
    <SettingsSection title={t("providers_page.separate_title")}>
      {family.separate_keys.map((entry) => (
        <SettingsRow
          key={entry.slot}
          data-testid={`provider-separate-key-${entry.slot}`}
          title={t(`providers_page.separate_${entry.surface}`)}
          control={
            <Button
              size="sm"
              variant="outline"
              disabled={merging !== null || !family.key_present}
              title={family.key_present ? undefined : t("providers_page.separate_needs_main")}
              onClick={() => void merge(entry.slot)}
            >
              {merging === entry.slot && <Loader2 className="animate-spin" />}
              {t("providers_page.separate_merge")}
            </Button>
          }
        />
      ))}
    </SettingsSection>
  );
}
