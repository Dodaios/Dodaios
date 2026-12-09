import { LiveProfile } from "@/components/providers/LiveProfile";
import { useTierHealth } from "@/components/providers/ProviderTierSection";
import { KeyField } from "@/views/apikeys/KeyField";
import { ProviderCard } from "@/components/providers/tier/ProviderCard";
import { BrandedSelect } from "@/components/ui/select";
import { SettingsGroup, SettingsRow } from "@/views/apikeys/settingsUi";
import { GeminiLiveAccess } from "@/views/apikeys/GeminiLiveAccess";
import { useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { PROVIDER_BACKEND_UNREACHABLE, sectionHealthForSubject, useProviders } from "@/hooks/useProviders";
import { subscriptionConnected, useProviderFamilies } from "@/lib/providerFamilies";
import { useLocaleChunk, useT } from "@/i18n";

export default function OnboardingVoiceProviders() {
  const data = useProviderFamilies();
  return <VoiceProviderSetup data={data} onboarding />;
}

export function VoiceProviderSetup({
  data, onboarding = false,
}: {
  onboarding?: boolean;
  data: ReturnType<typeof useProviderFamilies>;
}) {
  const t = useT();
  const stringsReady = useLocaleChunk("providers");
  const openai = data.families?.find((family) => family.id === "openai");
  const { providers, loading, error, refetch, setActiveOptimistic } = useProviders();
  const health = useTierHealth(providers);
  const [picked, setPicked] = useState("");
  const models = providers.filter((p) =>
    p.tier === "realtime" && p.brain_switchable !== false && !p.voice_engine &&
    p.id !== "local-voice" && p.id !== "openai-live-subscription"
  );
  const active = models.find((p) => p.active);
  const selected = models.find((p) => p.id === picked) ?? active ?? models[0];
  const userPicked = Boolean(picked && selected && picked === selected.id);
  const VoiceProviderCard = selected?.id === "gemini-live" ? GeminiLiveAccess : ProviderCard;
  if (!stringsReady) return <Loader2 aria-label={t("apikeys_view.loading_providers")} className="h-4 w-4 animate-spin" />;
  return (
    <div data-testid="apikeys-voice" className="mx-auto flex w-full max-w-3xl flex-col gap-group">
      {error ? (
        <div role="alert" className="text-sm text-destructive">
          {t(error === PROVIDER_BACKEND_UNREACHABLE ? "apikeys_view.backend_unavailable" : "apikeys_view.load_error")}
          <Button variant="ghost" onClick={refetch}>{t("apikeys_view.retry")}</Button>
        </div>
      ) : selected ? (
        <div data-testid="voice-realtime" className="space-y-4">
          <SettingsGroup>
            <SettingsRow title={t("apikeys_view.realtime_model_label")} control={
              <BrandedSelect
                testId="live-model-picker"
                className="w-full sm:w-60"
                ariaLabel={t("apikeys_view.realtime_model_label")}
                value={selected.id}
                onValueChange={setPicked}
                options={models.map((p) => ({ value: p.id, label: p.label }))}
              />
            } />
          </SettingsGroup>
          {selected.configuration_surface === "live" ? (
            <SettingsGroup divided={false} className="p-4">
              <LiveProfile
                key={selected.id}
                autoActivate={userPicked}
                preferConnectedSubscription={onboarding && subscriptionConnected(data.subscriptions.codex)}
                onSaved={refetch}
                keyField={
                  <KeyField
                    slot={openai?.key_slot ?? "openai_api_key"}
                    present={openai?.key_present ?? false}
                    providerLabel="OpenAI"
                    dashboardUrl={openai?.dashboard_url}
                    onChanged={() => void data.reload()}
                    testId="voice-key"
                  />
                }
              />
            </SettingsGroup>
          ) : (
            <SettingsGroup divided={false}>
              <VoiceProviderCard
                preferConnectedSubscription={onboarding && subscriptionConnected(data.subscriptions.antigravity)}
                key={selected.id}
                descriptor={selected}
                autoActivate={userPicked}
                onChanged={refetch}
                onActivateOptimistic={setActiveOptimistic}
                autoActivateOnSave={userPicked || !providers.some((p) => p.tier === "realtime" && p.active)}
                health={selected.active ? sectionHealthForSubject(health.realtime, selected.id) : undefined}
              />
            </SettingsGroup>
          )}
        </div>
      ) : (
        <p role="status">{t(loading ? "apikeys_view.loading_providers" : "apikeys_view.no_providers_in_tier")}</p>
      )}
    </div>
  );
}
