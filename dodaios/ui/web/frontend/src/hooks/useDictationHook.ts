import { useCallback, useEffect, useState } from "react";

import { robustCopy } from "@/lib/clipboard";
import {
  DICTATION_SETTINGS_EVENT,
  announceDictationSettings,
  type DictationSettingsEventDetail,
} from "@/hooks/usePromptMode";
import type {
  DictationChoices,
  DictationCustom,
  DictationEntry,
  DictationPolishTest,
  DictationRestoreResult,
  DictationSettings,
  DictationStats,
  DictationStatus,
  DictationWordingProvider,
} from "./useDictation";

async function unwrap<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error((body as { detail?: string }).detail ?? `HTTP ${res.status}`);
  }
  return body as T;
}

/**
 * Runs the fixed sample through the user's live polish configuration.
 *
 * The only way to SEE this feature: when it works it is invisible by design,
 * and when it fails it silently delivers the raw text. Non-destructive — it
 * writes no setting and touches no history — so the UI can offer it as a plain
 * "Test" button next to the switch.
 */
export async function testDictationPolish(): Promise<DictationPolishTest> {
  return unwrap<DictationPolishTest>(
    await fetch("/api/dictation/polish/test", { method: "POST" }),
  );
}

/**
 * Loads dictation status, settings, history and stats, and exposes start/stop,
 * a partial settings save, and the four per-entry actions (copy, discard,
 * restore, hard delete). Mirrors useDictionary's fetch/error/loading shape.
 */
