import { useEffect, useRef, useState, type ComponentProps } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { RealtimeOptionsControl } from "@/components/RealtimeOptionsControl";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import type { ProviderCard } from "@/components/providers/tier/ProviderCard";
import { AuthWidget, ProviderTestControl } from "@/components/providers/tier/ProviderControls";
import { Button } from "@/components/ui/button";
import { switchRealtimeProvider } from "@/hooks/useProviders";
import { useRestartApp } from "@/hooks/useRestartApp";
import { useT } from "@/i18n";
import { GeminiSubscriptionOptions } from "./GeminiSubscriptionOptions";
import { Segmented, SettingsGroup, SettingsRow, SettingsSection } from "./settingsUi";

type Access = "api_key" | "subscription";
type Profile = { mode: Access; installed: boolean; supportsSubscription?: boolean };
const queryKey = ["gemini-live-access"] as const;
const refusals = new Set(["missing_cli", "update_cli", "sign_in", "plan_required",
  "quota_exhausted", "unavailable", "local_only", "audio_unavailable", "busy"]);

export function GeminiLiveAccess({
  descriptor,
  onChanged,
  onActivateOptimistic,
  preferConnectedSubscription,
  autoActivate = false,
}: ComponentProps<typeof ProviderCard> & {
  preferConnectedSubscription?: boolean;
}) {
  const t = useT();
  const cache = useQueryClient();
  const restart = useRestartApp();
  const [draft, setDraft] = useState<Access | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [message, setMessage] = useState("");
  const attemptedRef = useRef<string | null>(null);
  const profile = useQuery<Profile>({
    queryKey,
    queryFn: async ({ signal }) => {
      const r = await fetch("/api/voice/gemini/access", { signal, cache: "no-store" });
      if (r.status === 404) {
        // An older backend predates /api/voice/gemini/access (e.g. a hot-reloaded
        // frontend bundle before a restart). API-key mode still works on it;
        // subscription mode asks for a restart, matching LiveProfile.
        return { mode: "api_key", installed: false, supportsSubscription: false };
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = (await r.json()) as { mode: Access; installed: boolean };
      return { ...data, supportsSubscription: true };
    },
    retry: false,
  });
  const supportsSubscription = profile.data?.supportsSubscription !== false;
  const hasEffectiveMap = descriptor.secrets_effective !== undefined;
  const keyReady = hasEffectiveMap
    ? descriptor.secret_keys.some((k) => Boolean(descriptor.secrets_effective?.[k] || descriptor.secrets_set?.[k]))
    : descriptor.secret_keys.some((k) => Boolean(descriptor.secrets_set?.[k])) || descriptor.configured;
  const suggestSubscription = preferConnectedSubscription && supportsSubscription && !keyReady && !descriptor.active;
  const mode = draft ?? (suggestSubscription ? "subscription" : profile.data?.mode ?? "api_key");
  const pending = mode !== profile.data?.mode;
  const saved = Boolean(profile.data && !pending && descriptor.active);
  const subscription = mode === "subscription";
  const canSave = Boolean(profile.data && (subscription ? supportsSubscription : keyReady));

  async function save(targetMode: Access = mode, assumeKeyReady = false) {
    const isSub = targetMode === "subscription";
    if (saving || !profile.data || (isSub && !supportsSubscription) || (!isSub && !assumeKeyReady && !keyReady)) return;
    setSaving(true);
    setSaveFailed(false);
    setMessage("");
    try {
      const result = await switchRealtimeProvider(descriptor.id, false, supportsSubscription ? targetMode : undefined);
      cache.setQueryData<Profile>(queryKey, { ...profile.data, mode: targetMode });
      setDraft(null);
      setMessage(result.access_status && refusals.has(result.access_status)
        ? t(`antigravity_voice.${result.access_status}`) : t("live.saved"));
      onActivateOptimistic?.(descriptor.tier, descriptor.id);
      onChanged();
      window.dispatchEvent(new CustomEvent("jarvis:realtime-switched"));
    } catch (error) {
      setSaveFailed(true);
      const detail = error instanceof Error ? error.message : "";
      setMessage(refusals.has(detail) ? t(`antigravity_voice.${detail}`) : detail || t("google_live.save_error"));
    } finally { setSaving(false); }
  }

  useEffect(() => {
    if (!autoActivate || saved || saving || !canSave) return;
    const attemptKey = `${descriptor.id}:${mode}`;
    if (attemptedRef.current === attemptKey) return;
    attemptedRef.current = attemptKey;
    void save(mode);
  }, [autoActivate, saved, saving, canSave, descriptor.id, mode]);

  return (
    <section aria-label={descriptor.label} className="space-y-5 p-4" data-testid="provider-card-gemini-live">
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-sm text-foreground" data-testid="provider-row-gemini-live">
          <ProviderLogo providerId={descriptor.id} label={descriptor.label} size="sm" />
          {descriptor.label}
        </h2>
        {saved ? <span className="text-xs text-muted-foreground">{t("google_live.selected")}</span> : saving ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-label={t("live.loading")} />
        ) : (saveFailed || !autoActivate || !canSave) ? (
          <Button size="sm" variant="outline" disabled={!canSave}
            onClick={() => void save()}>{t("google_live.save")}</Button>
        ) : null}
      </div>
      <SettingsGroup>
        <SettingsRow title={t("providers_page.access_title")} control={
          <Segmented<Access> size="xs" testId="gemini-live-access" label={t("providers_page.access_title")}
            value={mode} disabled={!profile.data || saving}
            onChange={(v) => {
              setDraft(v);
              setMessage("");
              setSaveFailed(false);
              const targetReady = v === "subscription" ? supportsSubscription : keyReady;
              if (profile.data && targetReady) {
                attemptedRef.current = `${descriptor.id}:${v}`;
                void save(v);
              } else {
                attemptedRef.current = null;
              }
            }}
            options={[
              { value: "subscription", label: t("providers_page.access_subscription") },
              { value: "api_key", label: t("providers_page.access_api_key") },
            ]} />
        } />
        {subscription ? (
          supportsSubscription ? (
            <SettingsRow title={t("antigravity_voice.title")}
              description={t("google_live.subscription")}
              status={profile.data?.installed ? t("google_live.entitlement") : t("antigravity_voice.missing_cli")} />
          ) : (
            <SettingsRow title={t("antigravity_voice.title")}
              status={t("settings_view.wake_word.restart_required")}
              control={<Button size="sm" disabled={restart.restarting} onClick={() => void restart.restart()}>{restart.buttonLabel}</Button>} />
          )
        ) : (
          <div className="px-4 py-3">
            <AuthWidget descriptor={descriptor} onChanged={onChanged} onSavedActivate={() => void save("api_key", true)} />
          </div>
        )}
      </SettingsGroup>
      {profile.isError && (
        <div role="alert" className="flex items-center gap-2 text-xs text-destructive">
          <span>{t("google_live.load_error")}</span>
          <Button size="sm" variant="ghost" className="h-auto px-2 py-0.5 text-xs"
            onClick={() => void profile.refetch()}>{t("apikeys_view.retry")}</Button>
        </div>
      )}
      {(message || (!saving && pending && (!subscription || supportsSubscription))) && (
        <p role="status" className="text-xs text-muted-foreground">{message || t("live.billing_pending")}</p>
      )}
      {subscription && supportsSubscription && <GeminiSubscriptionOptions />}
      {!subscription && keyReady && (
        <SettingsSection title={t("live.conversation_heading")}>
          <div className="px-4 py-3"><RealtimeOptionsControl providerId={descriptor.id} healthActive={descriptor.active} /></div>
        </SettingsSection>
      )}
      {!subscription && profile.data?.mode === "api_key" &&
        <ProviderTestControl providerId={descriptor.id} providerLabel={descriptor.label}
          section="realtime" active={descriptor.active} />}
    </section>
  );
}
