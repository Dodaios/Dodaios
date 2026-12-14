/** Smart model selection mode helpers for composer pickers (runner-agnostic). */

export type SmartModelMode = "intelligent" | "balanced" | "fastest";

export const SMART_MODEL_MODES: readonly SmartModelMode[] = [
  "intelligent",
  "balanced",
  "fastest",
] as const;

export interface SmartModelPick {
  provider: string;
  runner: string;
  mode: SmartModelMode;
  model: string;
  label: string;
  reason: string;
  source: "catalog" | "curated" | "default";
  candidates_considered: number;
}

export interface SmartModelModeOption {
  mode: SmartModelMode;
  label: string;
  tip: string;
}

export function isSmartModelMode(value: unknown): value is SmartModelMode {
  return (
    typeof value === "string" &&
    (SMART_MODEL_MODES as readonly string[]).includes(value.trim().toLowerCase())
  );
}

export function smartModelModeOptions(t: (key: string) => string): SmartModelModeOption[] {
  const base = "thread_turn.smart_model";
  return SMART_MODEL_MODES.map((mode) => ({
    mode,
    label: t(`${base}.${mode}`),
    tip: t(`${base}.${mode}_tip`),
  }));
}

export async function fetchSmartModel(
  provider: string,
  mode: SmartModelMode = "balanced",
  surface: string = "agent",
  fetchImpl: typeof fetch = fetch,
): Promise<SmartModelPick> {
  const params = new URLSearchParams({ provider, mode, surface });
  const resp = await fetchImpl(`/api/agent-chat/smart-model?${params.toString()}`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  if (!resp.ok) {
    throw new Error(`Smart model lookup failed (${resp.status})`);
  }
  return (await resp.json()) as SmartModelPick;
}
