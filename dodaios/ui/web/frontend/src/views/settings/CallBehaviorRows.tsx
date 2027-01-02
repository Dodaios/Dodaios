import { useState } from "react";

import { Switch } from "@/components/ui/switch";
import { useSpeakCalls } from "@/hooks/useSpeakCalls";
import { useT } from "@/i18n";
import { useCallView } from "@/store/callView";
import { useEventStore } from "@/store/events";
import { SettingsRow } from "@/views/settings/SettingsLayout";

/** Toggle opt-in orb-only call view (per-window preference in localStorage). */
export function OrbOnlyCallRow() {
  const t = useT();
  const orbOnly = useCallView((s) => s.orbOnly);
  const setOrbOnly = useCallView((s) => s.setOrbOnly);
  return (
    <SettingsRow
      title={t("settings_view.orb_only_call.title")}
      description={t("settings_view.orb_only_call.description")}
      control={
        <Switch
          checked={orbOnly}
          aria-label={t("settings_view.orb_only_call.title")}
          onCheckedChange={setOrbOnly}
        />
      }
    />
  );
}

/** Toggle ``[tts] speak_calls`` so live calls use the configured app voice. */
export function SpeakCallsRow() {
  const t = useT();
  const { enabled, loading, setEnabled } = useSpeakCalls();
  const pushToast = useEventStore((s) => s.pushToast);
  const [saving, setSaving] = useState(false);

  async function onToggle(next: boolean) {
    setSaving(true);
    try {
      await setEnabled(next);
      pushToast("success", t("voice_call.voice_saved_next_call"));
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingsRow
      title={t("settings_view.speak_calls.title")}
      description={t("settings_view.speak_calls.description")}
      control={
        <Switch
          checked={enabled ?? false}
          disabled={loading || saving}
          aria-label={t("settings_view.speak_calls.title")}
          onCheckedChange={onToggle}
        />
      }
    />
  );
}
