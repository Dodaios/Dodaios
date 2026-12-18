import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { BrandedSelect } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { Segmented, SettingsGroup, SettingsRow, SettingsSection } from "@/views/apikeys/settingsUi";
import { ProviderLogo } from "./ProviderLogo";
import { fetchAgentAccounts } from "@/lib/agentAccountsApi";
import { SUBSCRIPTION_CHANGED } from "@/lib/providerFamilies";
import { LiveSubscriptionAccount } from "./LiveSubscriptionAccount";
import { useRestartApp } from "@/hooks/useRestartApp";

export type LiveAuthMode = "api_key" | "chatgpt_subscription";

export interface LiveProfileValue {
  auth_mode?: LiveAuthMode;
  subscription_account_id?: string;
  subscription_voice?: string;
  subscription_model?: string;
  subscription_backend_model?: string;
  subscription_reasoning_effort?: string;
  subscription_speed?: "standard" | "fast";
  model: string;
  voice: string;
  backend_model: string;
  reasoning_effort: string;
  web_search: boolean;
  instructions: string;
  backend_instructions: string;
  configured: boolean;
}

export interface LiveProfileState {
  profile: LiveProfileValue;
  key_ready: boolean;
  active: boolean;
  agent_configured: boolean;
  subscription?: {
    account_id: string;
    account_connected: boolean;
    fast_status?: "confirmed" | "not_applied" | "unconfirmed";
    /** What the last call start proved: "ready", "unavailable" or "unverified". */
    voice_status: string;
    /** Why voice is unavailable: "voice_not_offered" or "access_denied". */
    voice_code?: string;
    voice_reason?: string;
    /** The plan the login names for itself, e.g. "free" or "plus". */
    plan?: string;
    reason?: string;
  };
}

async function read<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal });
  if (!response.ok) throw new Error(`GPT-Live: HTTP ${response.status}`);
  return response.json() as Promise<T>;
}

/** Shared by the profile form and the provider list, so both read one cache. */
export const liveProfileQuery = {
  queryKey: ["live-profile"],
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    read<LiveProfileState>("/api/live/profile", signal),
} as const;

/** Whether the saved profile can start a call as it stands. */
export function liveProfileReady(state: LiveProfileState | undefined, mode = state?.profile.auth_mode ?? "api_key"): boolean {
  if (mode === "chatgpt_subscription") {
    return Boolean(state?.profile.auth_mode !== undefined && state.profile.configured && state.subscription?.account_connected &&
      state.profile.subscription_backend_model?.trim());
  }
  return Boolean(
    state?.key_ready &&
      state.profile.configured &&
      state.profile.backend_model.trim(),
  );
}

/** PUT the profile; the backend also makes GPT-Live the realtime voice. */
export async function saveLiveProfile(profile: LiveProfileValue): Promise<void> {
  const response = await fetch("/api/live/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...profile, configured: true }),
  });
  if (!response.ok)
    throw new Error((await response.json()).detail ?? `HTTP ${response.status}`);
}

const capitalize = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

/**
 * GPT-Live's own settings: how it is paid for (the ChatGPT subscription or an
 * OpenAI key), the conversation voice and the thinking model that answers with
 * tools — the Voice tab of the API Keys page, in the page's compact row
 * grammar.
 */
