import { LiveProfile } from "@/components/providers/LiveProfile";
import { useTierHealth } from "@/components/providers/ProviderTierSection";
import { KeyField } from "@/views/apikeys/KeyField";
import { ProviderCard } from "@/components/providers/tier/ProviderCard";
import { BrandedSelect } from "@/components/ui/select";
import { SettingsGroup, SettingsRow } from "@/views/apikeys/settingsUi";
import { GeminiLiveAccess } from "@/views/apikeys/GeminiLiveAccess";
import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";
import { useStatusLightStore } from "@/components/layout/statusLightStore";
import { Button } from "@/components/ui/button";
import { PROVIDER_BACKEND_UNREACHABLE, sectionHealthForSubject, useProviders, type ProviderTier } from "@/hooks/useProviders";
import { APIKEYS_TAB_EVENT, requestedApiKeysProvider, takeRequestedApiKeysProvider } from "@/lib/apiKeysTab";
import { subscriptionConnected, useProviderFamilies } from "@/lib/providerFamilies";
import { useLocaleChunk, useT } from "@/i18n";
import { resolveProviderTrouble } from "./providerTrouble";

function voiceMatchesProvider(modelId: string, providerId: string): boolean {
  if (!providerId) return false;
  if (modelId === providerId) return true;
  if (modelId === "openai-live" && providerId === "openai-live-subscription") return true;
  return false;
}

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
  const [focusTick, setFocusTick] = useState(0);
  const light = useStatusLightStore((s) => s.light);
  const models = providers.filter((p) =>
    p.tier === "realtime" && p.brain_switchable !== false && !p.voice_engine &&
    p.id !== "local-voice" && p.id !== "openai-live-subscription"
  );
  useEffect(() => {
    const onRequest = () => setFocusTick((count) => count + 1);
    window.addEventListener(APIKEYS_TAB_EVENT, onRequest);
    return () => window.removeEventListener(APIKEYS_TAB_EVENT, onRequest);
  }, []);
  useEffect(() => {
    if (!models.length) return;
    const asked = requestedApiKeysProvider();
    if (!asked) return;
    const match = models.find((p) => voiceMatchesProvider(p.id, asked));
    if (match) {
      takeRequestedApiKeysProvider();
      setPicked(match.id);
    }
  }, [models, focusTick]);
  const active = models.find((p) => p.active);
  const pickedRef = useRef(picked);
  pickedRef.current = picked;
  const serverActiveIdRef = useRef<string | undefined>(active?.id);
  const optimisticIdRef = useRef<string | null>(null);
  const handleActivateOptimistic = useCallback(
    (tier: ProviderTier, id: string) => {
      if (tier === "realtime") optimisticIdRef.current = id;
      setActiveOptimistic(tier, id);
    },
    [setActiveOptimistic],
  );
  useEffect(() => {
    if (optimisticIdRef.current !== null && active?.id === optimisticIdRef.current) {
      return;
    }
    optimisticIdRef.current = null;
    const prevServerActiveId = serverActiveIdRef.current;
    serverActiveIdRef.current = active?.id;
    // If an external change moved the confirmed active provider away from our
    // local draft pick, release the stale override so the picker tracks live state.
    if (pickedRef.current && active?.id && active.id !== prevServerActiveId && active.id !== pickedRef.current) {
      setPicked("");
    }
  }, [active?.id]);
  const selected = models.find((p) => p.id === picked) ?? active ?? models[0];
  const userPicked = Boolean(picked && selected && picked === selected.id);
  const VoiceProviderCard = selected?.id === "gemini-live" ? GeminiLiveAccess : ProviderCard;
  const voiceTrouble = selected
    ? resolveProviderTrouble(light, (id) => voiceMatchesProvider(selected.id, id), t)
    : null;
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
          {voiceTrouble && (
            <div
              role="alert"
              data-testid="voice-provider-trouble-banner"
              className="flex items-start gap-2.5 rounded-lg border border-warning/40 bg-warning/10 px-3.5 py-2.5 text-sm text-foreground"
            >
              <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
              <div className="min-w-0 space-y-0.5">
                <p className="m-0 font-medium text-foreground-strong">{voiceTrouble.headline}</p>
                {voiceTrouble.detail && voiceTrouble.detail !== voiceTrouble.headline && (
                  <p className="m-0 text-xs text-muted-foreground [overflow-wrap:anywhere]">{voiceTrouble.detail}</p>
                )}
              </div>
            </div>
          )}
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
                onActivateOptimistic={handleActivateOptimistic}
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