export function useDictation() {
  const [status, setStatus] = useState<DictationStatus | null>(null);
  const [settings, setSettings] = useState<DictationSettings | null>(null);
  const [choices, setChoices] = useState<DictationChoices | null>(null);
  const [wordingProvider, setWordingProvider] =
    useState<DictationWordingProvider | null>(null);
  const [custom, setCustom] = useState<DictationCustom | null>(null);
  // The app-wide sound switch; off silences the dictation cue too.
  const [soundMaster, setSoundMaster] = useState(true);
  const [entries, setEntries] = useState<DictationEntry[]>([]);
  const [stats, setStats] = useState<DictationStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refetchStatus = useCallback(async () => {
    try {
      const data = await unwrap<DictationStatus>(
        await fetch("/api/dictation/status"),
      );
      setStatus(data);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const refetchHistory = useCallback(async () => {
    try {
      // Discarded entries stay in the list: they are the ones the Restore
      // button exists for, and filtering them out would make Restore
      // unreachable from the UI that owns it.
      const data = await unwrap<{ entries: DictationEntry[] }>(
        await fetch("/api/dictation/history?limit=50&include_discarded=true"),
      );
      setEntries(data.entries ?? []);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const refetchStats = useCallback(async () => {
    // Stats are an informational strip. A backend that cannot answer must not
    // blank the whole view with a red error line — the strip just stays away.
    try {
      const data = await unwrap<DictationStats>(
        await fetch("/api/dictation/stats"),
      );
      setStats(data);
    } catch {
      setStats(null);
    }
  }, []);

  const refetch = useCallback(async () => {
    setError(null);
    try {
      const data = await unwrap<{
        settings: DictationSettings;
        choices: DictationChoices;
        custom?: DictationCustom;
        wording_provider?: DictationWordingProvider;
        sound_effects_master?: boolean;
      }>(await fetch("/api/dictation/settings"));
      setSettings(data.settings);
      setSoundMaster(data.sound_effects_master !== false);
      setChoices(data.choices);
      setCustom(data.custom ?? null);
      setWordingProvider(data.wording_provider ?? null);
      await Promise.all([refetchStatus(), refetchHistory(), refetchStats()]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [refetchStatus, refetchHistory, refetchStats]);

  useEffect(() => {
    void refetch();
  }, [refetch]);

  // A flip made elsewhere — the Prompt Mode pill on the Jarvis bar — reaches
  // this settings block without a refetch, so the card under Voice never
  // shows a switch the bar just moved in the other position.
  useEffect(() => {
    const onSettings = (ev: Event) => {
      const detail = (ev as CustomEvent<DictationSettingsEventDetail>).detail;
      if (!detail?.settings) return;
      setSettings((prev) =>
        prev ? { ...prev, ...(detail.settings as Partial<DictationSettings>) } : prev,
      );
    };
    window.addEventListener(DICTATION_SETTINGS_EVENT, onSettings);
    return () => window.removeEventListener(DICTATION_SETTINGS_EVENT, onSettings);
  }, []);

  const start = useCallback(
    async (target: "auto" | "insert" | "chat" = "auto") => {
      await unwrap(
        await fetch("/api/dictation/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target }),
        }),
      );
      await refetchStatus();
    },
    [refetchStatus],
  );

  const stop = useCallback(async () => {
    await unwrap(await fetch("/api/dictation/stop", { method: "POST" }));
    await refetchStatus();
    await refetchHistory();
    await refetchStats();
  }, [refetchStatus, refetchHistory, refetchStats]);

  const saveSettings = useCallback(
    async (patch: Partial<DictationSettings>) => {
      const data = await unwrap<{ settings: DictationSettings }>(
        await fetch("/api/dictation/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...patch, persist: true }),
        }),
      );
      setSettings(data.settings);
      announceDictationSettings(data.settings as unknown as Record<string, unknown>);
      if ("polish_provider" in patch) {
        // Provider resolution depends on credentials and the privacy floor;
        // the old label must not survive a successful provider change.
        setWordingProvider(null);
        try {
          const resolved = await unwrap<{ wording_provider?: DictationWordingProvider }>(
            await fetch("/api/dictation/settings"),
          );
          setWordingProvider(resolved.wording_provider ?? null);
        } catch (e) {
          setError((e as Error).message);
        }
      }
      await refetchStatus();
    },
    [refetchStatus],
  );

  /**
   * Soft delete. The entry stays in the list wearing a "Discarded" badge —
   * filtering it out here would strand the Restore button that is the whole
   * point of a recoverable delete.
   */
  const discardEntry = useCallback(async (id: string) => {
    const data = await unwrap<{ entry: DictationEntry }>(
      await fetch(`/api/dictation/history/${encodeURIComponent(id)}/discard`, {
        method: "POST",
      }),
    );
    setEntries((prev) =>
      prev.map((e) =>
        e.id === id ? (data.entry ?? { ...e, discarded: true }) : e,
      ),
    );
  }, []);

  /** Un-discards, and re-transcribes from the kept audio when there is text to win back. */
  const restoreEntry = useCallback(async (id: string) => {
    const data = await unwrap<DictationRestoreResult>(
      await fetch(`/api/dictation/history/${encodeURIComponent(id)}/restore`, {
        method: "POST",
      }),
    );
    setEntries((prev) =>
      prev.map((e) =>
        e.id === id ? (data.entry ?? { ...e, discarded: false }) : e,
      ),
    );
    return data;
  }, []);

  /** Hard delete — gone from disk, audio sidecar included. */
  const deleteEntry = useCallback(async (id: string) => {
    await unwrap(
      await fetch(`/api/dictation/history/${encodeURIComponent(id)}`, {
        method: "DELETE",
      }),
    );
    setEntries((prev) => prev.filter((e) => e.id !== id));
  }, []);

  const clearHistory = useCallback(async () => {
    await unwrap(await fetch("/api/dictation/history", { method: "DELETE" }));
    setEntries([]);
    await refetchStats();
  }, [refetchStats]);

  /**
   * Copies one entry's delivered text (falling back to the raw transcript).
   * Returns false when every clipboard path failed, so the caller can say so
   * instead of claiming a copy that never happened.
   */
  const copyEntry = useCallback(
    async (id: string) => {
      const entry = entries.find((e) => e.id === id);
      if (!entry) return false;
      return robustCopy(entry.text || entry.raw_text);
    },
    [entries],
  );

  return {
    status,
    settings,
    choices,
    wordingProvider,
    custom,
    soundMaster,
    entries,
    stats,
    loading,
    error,
    start,
    stop,
    saveSettings,
    copyEntry,
    discardEntry,
    restoreEntry,
    deleteEntry,
    clearHistory,
    refetch,
    refetchStatus,
    refetchHistory,
    refetchStats,
  };
}