export function LiveProfile({ onSaved, onAuthModeChange, selectedAuthMode, keyField, preferConnectedSubscription, autoActivate = false }: {
  preferConnectedSubscription?: boolean;
  autoActivate?: boolean;
  onSaved?: () => void;
  /** The API-key row, shown under the access choice while the key route is picked. */
  keyField?: ReactNode;
  onAuthModeChange?: (mode: LiveAuthMode, pending: boolean) => void;
  /** A dedicated provider row fixes its own access without changing the other row. */
  selectedAuthMode?: LiveAuthMode;
} = {}) {
  const t = useT();
  const queryClient = useQueryClient();
  const restart = useRestartApp();
  const profile = useQuery(liveProfileQuery);
  const [draft, setDraft] = useState<LiveProfileValue | null>(null);
  const [saving, setSaving] = useState(false);
  const [autoSaveQueued, setAutoSaveQueued] = useState(autoActivate);
  const autoSaveAttemptRef = useRef<string | null>(null);
  // Custom instructions are rarely touched; they open on request.
  const [showInstructions, setShowInstructions] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const storedValue = draft ?? profile.data?.profile;
  const supportsSubscription = profile.data?.profile.auth_mode !== undefined && profile.data.subscription !== undefined;
  const suggested = preferConnectedSubscription && supportsSubscription && !draft && !profile.data?.profile.configured && !profile.data?.key_ready;
  const authMode = selectedAuthMode ?? (suggested ? "chatgpt_subscription" : storedValue?.auth_mode ?? "api_key");
  // An older backend rejects unknown fields. Keep API saves on its original
  // shape until the backend has advertised the new subscription contract.
  const base = storedValue && (selectedAuthMode || suggested) && (supportsSubscription || selectedAuthMode === "chatgpt_subscription")
    ? { ...storedValue, auth_mode: authMode } : storedValue;
  const subscription = authMode === "chatgpt_subscription";
  const accounts = useQuery({
    queryKey: ["live-subscription-accounts"],
    queryFn: fetchAgentAccounts,
    enabled: subscription && supportsSubscription,
    staleTime: 30_000,
    retry: false,
  });
  const group = accounts.data?.platforms.find((entry) => entry.platform === "codex");
  const accountId = base?.subscription_account_id || group?.active_account || "";
  const account = group?.accounts.find((entry) => entry.id === accountId);
  const options = useQuery({
    queryKey: subscription ? ["live-options", authMode, accountId] : ["live-options"],
    queryFn: ({ signal }) =>
      read<{
        models: { id: string; label: string; efforts?: string[]; default_effort?: string; voice_model?: string }[];
        voice_models?: string[];
        default_model?: string;
        voices: string[];
        efforts: string[];
      }>(subscription
        ? `/api/live/options?auth_mode=chatgpt_subscription&account_id=${encodeURIComponent(accountId)}`
        : "/api/live/options", signal),
    enabled: Boolean(base) && (!subscription || (supportsSubscription && Boolean(account?.connected && account.mode === "subscription"))),
    staleTime: 300_000,
    retry: false,
  });
  // Only an empty choice gets a default. Persist the concrete model when
  // setup is confirmed, so a catalog refresh can never move a manual pin.
  const field = subscription ? "subscription_backend_model" : "backend_model";
  const initial = !options.isError && !options.isFetching && options.data?.default_model;
  const value = base && !profile.data?.profile[field]?.trim() && !base[field]?.trim() && initial
    ? { ...base, [field]: initial } : base;
  const profileLoaded = Boolean(value);
  const billingPending = authMode !== (profile.data?.profile.auth_mode ?? "api_key");
  useEffect(() => {
    if (profileLoaded) onAuthModeChange?.(authMode, billingPending);
  }, [authMode, billingPending, onAuthModeChange, profileLoaded]);
  useEffect(() => {
    const credentialsChanged = () => {
      void queryClient.invalidateQueries({ queryKey: ["live-profile"] });
      void queryClient.invalidateQueries({ queryKey: ["live-options"] });
    };
    const subscriptionChanged = () => {
      void queryClient.invalidateQueries({ queryKey: ["live-profile"] });
      void queryClient.invalidateQueries({ queryKey: ["live-subscription-accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["live-options", "chatgpt_subscription"] });
    };
    window.addEventListener("jarvis:secret-configured", credentialsChanged);
    window.addEventListener(SUBSCRIPTION_CHANGED, subscriptionChanged);
    return () => {
      window.removeEventListener("jarvis:secret-configured", credentialsChanged);
      window.removeEventListener(SUBSCRIPTION_CHANGED, subscriptionChanged);
    };
  }, [queryClient]);
  const saved = profile.data?.profile;
  const dirty = Boolean(value && saved && JSON.stringify(value) !== JSON.stringify(saved));
  const sameCredentials = Boolean(
    value &&
      authMode === (saved?.auth_mode ?? "api_key") &&
      (!subscription || (value.subscription_account_id ?? "") === (saved?.subscription_account_id ?? "")),
  );
  const ready = Boolean(profile.data?.active && saved?.configured && sameCredentials);
  const credentialReady = subscription
    ? Boolean(supportsSubscription && account?.connected && account.mode === "subscription" && !accounts.isError)
    : Boolean(profile.data?.key_ready);
  const voice = value ? (subscription ? value.subscription_voice ?? "cove" : value.voice) : "";
  const backendModel = value ? (subscription ? value.subscription_backend_model ?? "" : value.backend_model) : "";
  const reasoningEffort = value ? (subscription ? value.subscription_reasoning_effort ?? "medium" : value.reasoning_effort) : "";
  const models = options.data?.models ?? [];
  const selectedModel = models.find((model) => model.id === backendModel);
  const voiceModel = selectedModel?.voice_model ??
    (subscription ? value?.subscription_model : value?.model);
  const voiceModels = [...new Set([...(options.data?.voice_models ?? []), ...(voiceModel ? [voiceModel] : [])])];
  const efforts = selectedModel?.efforts
    ? ["", ...selectedModel.efforts.filter(Boolean)]
    : options.data?.efforts ?? ["", reasoningEffort];
  const effortAvailable = (!subscription && !selectedModel?.efforts) || efforts.includes(reasoningEffort);
  const canSave = Boolean(
    value &&
      backendModel.trim() &&
      credentialReady &&
      effortAvailable &&
      (!subscription || (options.data && !options.isError && models.some((model) => model.id === backendModel))),
  );
  const speed = value?.subscription_speed ?? "standard";
  const fastModel = backendModel.startsWith("auto:") ? backendModel.split("+")[1] : backendModel;
  const fastAvailable = canSave &&
    models.some((model) => model.id === fastModel && "fast_available" in model && model.fast_available === true);
  const fastStatus = !dirty && ready && profile.data?.subscription?.account_id === accountId
    ? profile.data.subscription.fast_status : undefined;
  async function refresh() {
    // A settings save must not re-fetch every background query in the app.
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["live-profile"] }),
      queryClient.invalidateQueries({ queryKey: ["voice-mode"] }),
    ]);
    window.dispatchEvent(new CustomEvent("jarvis:realtime-switched"));
    onSaved?.();
  }
  async function save(next?: LiveProfileValue) {
    const chosen = next ?? value;
    if (!chosen) return;
    if (chosen.auth_mode === "chatgpt_subscription" && !supportsSubscription) return;
    setSaving(true);
    setMessage("");
    setError("");
    try {
      await saveLiveProfile(chosen);
      await refresh();
      setDraft(null);
      setMessage(t("live.saved"));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  }
  useEffect(() => {
    if (!autoSaveQueued || saving || !value || !canSave) return;
    if (ready && !dirty) {
      setAutoSaveQueued(false);
      return;
    }
    const key = JSON.stringify(value);
    if (autoSaveAttemptRef.current === key) return;
    autoSaveAttemptRef.current = key;
    setAutoSaveQueued(false);
    void save(value);
  }, [autoSaveQueued, saving, value, canSave, ready, dirty]);
  if (!value)
    return (
      <p role="status" className="px-1 text-sm text-muted-foreground">
        {profile.error?.message ?? t("live.loading")}
      </p>
    );
  const update = (patch: Partial<LiveProfileValue>) => {
    setDraft({ ...value, ...patch });
    setMessage("");
    setError("");
  };
  const modelOptions = models.map((model) => ({
    value: model.id,
    label: model.label,
    hint: model.label === model.id ? undefined : model.id,
  }));
  if (
    !subscription && backendModel &&
    !modelOptions.some((model) => model.value === backendModel)
  ) {
    modelOptions.unshift({
      value: backendModel,
      label: backendModel,
      hint: "",
    });
  }
  // Picker and access changes save automatically as soon as the selection is
  // complete; free-text prompts keep an explicit Save button.
  const choose = (patch: Partial<LiveProfileValue>) => {
    const next = { ...value, ...patch };
    setDraft(next);
    setMessage("");
    setError("");
    autoSaveAttemptRef.current = null;
    setAutoSaveQueued(true);
  };
  const chooseModel = (selected: string) => {
    const model = models.find((entry) => entry.id === selected);
    const nextEffort = reasoningEffort && model?.efforts && !model.efforts.includes(reasoningEffort)
      ? model.default_effort && model.efforts.includes(model.default_effort) ? model.default_effort : ""
      : reasoningEffort;
    choose(subscription
      ? { subscription_backend_model: selected, subscription_reasoning_effort: nextEffort }
      : { backend_model: selected, reasoning_effort: nextEffort });
  };
  async function useForAgents() {
    setSaving(true);
    setError("");
    try {
      const response = await fetch("/api/live/use-key-for-agent", {
        method: "POST",
      });
      if (!response.ok) throw new Error((await response.json()).detail);
      window.dispatchEvent(new CustomEvent("jarvis:subagent-switched"));
      await refresh();
      setMessage(t("live.agent_saved"));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  }
  // The save button only exists for free-text edits, failed saves, or an
  // initial unactivated screen where auto-save has not been queued yet.
  const showSave = (!ready || dirty) && (!autoSaveQueued || Boolean(error));
  // The server's verdict on the saved account. A connected account the voice
  // route refused is not "Saved & active": no call can start with it.
  const savedSubscription = subscription && profile.data?.subscription?.account_id === accountId
    ? profile.data.subscription : undefined;
  const voiceBlocked = Boolean(account?.connected && savedSubscription?.voice_status === "unavailable");
  const statusText = billingPending
    ? t("live.billing_pending")
    : ready && !dirty && voiceBlocked
      ? t("live.ready_voice_unavailable")
    : ready && !dirty
      ? t("live.ready")
      : credentialReady
        ? t("providers_page.voice_save_hint")
        : t(subscription ? "live.subscription_sign_in" : "live.key_required");
  return (
    <section aria-label="GPT-Live" className="space-y-6" data-testid="live-profile">
      <div className="space-y-2.5">
        <div className="flex min-h-7 items-center justify-between gap-4 px-1">
          <h2 className="flex min-w-0 items-center gap-2 text-sm font-normal text-foreground/70">
            <ProviderLogo providerId="openai-live" label="OpenAI" size="sm" className="h-5 w-5" />
            <span className="truncate">GPT-Live</span>
          </h2>
          <span
            data-testid={ready && !dirty ? "live-profile-saved" : "live-profile-status"}
            className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"
          >
            <span
              aria-hidden="true"
              className={ready && !dirty && !voiceBlocked ? "h-1.5 w-1.5 rounded-full bg-success" : "h-1.5 w-1.5 rounded-full bg-warning"}
            />
            {statusText}
          </span>
        </div>
        <SettingsGroup>
          <SettingsRow
            title={t("providers_page.access_title")}
            control={selectedAuthMode
              ? <span className="text-sm text-muted-foreground">{subscription ? t("providers_page.access_subscription") : t("providers_page.access_api_key")}</span>
              : <Segmented<LiveAuthMode>
                  size="xs"
                  value={authMode}
                  disabled={saving}
                  label={t("live.billing_method")}
                  testId="live-access"
                  onChange={(mode) => choose({ auth_mode: mode })}
                  options={[
                    { value: "chatgpt_subscription", label: t("providers_page.access_subscription") },
                    { value: "api_key", label: t("providers_page.access_api_key") },
                  ]}
                />}
          />
          {!subscription && keyField}
          {subscription && !supportsSubscription ? (
            <SettingsRow
              title={t("live.subscription_mode")}
              status={t("settings_view.wake_word.restart_required")}
              control={<Button size="sm" disabled={restart.restarting} onClick={() => void restart.restart()}>{restart.buttonLabel}</Button>}
            />
          ) : null}
          {subscription && supportsSubscription ? (
            <div className="px-4 py-3">
              <LiveSubscriptionAccount group={group} accountId={value.subscription_account_id ?? ""}
                loading={accounts.isPending} disabled={saving}
                voiceStatus={savedSubscription?.voice_status ?? "unverified"}
                voiceCode={savedSubscription?.voice_code ?? ""}
                plan={savedSubscription?.plan ?? ""}
                onAccountChange={(subscription_account_id) => choose({ subscription_account_id })}
                onConnected={() => {
                  void queryClient.invalidateQueries({ queryKey: ["live-subscription-accounts"] });
                  void queryClient.invalidateQueries({ queryKey: ["live-profile"] });
                  void queryClient.invalidateQueries({ queryKey: ["live-options", "chatgpt_subscription"] });
                  window.dispatchEvent(new CustomEvent(SUBSCRIPTION_CHANGED, { detail: { kind: "codex" } }));
                  window.dispatchEvent(new CustomEvent("jarvis:realtime-switched"));
                }} />
              {accounts.isError ? <p role="alert" className="mt-2 text-xs text-destructive">{t("live.subscription_accounts_failed")}</p> : null}
            </div>
          ) : null}
        </SettingsGroup>
      </div>

      <SettingsSection title={t("live.conversation_heading")}>
        {supportsSubscription && options.data && !options.data.voice_models && (
          <SettingsRow
            title={t("live.voice_model")}
            status={t("providers_page.restart_title")}
            control={<Button size="sm" disabled={restart.restarting}
              onClick={() => void restart.restart()}>{restart.buttonLabel}</Button>}
          />
        )}
        {options.data?.voice_models && voiceModel && (
          <SettingsRow
            title={t("live.voice_model")}
            control={
              <BrandedSelect
                className="w-60"
                value={voiceModel}
                disabled={saving || Boolean(selectedModel?.voice_model) || voiceModels.length < 2}
                onValueChange={(selected) => choose(subscription
                  ? { subscription_model: selected } : { model: selected })}
                ariaLabel={t("live.voice_model")}
                options={voiceModels.map((id) => ({ value: id, label: id }))}
              />
            }
          />
        )}
        <SettingsRow
          title={t("live.voice")}
          control={
            <BrandedSelect
              className="w-60"
              value={voice}
              disabled={saving || (subscription && !options.data)}
              onValueChange={(selected) => choose(subscription ? { subscription_voice: selected } : { voice: selected })}
              ariaLabel={t("live.voice")}
              options={(options.data?.voices ?? (subscription ? [] : [voice])).map((voice) => ({
                value: voice,
                label: capitalize(voice),
              }))}
            />
          }
        />
      </SettingsSection>

      <SettingsSection title={t("live.thinking_heading")}>
        <SettingsRow
          title={t("live.thinking_model")}
          control={
            <BrandedSelect
              className="w-60"
              value={backendModel}
              disabled={saving || (subscription && !options.data)}
              onValueChange={chooseModel}
              ariaLabel={t("live.thinking_model")}
              placeholder={t("live.choose_model")}
              searchPlaceholder={t("live.search_models")}
              options={modelOptions}
            />
          }
        />
        {subscription && (
          <SettingsRow
            title={t("live.reasoning_speed")}
            description={options.isLoading ? t("live.loading") : fastAvailable
              ? t("live.fast_usage") : t("live.fast_unavailable")}
            status={speed === "fast" && fastAvailable && (
              <span role="status">{fastStatus === "confirmed" ? t("live.fast_confirmed")
                : fastStatus === "not_applied" ? t("live.fast_not_applied")
                : t("live.fast_unconfirmed")}</span>
            )}
            control={
              <Segmented<"standard" | "fast">
                label={t("live.reasoning_speed")}
                value={speed}
                disabled={saving}
                options={[
                  { value: "standard", label: t("live.speed_standard") },
                  { value: "fast", label: t("live.speed_fast"), disabled: !fastAvailable },
                ]}
                onChange={(subscription_speed) => choose({ subscription_speed })}
              />
            }
          />
        )}
        <SettingsRow
          title={t("live.reasoning")}
          control={
            <BrandedSelect
              className="w-60"
              value={reasoningEffort}
              disabled={saving}
              onValueChange={(selected) => choose(subscription ? { subscription_reasoning_effort: selected } : { reasoning_effort: selected })}
              ariaLabel={t("live.reasoning")}
              options={efforts.map((effort) => ({
                value: effort,
                label: effort ? capitalize(effort) : t("live.model_default"),
              }))}
            />
          }
        />
        {!subscription && (
          <SettingsRow
            title={<label htmlFor="live-web-search">{t("live.web_search")}</label>}
            control={
              <Switch
                id="live-web-search"
                checked={value.web_search}
                disabled={saving}
                onCheckedChange={(web_search) => choose({ web_search })}
                aria-label={t("live.web_search")}
              />
            }
          />
        )}
      </SettingsSection>

      <SettingsSection title={t("providers_page.instructions_title")}>
        <SettingsRow
          title={t("providers_page.instructions_row")}
          status={value.instructions.trim() || value.backend_instructions.trim()
            ? t("providers_page.instructions_set") : t("providers_page.instructions_none")}
          control={
            <Button size="sm" variant="outline" data-testid="live-instructions-toggle" onClick={() => setShowInstructions((open) => !open)}>
              {showInstructions ? t("providers_page.instructions_hide") : t("providers_page.instructions_edit")}
            </Button>
          }
        />
        {showInstructions ? (
          <div className="grid gap-4 px-4 py-3 md:grid-cols-2">
            <label className="space-y-1.5">
              <span className="block text-xs text-muted-foreground">{t("live.conversation_prompt")}</span>
              <Textarea rows={3} value={value.instructions} onChange={(event) => update({ instructions: event.target.value })} />
            </label>
            <label className="space-y-1.5">
              <span className="block text-xs text-muted-foreground">{t("live.backend_prompt")}</span>
              <Textarea rows={3} value={value.backend_instructions} onChange={(event) => update({ backend_instructions: event.target.value })} />
            </label>
            {!subscription ? <label className="space-y-1.5 md:col-span-2">
              <span className="block text-xs text-muted-foreground">{t("live.custom_model")}</span>
              <Input value={value.backend_model} onChange={(event) => update({ backend_model: event.target.value })} />
            </label> : null}
          </div>
        ) : null}
      </SettingsSection>

      {(showSave || options.isError || error || message ||
        (!subscription && sameCredentials && saved?.configured && !profile.data?.agent_configured)) && (
        <div className="flex flex-wrap items-center justify-end gap-3 px-1">
          {options.isError ? <p role="alert" className="mr-auto text-xs text-destructive">{t("live.options_failed")}</p> : null}
          {error ? <p role="alert" className="mr-auto text-xs text-destructive">{error}</p> : null}
          {message ? <p role="status" className="mr-auto text-xs text-muted-foreground">{message}</p> : null}
          {!subscription && sameCredentials && saved?.configured && !profile.data?.agent_configured && (
            <Button variant="outline" size="sm" disabled={saving} onClick={() => void useForAgents()}>
              {t("live.use_for_agents")}
            </Button>
          )}
          {showSave ? (
            <Button
              size="sm"
              disabled={saving || !backendModel.trim() || !credentialReady || !effortAvailable ||
                (subscription && (!options.data || options.isError || !models.some((model) => model.id === backendModel)))}
              onClick={() => void save()}
            >
              {saving && <Loader2 className="animate-spin" />}
              {ready ? t("live.save_changes") : t("live.save")}
            </Button>
          ) : null}
        </div>
      )}
    </section>
  );
}
