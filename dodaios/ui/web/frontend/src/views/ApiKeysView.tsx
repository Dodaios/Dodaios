import { useEffect, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { PageHeader } from "@/components/layout/PageHeader";
import { LiveProfile } from "@/components/providers/LiveProfile";
import { useTierHealth } from "@/components/providers/ProviderTierSection";
import { Button } from "@/components/ui/button";
import { AgentsTab } from "@/views/apikeys/AgentsTab";
import { KeyField } from "@/views/apikeys/KeyField";
import { ProviderCard } from "@/components/providers/tier/ProviderCard";
import { BrandedSelect } from "@/components/ui/select";
import { SettingsGroup, SettingsRow } from "@/views/apikeys/settingsUi";
import { VoiceCallStatus } from "@/views/apikeys/VoiceCallStatus";
import { GeminiLiveAccess } from "@/views/apikeys/GeminiLiveAccess";
import { PROVIDER_BACKEND_UNREACHABLE, sectionHealthForSubject, useProviders, useSectionHealth } from "@/hooks/useProviders";
import { APIKEYS_TAB_EVENT, takeRequestedApiKeysTab } from "@/lib/apiKeysTab";
import { useProviderFamilies } from "@/lib/providerFamilies";
import { useLocaleChunk, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { DodaiosApiGroup } from "@/views/settings/DodaiosApiGroup";

// Agents first: the providers are set up there; live calls reuse the OpenAI login.
const TABS = ["agents", "voice"] as const;
type Tab = (typeof TABS)[number];
const TAB_STORAGE_KEY = "jarvis.apikeys.tab";

const isTab = (value: string | null): value is Tab => value !== null && (TABS as readonly string[]).includes(value);

function rememberTab(tab: Tab) {
  try {
    localStorage.setItem(TAB_STORAGE_KEY, tab);
  } catch {
    // Remembering the tab is a convenience; without storage it resets.
  }
}

function initialTab(): Tab {
  // A link from elsewhere in the app (requestApiKeysTab) wins over the last tab.
  const asked = takeRequestedApiKeysTab();
  if (isTab(asked)) {
    rememberTab(asked);
    return asked;
  }
  try {
    const saved = localStorage.getItem(TAB_STORAGE_KEY);
    if (saved && (TABS as readonly string[]).includes(saved)) return saved as Tab;
  } catch {
    // Private mode / no storage: open on the first tab.
  }
  return "agents";
}

/**
 * API Keys, in two parts behind one centred switch, both as a provider list
 * beside the selected provider's settings:
 *
 * - Live calls: calls run on a realtime speech-to-speech provider, picked
 *   from the realtime cards. GPT-Live has its own settings (paid with the
 *   ChatGPT subscription or one OpenAI key, its voice and the thinking model
 *   that answers with tools). The voice that reads answers aloud and speaks
 *   notices outside calls is picked below them;
 * - Agents: every company the assistant's agents can run on, any number of
 *   them on at once, each reached by its subscription or its API key.
 */
export function ApiKeysView() {
  const t = useT();
  // The page's own strings load with it; nothing paints raw keys meanwhile.
  const stringsReady = useLocaleChunk("providers");
  const { providers, refetch } = useProviders();
  const families = useProviderFamilies();
  const { health } = useSectionHealth();
  const [tab, setTab] = useState<Tab>(initialTab);
  const choose = (next: Tab) => {
    setTab(next);
    rememberTab(next);
  };
  // A link that arrives while the page is already open moves it too.
  useEffect(() => {
    const onRequest = () => {
      const asked = takeRequestedApiKeysTab();
      if (isTab(asked)) {
        setTab(asked);
        rememberTab(asked);
      }
    };
    window.addEventListener(APIKEYS_TAB_EVENT, onRequest);
    return () => window.removeEventListener(APIKEYS_TAB_EVENT, onRequest);
  }, []);

  if (!stringsReady) {
    return (
      <div role="status" aria-busy="true" className="flex h-full items-center justify-center">
        <Loader2 aria-hidden="true" className="h-5 w-5 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col" data-tour="apikeys-page">
      <div className="shrink-0 px-8">
        <PageHeader
          title={t("apikeys_view.title")}
          description={t("providers_page.subtitle")}
          actions={
            <Button
              size="sm"
              variant="ghost"
              className="text-muted-foreground"
              data-testid="providers-refresh"
              disabled={families.loading}
              onClick={() => {
                refetch();
                void families.reload();
              }}
            >
              {families.loading ? <Loader2 className="animate-spin" /> : <RefreshCw />}
              <CheckedAgo at={families.checkedAt} />
            </Button>
          }
        />
        <div className="flex justify-center">
          <TabSwitch value={tab} onChange={choose} />
        </div>
      </div>

      <div
        data-testid="api-keys-provider-scroll"
        className="min-h-0 flex-1 overflow-y-auto scrollbar-jarvis px-8 pb-10 pt-6"
      >
        <div key={tab} role="tabpanel" id="apikeys-panel" aria-labelledby={`apikeys-tab-${tab}`} className="profile-rise w-full">
          {tab === "voice" && <VoiceTab data={families} onSaved={refetch} />}
          {tab === "agents" &&
            (families.error === "restart_required" ? (
              <RestartNeeded />
            ) : (
              <AgentsTab data={families} providers={providers} health={health} onProvidersChanged={refetch} />
            ))}
          {/* The Control Key unlocks the browser UI and authenticates local agents. */}
          {tab === "agents" && (
            <div className="mt-10">
              <DodaiosApiGroup />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** A segmented switch between the page's parts. */
function TabSwitch({ value, onChange }: { value: Tab; onChange: (tab: Tab) => void }) {
  const t = useT();
  return (
    <div
      role="tablist"
      aria-label={t("apikeys_view.title")}
      data-testid="api-keys-category-tabs"
      className="inline-flex rounded-lg border border-border/60 bg-card/40 p-0.5"
    >
      {TABS.map((tab) => (
        <button
          key={tab}
          type="button"
          role="tab"
          id={`apikeys-tab-${tab}`}
          aria-selected={value === tab}
          aria-controls="apikeys-panel"
          onClick={() => onChange(tab)}
          className={cn(
            "h-7 rounded-md px-3 text-sm font-medium transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            value === tab ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {t(`providers_page.tab_${tab}`)}
        </button>
      ))}
    </div>
  );
}

function VoiceTab({
  data,
  onSaved,
}: {
  data: ReturnType<typeof useProviderFamilies>;
  onSaved: () => void;
}) {
  const t = useT();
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
  const VoiceProviderCard = selected?.id === "gemini-live" ? GeminiLiveAccess : ProviderCard;
  return (
    <div data-testid="apikeys-voice" className="mx-auto flex w-full max-w-3xl flex-col gap-group">
      <VoiceCallStatus />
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
                onSaved={onSaved}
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
              <VoiceProviderCard key={selected.id} descriptor={selected}
                onChanged={refetch} onActivateOptimistic={setActiveOptimistic}
                autoActivateOnSave={!providers.some((p) => p.tier === "realtime" && p.active)}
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

/** "Checked 2 min ago", re-rendered every half minute. */
function CheckedAgo({ at }: { at: number | null }) {
  const t = useT();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  if (at === null) return <>{t("providers_page.checking")}</>;
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  return (
    <>
      {minutes < 1
        ? t("providers_page.checked_now")
        : t("providers_page.checked_minutes").replace("{0}", String(minutes))}
    </>
  );
}

/**
 * The window runs a newer page than its backend: the bundle reloads on its
 * own after an update, the server does not. One sentence and one button,
 * instead of an error that suggests something is broken.
 */
function RestartNeeded() {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const [restarting, setRestarting] = useState(false);

  async function restart() {
    setRestarting(true);
    try {
      const response = await fetch("/api/settings/restart-app", { method: "POST" });
      if (response.status === 409) {
        pushToast("warning", t("topbar.restart_missions_running"));
        setRestarting(false);
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      // The window closes and relaunches; the button stays busy until then.
    } catch (cause) {
      pushToast("error", (cause as Error).message);
      setRestarting(false);
    }
  }

  return (
    <div
      role="status"
      data-testid="providers-restart-needed"
      className="flex items-center gap-4 rounded-xl border border-border/60 bg-card/40 px-4 py-3"
    >
      <RefreshCw aria-hidden="true" className="h-4 w-4 shrink-0 text-muted-foreground" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground">{t("providers_page.restart_title")}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{t("providers_page.restart_desc")}</p>
      </div>
      <Button size="sm" disabled={restarting} onClick={() => void restart()}>
        {restarting && <Loader2 className="animate-spin" />}
        {t("providers_page.restart_action")}
      </Button>
    </div>
  );
}
