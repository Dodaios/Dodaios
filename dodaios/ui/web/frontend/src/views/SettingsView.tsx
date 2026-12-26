import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { LanguagesGroup } from "@/views/settings/LanguagesGroup";
import { AppSettingsGroup } from "@/views/settings/AppSettingsGroup";
import { RemoteTunnelCard } from "@/views/settings/RemoteTunnelCard";
import { VolumeGroup } from "@/views/settings/VolumeGroup";
import { AudioDevicesGroup } from "@/views/settings/AudioDevicesGroup";
import { SettingsGroupBoundary } from "@/views/settings/SettingsGroupBoundary";
import {
  SettingsCard,
  SettingsPage,
  SettingsRow,
  SettingsSection,
} from "@/views/settings/SettingsLayout";
import { useWakeWord } from "@/hooks/useWakeWord";
import { backendMessage } from "@/lib/backendMessage";
import { useEventStore } from "@/store/events";
import { useT } from "@/i18n";

interface WakeSelfTestResult {
  ok: boolean;
  message: string;
  hint: string;
  // Stable codes for `message` / `hint` (dodaios/ui/web/settings_routes.py
  // WAKE_MESSAGE_CODES / WAKE_HINT_CODES, plus the wake plan's codes); the UI
  // translates them and falls back to the English sentences above.
  message_code?: string;
  message_params?: Record<string, string>;
  hint_code?: string;
}

/**
 * The General settings page: one reading column of sections, each a heading
 * over a grouped card. Every group is fault-isolated — one panel throwing
 * costs that one panel, never the whole page. Section and row anchors keep the
 * `settings-<id>` ids the hub search and the first-run guide scroll to.
 *
 * The hub always shows one slice of it (`sections`); each group belongs to
 * exactly one slice, so nothing here is reachable in two places.
 */
export function SettingsView({ searchTarget, onSearchTargetHandled, sections, title }: {
  searchTarget?: string | null;
  onSearchTargetHandled?: () => void;
  /** Only these groups (a slice the hub nav picked); every group when absent. */
  sections?: readonly string[];
  /** The slice's own title; "General" for the whole page. */
  title?: string;
} = {}) {
  const t = useT();

  useEffect(() => {
    if (!searchTarget) return;
    const target = document.getElementById(`settings-${searchTarget}`);
    if (!target) return;
    target.scrollIntoView?.({ block: "start", behavior: "smooth" });
    onSearchTargetHandled?.();
  }, [searchTarget, onSearchTargetHandled, sections]);

  // A slice reads in the order its entry names its groups.
  const shown = sections
    ? sections.flatMap((id) => SECTIONS.filter((section) => section.id === id))
    : SECTIONS;

  return (
    <div data-testid="settings-scroll" className="h-full min-h-0">
      <SettingsPage title={title ?? t("settings_hub.general")}>
        {shown.map(renderSection)}
      </SettingsPage>
    </div>
  );
}

function renderSection(section: (typeof SECTIONS)[number]) {
  return (
    <div
      key={section.id}
      id={`settings-${section.id}`}
      data-settings-section={section.id}
      data-tour={`settings-${section.id}`}
      className="scroll-mt-6"
    >
      <SettingsGroupBoundary group={section.id}>
        {section.render()}
      </SettingsGroupBoundary>
    </div>
  );
}

/**
 * The voice rows share one card. Each keeps its own boundary and its own
 * `settings-<id>` anchor, so search still lands on the exact row. The
 * realtime provider a call uses is chosen on API Keys → Live calls, the one
 * place that also sets it up.
 */
function VoiceSettingsGroup() {
  const t = useT();
  return (
    <SettingsSection title={t("settings_view.sections.voice")}>
      <SettingsCard>
        <SettingsGroupBoundary group="volume" inline>
          <VolumeGroup />
        </SettingsGroupBoundary>
        <SettingsGroupBoundary group="audio-devices" inline>
          <AudioDevicesGroup />
        </SettingsGroupBoundary>
      </SettingsCard>
    </SettingsSection>
  );
}

/** The groups in page order. */
const SECTIONS: readonly { id: string; render: () => React.ReactNode }[] = [
  { id: "languages", render: () => <LanguagesGroup /> },
  {
    id: "app",
    render: () => (
      <div className="space-y-6">
        <AppSettingsGroup />
        <RemoteTunnelCard />
      </div>
    ),
  },
  { id: "voice", render: () => <VoiceSettingsGroup /> },
  { id: "wake-word", render: () => <WakeWordPanel /> },
];

function WakeWordPanel() {
  const t = useT();
  const { config, loading, error, setWakeActivation } = useWakeWord();
  const pushToast = useEventStore((s) => s.pushToast);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<WakeSelfTestResult | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [togglingActivation, setTogglingActivation] = useState(false);
  useEffect(() => setEnabled(config?.enabled ?? false), [config]);

  async function onToggleActivation(next: boolean) {
    setTogglingActivation(true);
    setEnabled(next); // optimistic
    try {
      const activation = await setWakeActivation(next);
      if (!activation.persisted) {
        pushToast("error", t("settings_view.wake_word.msg.activation_not_persisted"));
        return;
      }
      pushToast(
        activation.restart_required ? "info" : "success",
        t(
          activation.restart_required
            ? "settings_view.wake_word.restart_required"
            : "settings_view.wake_word.activation_saved",
        ),
      );
    } catch (e) {
      setEnabled(!next); // revert on failure
      pushToast("error", (e as Error).message);
    } finally {
      setTogglingActivation(false);
    }
  }

  async function checkMicrophone() {
    setTesting(true);
    setResult(null);
    try {
      const response = await fetch("/api/settings/wake-word/self-test", { method: "POST" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setResult(await response.json());
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setTesting(false);
    }
  }

  return (
    <SettingsSection
      title={t("settings_view.wake_word.title")}
      description={t("settings_view.wake_word.description")}
    >
      <SettingsCard>
        <SettingsRow
          title={t("settings_view.wake_word.activation_title")}
          description={t("settings_view.wake_word.activation_hint")}
          control={
            <Switch
              checked={enabled}
              disabled={loading || togglingActivation || !config || (!enabled && !config.wake_available)}
              aria-label={t("settings_view.wake_word.activation_title")}
              onCheckedChange={onToggleActivation}
            />
          }
        >
          {error && <p className="text-sm text-destructive">{error}</p>}
          {config && !config.wake_available && (
            <p role="alert" className="text-sm text-destructive">
              {t("settings_view.wake_word.msg.model_missing")}
            </p>
          )}
        </SettingsRow>
        <div className="flex flex-wrap items-center gap-3 px-4 py-3">
          <Button variant="outline" onClick={checkMicrophone} disabled={testing}>
            {testing && <Loader2 aria-hidden className="animate-spin" />}
            {testing ? t("settings_view.wake_word.self_test_running") : t("settings_view.wake_word.self_test_button")}
          </Button>
          {result && (
            <p role="status" className={result.ok ? "text-sm" : "text-sm text-destructive"}>
              {backendMessage(t, "settings_view.wake_word.msg", result.message_code, result.message_params, result.message)}
              {" "}
              {backendMessage(t, "settings_view.wake_word.hint", result.hint_code, result.message_params, result.hint)}
            </p>
          )}
        </div>
      </SettingsCard>
    </SettingsSection>
  );
}

/*
 * The keybind rows moved to their own Settings-hub page ("Keyboard shortcuts",
 * views/ShortcutsView). Re-exported so existing imports keep resolving.
 */
export { KeybindsPanel } from "@/views/settings/KeybindsPanel";
