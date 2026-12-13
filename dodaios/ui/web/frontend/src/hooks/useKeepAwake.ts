import { useCallback, useEffect, useState } from "react";

export interface KeepAwakeStatus {
  enabled: boolean;
  supported: boolean;
  active: boolean;
  active_leases: number;
  platform: string;
  mechanism: string;
}

export interface KeepAwakeSaveResult extends KeepAwakeStatus {
  ok: boolean;
  persisted: boolean;
}

/** Loads /api/settings/keep-awake and exposes setEnabled(). */
export function useKeepAwake() {
  const [status, setStatus] = useState<KeepAwakeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refetch = useCallback(async () => {
    setError(null);
    try {
      const res = await fetch("/api/settings/keep-awake");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: KeepAwakeStatus = await res.json();
      setStatus(data);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refetch();
  }, [refetch]);

  const setEnabled = useCallback(async (enabled: boolean): Promise<KeepAwakeSaveResult> => {
    const res = await fetch("/api/settings/keep-awake", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled, persist: true }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.detail ?? `HTTP ${res.status}`);
    }
    const result = body as KeepAwakeSaveResult;
    setStatus(result);
    return result;
  }, []);

  return { status, loading, error, refetch, setEnabled };
}
