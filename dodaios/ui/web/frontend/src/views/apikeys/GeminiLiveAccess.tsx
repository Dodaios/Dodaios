import { useId, useState, type ComponentProps } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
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

export function GeminiLiveAccess({ descriptor, onChanged, preferConnectedSubscription }: ComponentProps<typeof ProviderCard> & { preferConnectedSubscription?: boolean }) {
  const t = useT();
  const saveHintId = useId();
  const cache = useQueryClient();
  const restart = useRestartApp();
  const [draft, setDraft] = useState<Access | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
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
  const keyReady = descriptor.secret_keys.some((k) =>
    descriptor.secrets_effective?.[k] || descriptor.secrets_set?.[k]) || descriptor.configured;
  const suggestSubscription = preferConnectedSubscription && supportsSubscription && !keyReady && !descriptor.active;
  const mode = draft ?? (suggestSubscription ? "subscription" : profile.data?.mode ?? "api_key");
  const pending = mode !== profile.data?.mode;
  const saved = Boolean(profile.data && !pending && descriptor.active);
  const subscription = mode === "subscription";

  const saveBlocker = !profile.data
    ? (profile.isError ? "google_live.load_error" : "live.loading")
    : subscription && !supportsSubscription ? "settings_view.wake_word.restart_required"
    : !subscription && !keyReady ? "custom_apis.errors.key_required" : null;

  async function save() {
    if (saving || !profile.data || (subscription && !supportsSubscription)) return;
    setSaving(true);
    setMessage("");
    try {
      const result = await switchRealtimeProvider(descriptor.id, false, supportsSubscription ? mode : undefined);
      cache.setQueryData<Profile>(queryKey, { ...profile.data, mode });
      setDraft(null);
      setMessage(result.access_status && refusals.has(result.access_status)
        ? t(`antigravity_voice.${result.access_status}`) : t("live.saved"));
      onChanged();
      window.dispatchEvent(new CustomEvent("jarvis:realtime-switched"));
    } catch (error) {
      const detail = error instanceof Error ? error.message : "";
      setMessage(refusals.has(detail) ? t(`antigravity_voice.${detail}`) : detail || t("google_live.save_error"));
    } finally { setSaving(false); }
  }

  return (
    <section aria-label={descriptor.label} className="space-y-5 p-4" data-testid="provider-card-gemini-live">
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-sm text-foreground" data-testid="provider-row-gemini-live">
          <ProviderLogo providerId={descriptor.id} label={descriptor.label} size="sm" />
          {descriptor.label}
        </h2>
        {saved ? <span className="text-xs text-muted-foreground">{t("google_live.selected")}</span> : (
          <Button size="sm" variant="outline" disabled={saving || Boolean(saveBlocker)} aria-describedby={saveBlocker ? saveHintId : undefined}
            onClick={() => void save()}>{t("google_live.save")}</Button>
        )}
      </div>
      {!saved && saveBlocker && !profile.isError && <p id={saveHintId} role="status" className="text-xs text-muted-foreground">{t(saveBlocker)}</p>}
      <SettingsGroup>
        <SettingsRow title={t("providers_page.access_title")} control={
          <Segmented<Access> size="xs" testId="gemini-live-access" label={t("providers_page.access_title")}
            value={mode} disabled={!profile.data || saving}
            onChange={(v) => { setDraft(v); setMessage(""); }}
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
            <AuthWidget descriptor={descriptor} onChanged={onChanged} />
          </div>
        )}
      </SettingsGroup>
      {profile.isError && (
        <div role="alert" className="flex items-center gap-2 text-xs text-destructive">
          <span id={saveHintId}>{t("google_live.load_error")}</span>
          <Button size="sm" variant="ghost" className="h-auto px-2 py-0.5 text-xs"
            onClick={() => void profile.refetch()}>{t("apikeys_view.retry")}</Button>
        </div>
      )}
      {(message || (pending && (!subscription || supportsSubscription))) && (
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
