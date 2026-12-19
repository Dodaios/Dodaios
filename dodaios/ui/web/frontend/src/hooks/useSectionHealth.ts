import { useCallback, useEffect, useRef, useState } from "react";
import type { ProviderTestResult } from "./useProviders";

// Backend parity test guards the Python<->Pydantic side; this union is the UI
// mirror. Only "needs_setup" (amber) and "error" (red) draw a dot; "ok" and
// "unknown" stay silent.
export type SectionHealthStatus = "ok" | "needs_setup" | "error" | "unknown";

export interface SectionHealth {
  status: SectionHealthStatus;
  /** Machine cause (the underlying provider-test status / "not_configured" /
   * "no_active" / "local" / "ok" / "unknown") — for tooltips + debugging. */
  reason: string;
  /** Plain-English one-liner for the hover tooltip. */
  detail: string;
  /** Exact provider/integration checked by the backend. */
  subject_id: string | null;
  /**
   * Only on the `local_models` record (written by the health monitor,
   * `dodaios/local_models/health_monitor.py`): when the current status began,
   * the last time it was ok, and when the check ran — ISO or epoch seconds.
   */
  since?: string | number | null;
  last_ok?: string | number | null;
  checked_at?: string | number | null;
}

export interface SectionHealthResponse {
  sections: Record<string, SectionHealth>;
  checked_at: number;
  cached: boolean;
}

interface ProviderHealthEventDetail {
  section?: string;
  provider?: string;
  provider_label?: string;
  active?: boolean;
  result?: ProviderTestResult;
}

const SECTION_HEALTH_EVENT_SECTIONS: Record<string, string> = {
  "jarvis:brain-switched": "brain",
  "jarvis:tts-switched": "tts",
  "jarvis:stt-switched": "stt",
  "jarvis:realtime-switched": "realtime",
  "jarvis:computer-use-switched": "computer-use",
  "jarvis:dictation-polish-switched": "dictation",
  "jarvis:subagent-switched": "subagents",
  "jarvis:agent-switched": "subagents",
};

/**
 * Fetches the per-tab health rollup. The server never probes a provider for
 * it: it reads key presence and the outcomes of real calls (plus explicit
 * Test clicks). Its cache is dropped by every key save, provider switch and
 * newly recorded outcome, so a plain read is always current; `refresh=true`
 * only recomputes the cheap local checks.
 */
export async function getSectionHealth(
  refresh = false,
  signal?: AbortSignal,
): Promise<SectionHealthResponse> {
  const res = await fetch(
    `/api/providers/section-health${refresh ? "?refresh=true" : ""}`,
    { signal, cache: "no-store" },
  );
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as SectionHealthResponse;
}

export function sectionHealthForSubject(
  health: SectionHealth | undefined,
  subjectId: string | null | undefined,
): SectionHealth | undefined {
  if (!subjectId || health?.subject_id !== subjectId) return undefined;
  return health;
}

export function sectionHealthFromProviderTest(
  result: ProviderTestResult,
  providerLabel: string,
): SectionHealth {
  const status: SectionHealthStatus =
    result.status === "ok"
      ? "ok"
      : result.status === "not_configured"
        ? "needs_setup"
        : "error";
  return {
    status,
    reason: result.status,
    detail: `${providerLabel}: ${result.detail || result.status}`,
    subject_id: result.provider,
  };
}

/**
 * Drives the tab status dots in the API-Keys view, the sidebar and the dock.
 * Extracted into its own leaf module so `Sidebar.tsx` does not pull the
 * 2,000-line `useProviders.ts` CRUD module into the startup entry bundle.
 *
 * Fetches once on mount and re-reads whenever a key is saved, a provider is
 * switched, or a manual per-card test completes — so the dot tracks live.
 * Health is best-effort: a failed fetch leaves the map empty (no dots), never
 * breaking the page.
 */
export function useSectionHealth() {
  const [health, setHealth] = useState<Record<string, SectionHealth>>({});
  const requestVersion = useRef(0);
  const requestController = useRef<AbortController | null>(null);

  const reload = useCallback(async (refresh = false) => {
    const version = ++requestVersion.current;
    requestController.current?.abort();
    const controller = new AbortController();
    requestController.current = controller;
    try {
      const data = await getSectionHealth(refresh, controller.signal);
      if (version === requestVersion.current) {
        setHealth(data.sections ?? {});
      }
    } catch (error) {
      if ((error as Error).name === "AbortError") return;
      // best-effort — keep whatever we last had rather than clearing to nothing
    } finally {
      if (requestController.current === controller) {
        requestController.current = null;
      }
    }
  }, []);

  useEffect(() => {
    void reload(false);
    let timer: number | undefined;
    const clearSection = (section?: string) => {
      setHealth((previous) => {
        if (!section) return {};
        if (!(section in previous)) return previous;
        const next = { ...previous };
        delete next[section];
        return next;
      });
    };
    const onChange = (event: Event) => {
      ++requestVersion.current;
      requestController.current?.abort();

      const detail = (event as CustomEvent<ProviderHealthEventDetail>).detail;
      const section = detail?.section ?? SECTION_HEALTH_EVENT_SECTIONS[event.type];
      const testResult = detail?.result;
      if (
        event.type === "jarvis:provider-tested" &&
        detail?.active &&
        testResult &&
        section
      ) {
        setHealth((previous) => ({
          ...previous,
          [section]: sectionHealthFromProviderTest(
            testResult,
            detail.provider_label ?? testResult.provider,
          ),
        }));
      } else if (event.type !== "jarvis:provider-tested") {
        clearSection(section);
      }

      window.clearTimeout(timer);
      if (event.type === "jarvis:provider-selection-pending") return;
      timer = window.setTimeout(() => void reload(false), 400);
    };
    const onHealthRecorded = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void reload(false), 400);
    };
    window.addEventListener("jarvis:provider-health-changed", onHealthRecorded);
    const events = [
      "jarvis:subscription-changed",
      "jarvis:secret-configured",
      "jarvis:brain-switched",
      "jarvis:tts-switched",
      "jarvis:stt-switched",
      "jarvis:realtime-switched",
      "jarvis:computer-use-switched",
      "jarvis:dictation-polish-switched",
      "jarvis:subagent-switched",
      "jarvis:agent-switched",
      "jarvis:provider-tested",
      "jarvis:provider-config-changed",
      "jarvis:provider-selection-pending",
      "jarvis:provider-switch-failed",
    ];
    events.forEach((e) => window.addEventListener(e, onChange));
    return () => {
      ++requestVersion.current;
      requestController.current?.abort();
      window.clearTimeout(timer);
      events.forEach((e) => window.removeEventListener(e, onChange));
      window.removeEventListener("jarvis:provider-health-changed", onHealthRecorded);
    };
  }, [reload]);

  return { health, reload };
}
