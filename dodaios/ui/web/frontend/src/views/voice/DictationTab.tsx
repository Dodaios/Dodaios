import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useDictation } from "@/hooks/useDictation";
import { fill, useT } from "@/i18n";
import { useEventStore } from "@/store/events";
import { DictateRow } from "@/views/voice/dictation/DictateRow";
import { History } from "@/views/voice/dictation/History";
import { Notice, VoicePage } from "@/views/voice/kit";

/** How often a running dictation is asked whether it still runs. */
const ACTIVE_POLL_MS = 2000;

/** The recognizer reasons the tab has a sentence for. */
const ENGINE_NOTICES: ReadonlySet<string> = new Set([
  "no_key",
  "no_key_slow",
  "other_provider",
  "provider_gone",
]);

/**
 * The Dictation tab: how to dictate, then what was dictated.
 *
 * Top to bottom: one row that says how to dictate and carries the microphone
 * button, a notice for each thing that stands in the way (at most one sentence
 * each), and the history.
 */
export function DictationTab() {
  const t = useT();
  const {
    status,
    settings,
    soundMaster,
    saveSettings,
    entries,
    loading,
    error,
    start,
    stop,
    copyEntry,
    discardEntry,
    restoreEntry,
    deleteEntry,
    clearHistory,
    refetch,
    refetchStatus,
    refetchHistory,
    refetchStats,
  } = useDictation();
  const pushToast = useEventStore((s) => s.pushToast);
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const [pending, setPending] = useState<"start" | "stop" | null>(null);

  const active = Boolean(status?.active);
  const starting = status?.capture_phase === "starting" || (pending === "start" && !active);

  // A dictation can end without this button: the shortcut stops it, or it
  // runs into its time limit. Keep asking while one runs, so the headline
  // does not go on saying it listens.
  useEffect(() => {
    if (!active && !starting) return;
    // On a missing socket, report first-frame readiness promptly as well.
    // Keep at most one poll in flight even on older, slow servers.
    let cancelled = false;
    const delay = starting || pending === "stop" ? 250 : ACTIVE_POLL_MS;
    async function poll() {
      await refetchStatus();
      if (!cancelled) timer = window.setTimeout(poll, delay);
    }
    let timer = window.setTimeout(poll, delay);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [active, starting, pending, refetchStatus]);

  // The socket or a quick snapshot can confirm Stop before the POST returns.
  // If both responses are lost, let the user retry the idempotent stop.
  useEffect(() => {
    if (pending !== "stop") return;
    if (!active || status?.capture_phase === "transcribing") {
      setPending(null);
      return;
    }
    const timer = window.setTimeout(() => setPending(null), ACTIVE_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [pending, active, status?.capture_phase]);

  // When one has ended, its text is in the history.
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !active) {
      void refetchHistory();
      void refetchStats();
    }
    wasActive.current = active;
  }, [active, refetchHistory, refetchStats]);

  async function toggle() {
    const action = active ? "stop" : "start";
    setPending(action);
    try {
      // "auto": the backend decides on delivery whether the text goes into
      // the app in front or into this app's own input.
      if (active) await stop();
      else await start("auto");
    } catch {
      // The command may have arrived even if its response was lost.
      void refetchStatus();
      pushToast(
        "error",
        t(active ? "voiceui.dictation.stop_failed" : "voiceui.dictation.start_failed"),
      );
    } finally {
      setPending((request) => request === action ? null : request);
    }
  }

  // Three separate facts. Each is shown only when it is known: an absent
  // status says nothing about this computer, it only failed to load.
  const unavailable = !loading && status !== null && !status.available;
  const cannotType =
    !loading && status !== null && status.available && status.insertion?.can_insert === false;
  // Recognition is not where the settings suggest: no key is saved, so it
  // runs on this computer or at another provider.
  const engine = !loading && status?.available ? status.engine : undefined;
  const engineReason = ENGINE_NOTICES.has(engine?.reason ?? "") ? (engine?.reason ?? "") : "";

  return (
    <VoicePage wide testId="dictation-tab">
      {(loading || status !== null) && (
        <DictateRow
          status={status}
          loading={loading && !status}
          pending={pending}
          onToggle={() => void toggle()}
          sound={settings ? settings.sound !== false : undefined}
          soundMuted={!soundMaster}
          onSoundChange={(sound) =>
            void saveSettings({ sound }).catch(() =>
              pushToast("error", t("voiceui.dictation.action_failed")),
            )
          }
        />
      )}

      {(error || unavailable || cannotType || engineReason) && (
        <div className="flex flex-col gap-stack">
          {error && (
            <Notice
              tone="fault"
              testId="dictation-load-error"
              action={
                <Button type="button" variant="secondary" onClick={() => void refetch()}>
                  {t("voiceui.common.retry")}
                </Button>
              }
            >
              {t("voiceui.dictation.load_failed")}
            </Notice>
          )}
          {unavailable && (
            <Notice
              testId="dictation-unavailable"
              action={
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setActiveSection("voice-api-keys")}
                >
                  {t("nav.voice_api_keys")}
                </Button>
              }
            >
              {t("voiceui.dictation.unavailable")}
            </Notice>
          )}
          {cannotType && (
            <Notice testId="dictation-cannot-type">{t("voiceui.dictation.cannot_type")}</Notice>
          )}
          {engineReason && (
            <Notice
              testId="dictation-engine-notice"
              action={
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setActiveSection("voice-api-keys")}
                >
                  {t("nav.voice_api_keys")}
                </Button>
              }
            >
              {fill(t(`voiceui.dictation.engine_${engineReason}`), {
                configured: engine?.configured ?? "",
                provider: engine?.provider ?? "",
              })}
            </Notice>
          )}
        </div>
      )}

      <History
        entries={entries}
        loading={loading}
        rewriteChosen={Boolean(settings?.translate || settings?.prompt_mode)}
        copyEntry={copyEntry}
        discardEntry={discardEntry}
        restoreEntry={restoreEntry}
        deleteEntry={deleteEntry}
        clearHistory={clearHistory}
      />
    </VoicePage>
  );
}
