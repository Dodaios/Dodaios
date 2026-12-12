/**
 * The active look (`docs/looks.md`), shared by every place the orb shows.
 * Loaded once on first use; a pick updates every slot at once.
 */
import { useEffect, useMemo } from "react";
import { create } from "zustand";
import {
  fetchLooks,
  ORB_LOOK_ID,
  selectLook,
  type Look,
  type LookSetting,
  type LookSettingValue,
  type LookSettingValues,
} from "@/lib/looksApi";

const SETTINGS_KEY_PREFIX = "dodaios.lookSettings.";
const COLOR_RE = /^#[0-9a-fA-F]{6}$/;

function readStoredSettings(lookId: string): LookSettingValues {
  try {
    const raw = window.localStorage.getItem(SETTINGS_KEY_PREFIX + lookId);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    return parsed as LookSettingValues;
  } catch {
    return {};
  }
}

function writeStoredSettings(lookId: string, values: LookSettingValues): void {
  try {
    if (Object.keys(values).length === 0) {
      window.localStorage.removeItem(SETTINGS_KEY_PREFIX + lookId);
    } else {
      window.localStorage.setItem(SETTINGS_KEY_PREFIX + lookId, JSON.stringify(values));
    }
  } catch {
    /* private mode — preference stays in memory for this session */
  }
}

/** Coerce one user value to match the setting schema, falling back to its default. */
export function coerceSettingValue(
  setting: LookSetting,
  candidate: unknown,
): LookSettingValue {
  if (setting.type === "range") {
    if (typeof candidate !== "number" || !Number.isFinite(candidate)) return setting.default;
    const min = typeof setting.min === "number" ? setting.min : -Infinity;
    const max = typeof setting.max === "number" ? setting.max : Infinity;
    return Math.min(Math.max(candidate, min), max);
  }
  if (setting.type === "color") {
    if (typeof candidate !== "string" || !COLOR_RE.test(candidate)) return setting.default;
    return candidate.toLowerCase();
  }
  if (setting.type === "boolean") {
    return typeof candidate === "boolean" ? candidate : setting.default;
  }
  if (setting.type === "select") {
    const allowed = new Set((setting.options ?? []).map((o) => o.value));
    return typeof candidate === "string" && allowed.has(candidate) ? candidate : setting.default;
  }
  return setting.default;
}

/** Merge manifest defaults with stored overrides, validating every entry. */
export function resolveLookSettings(
  look: Pick<Look, "settings"> | null | undefined,
  overrides: LookSettingValues | undefined,
): LookSettingValues {
  const specs = look?.settings ?? [];
  const resolved: LookSettingValues = {};
  for (const spec of specs) {
    const raw = overrides && Object.prototype.hasOwnProperty.call(overrides, spec.key)
      ? overrides[spec.key]
      : undefined;
    resolved[spec.key] = coerceSettingValue(spec, raw);
  }
  return resolved;
}

interface LooksStore {
  loaded: boolean;
  active: string;
  looks: Look[];
  /** Look ids that failed in this run; they fall back to the orb until a new pick. */
  failed: Record<string, true>;
  /** Saved user overrides per look id. */
  settingOverrides: Record<string, LookSettingValues>;
  load: () => Promise<void>;
  pick: (id: string) => Promise<void>;
  markFailed: (id: string) => void;
  setLookSetting: (lookId: string, key: string, value: LookSettingValue) => void;
  resetLookSettings: (lookId: string) => void;
}

let loading: Promise<void> | null = null;

function hydrateOverrides(
  looks: Look[],
  existing: Record<string, LookSettingValues>,
): Record<string, LookSettingValues> {
  const next = { ...existing };
  for (const look of looks) {
    if (!Object.prototype.hasOwnProperty.call(next, look.id)) {
      const stored = readStoredSettings(look.id);
      if (Object.keys(stored).length > 0) next[look.id] = stored;
    }
  }
  return next;
}

export const useLooksStore = create<LooksStore>((set, get) => ({
  loaded: false,
  active: ORB_LOOK_ID,
  looks: [],
  failed: {},
  settingOverrides: {},
  load: () => {
    if (!loading) {
      loading = fetchLooks()
        .then((state) =>
          set((prev) => ({
            loaded: true,
            active: state.active,
            looks: state.looks,
            settingOverrides: hydrateOverrides(state.looks, prev.settingOverrides),
          })),
        )
        .catch(() => set({ loaded: true }))
        .finally(() => {
          loading = null;
        });
    }
    return loading;
  },
  pick: async (id) => {
    const state = await selectLook(id);
    const failed = { ...get().failed };
    delete failed[id];
    set((prev) => ({
      loaded: true,
      active: state.active,
      looks: state.looks,
      failed,
      settingOverrides: hydrateOverrides(state.looks, prev.settingOverrides),
    }));
  },
  markFailed: (id) => set((s) => ({ failed: { ...s.failed, [id]: true } })),
  setLookSetting: (lookId, key, value) =>
    set((prev) => {
      const look = prev.looks.find((entry) => entry.id === lookId);
      const spec = look?.settings?.find((entry) => entry.key === key);
      const safe = spec ? coerceSettingValue(spec, value) : value;
      const base = prev.settingOverrides[lookId] ?? readStoredSettings(lookId);
      const updated = { ...base, [key]: safe };
      writeStoredSettings(lookId, updated);
      return { settingOverrides: { ...prev.settingOverrides, [lookId]: updated } };
    }),
  resetLookSettings: (lookId) =>
    set((prev) => {
      writeStoredSettings(lookId, {});
      const next = { ...prev.settingOverrides };
      delete next[lookId];
      return { settingOverrides: next };
    }),
}));

/** The look to show now, or `null` for the orb. */
export function useActiveLook(): Look | null {
  const loaded = useLooksStore((s) => s.loaded);
  const active = useLooksStore((s) => s.active);
  const looks = useLooksStore((s) => s.looks);
  const failed = useLooksStore((s) => s.failed);
  const load = useLooksStore((s) => s.load);
  useEffect(() => {
    if (!loaded) void load();
  }, [loaded, load]);
  if (active === ORB_LOOK_ID || failed[active]) return null;
  return looks.find((look) => look.id === active) ?? null;
}

/** Resolved declarative settings for a look, plus whether any differ from default. */
export function useLookSettings(look: Look | null | undefined): {
  values: LookSettingValues;
  customized: boolean;
} {
  const overrides = useLooksStore((s) => (look ? s.settingOverrides[look.id] : undefined));
  return useMemo(() => {
    const stored = overrides ?? (look ? readStoredSettings(look.id) : undefined);
    const values = resolveLookSettings(look, stored);
    const customized = (look?.settings ?? []).some((spec) => values[spec.key] !== spec.default);
    return { values, customized };
  }, [look, overrides]);
}
