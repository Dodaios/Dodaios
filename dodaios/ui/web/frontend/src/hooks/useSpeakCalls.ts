import { useCallback, useEffect, useState } from "react";

/** Toggle ``[tts] speak_calls`` so live calls use the app's configured TTS voice. */
export interface SpeakCallsResult {
  ok: boolean;
  enabled: boolean;
  persisted: boolean;
  applies: string;
}

export function useSpeakCalls() {
  const [enabled, setEnabledState] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refetch = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch("/api/settings/tts-speak-calls");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setEnabledState(Boolean(data.enabled));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refetch();
  }, [refetch]);

  const setEnabled = useCallback(async (next: boolean): Promise<SpeakCallsResult> => {
    const res = await fetch("/api/settings/tts-speak-calls", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: next }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail ?? `HTTP ${res.status}`);
    setEnabledState(Boolean(body.enabled));
    return body as SpeakCallsResult;
  }, []);

  return { enabled, loading, error, refetch, setEnabled };
}
