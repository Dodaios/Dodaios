import { useCallback, useEffect, useState } from "react";

/**
 * Current wake-word configuration as returned by GET /api/settings/wake-word.
 * Mirrors the backend response in dodaios/ui/web/settings_routes.py.
 */
export interface WakeWordConfig {
  phrase: string;
  engine: string;
  wake_available: boolean;
  enabled: boolean;
}

export interface WakeActivationResult {
  ok: boolean;
  enabled: boolean;
  applied_live: boolean;
  restart_required: boolean;
  // False when jarvis.toml could not be written (not UTF-8, broken TOML, locked
  // file). The switch still applies to a running pipeline; it just will not
  // survive a restart. Reported instead of raising, so a first run can never be
  // ended by a config the user cannot repair from here (BUG-209).
  persisted: boolean;
  // Empty when persisted; otherwise the writer's own reason, in one sentence.
  message: string;
  // Translatable code for `message` ("activation_not_persisted" or empty).
  message_code?: string;
}

export function useWakeWord() {
  const [config, setConfig] = useState<WakeWordConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refetch = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch("/api/settings/wake-word");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: WakeWordConfig = await res.json();
      setConfig(data);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refetch();
    const onChanged = () => void refetch();
    window.addEventListener("jarvis:wake-word-changed", onChanged);
    return () => {
      window.removeEventListener("jarvis:wake-word-changed", onChanged);
    };
  }, [refetch]);

  const setWakeActivation = useCallback(
    async (enabled: boolean): Promise<WakeActivationResult> => {
      const res = await fetch("/api/settings/wake-word/activation", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body.detail ?? `HTTP ${res.status}`);
      }
      window.dispatchEvent(new CustomEvent("jarvis:wake-word-changed"));
      return body as WakeActivationResult;
    },
    [],
  );

  return { config, loading, error, refetch, setWakeActivation };
}
