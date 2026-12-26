/**
 * Remappable UI keybindings backed by `/api/settings/keybindings` (`[ui.keybindings]`
 * in `jarvis.toml`).
 *
 * Keeps a small curated catalog of global UI actions (command palette, new chat,
 * Agentic IDE, Settings) with platform defaults and user overrides persisted on
 * the backend.
 */
import { create } from "zustand";
import { hostChordPlatform, parseChord, type ChordPlatform } from "@/lib/quickSwitchChord";

export type UiKeybindingAction =
  | "command_palette"
  | "new_chat"
  | "open_agentic_ide"
  | "open_settings";

export interface KeybindingDefinition {
  id: UiKeybindingAction;
  labelKey: string;
  descriptionKey: string;
  defaultMac: string;
  defaultPc: string;
}

export const KEYBINDING_DEFINITIONS: readonly KeybindingDefinition[] = [
  {
    id: "command_palette",
    labelKey: "keybindings_settings.actions.command_palette.label",
    descriptionKey: "keybindings_settings.actions.command_palette.description",
    defaultMac: "cmd+k",
    defaultPc: "ctrl+k",
  },
  {
    id: "new_chat",
    labelKey: "keybindings_settings.actions.new_chat.label",
    descriptionKey: "keybindings_settings.actions.new_chat.description",
    defaultMac: "cmd+shift+n",
    defaultPc: "ctrl+shift+n",
  },
  {
    id: "open_agentic_ide",
    labelKey: "keybindings_settings.actions.open_agentic_ide.label",
    descriptionKey: "keybindings_settings.actions.open_agentic_ide.description",
    defaultMac: "cmd+shift+i",
    defaultPc: "ctrl+shift+i",
  },
  {
    id: "open_settings",
    labelKey: "keybindings_settings.actions.open_settings.label",
    descriptionKey: "keybindings_settings.actions.open_settings.description",
    defaultMac: "cmd+,",
    defaultPc: "ctrl+,",
  },
] as const;

export function defaultKeybindingFor(
  action: UiKeybindingAction,
  platform: ChordPlatform = hostChordPlatform(),
): string {
  const def = KEYBINDING_DEFINITIONS.find((d) => d.id === action);
  if (!def) return "";
  return platform === "mac" ? def.defaultMac : def.defaultPc;
}

export function effectiveKeybinding(
  action: UiKeybindingAction,
  overrides: Record<string, string>,
  platform: ChordPlatform = hostChordPlatform(),
): string {
  const custom = overrides[action]?.trim().toLowerCase();
  return custom || defaultKeybindingFor(action, platform);
}

const CODE_TO_KEY: Record<string, string> = {
  Space: "space",
  Comma: ",",
  Period: ".",
  Slash: "/",
  Semicolon: ";",
  BracketLeft: "[",
  BracketRight: "]",
  Minus: "-",
  Equal: "=",
  Enter: "enter",
  Tab: "tab",
  Backspace: "backspace",
  ArrowUp: "up",
  ArrowDown: "down",
  ArrowLeft: "left",
  ArrowRight: "right",
};

const BARE_MODIFIER_KEYS = new Set(["Control", "Shift", "Alt", "Meta", "AltGraph"]);

export function keyEventToken(event: Pick<KeyboardEvent, "key" | "code">): string | null {
  if (BARE_MODIFIER_KEYS.has(event.key)) return null;
  if (/^Key[A-Z]$/.test(event.code)) return event.code.slice(3).toLowerCase();
  if (/^Digit[0-9]$/.test(event.code)) return event.code.slice(5);
  if (/^F[0-9]{1,2}$/.test(event.code)) return event.code.toLowerCase();
  if (CODE_TO_KEY[event.code]) return CODE_TO_KEY[event.code];
  const k = event.key?.trim().toLowerCase();
  if (!k || k === "unidentified" || k === "dead") return null;
  if (k === " ") return "space";
  return k;
}

/**
 * Convert a KeyboardEvent into a normalized combo string such as `"ctrl+k"` or
 * `"cmd+shift+p"`. Returns `null` for bare modifiers or Escape (cancel).
 */
export function keyEventToCombo(
  event: Pick<KeyboardEvent, "key" | "code" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey"> & {
    getModifierState?: (key: string) => boolean;
  },
): string | null {
  if (event.key === "Escape") return null;
  const token = keyEventToken(event);
  if (!token) return null;
  const altGr = event.getModifierState?.("AltGraph") === true;
  const mods: string[] = [];
  if (event.ctrlKey && !altGr) mods.push("ctrl");
  if (event.altKey || altGr) mods.push("alt");
  if (event.shiftKey) mods.push("shift");
  if (event.metaKey) mods.push("cmd");
  return [...mods, token].join("+");
}

/**
 * Match a KeyboardEvent against a normalized keybinding combo like `"ctrl+k"`,
 * `"cmd+k"`, `"ctrl+shift+p"`, or `"ctrl+,"`.
 */
export function eventMatchesKeybinding(
  event: Pick<KeyboardEvent, "key" | "code" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey"> & {
    getModifierState?: (key: string) => boolean;
  },
  combo: string,
): boolean {
  const { mods, keys } = parseChord(combo);
  if (keys.length !== 1) return false;
  const token = keyEventToken(event);
  if (token !== keys[0]) return false;
  const altGr = event.getModifierState?.("AltGraph") === true;
  const held = {
    ctrl: event.ctrlKey && !altGr,
    alt: event.altKey || altGr,
    shift: event.shiftKey,
    meta: event.metaKey,
  };
  return (Object.keys(held) as (keyof typeof held)[]).every((m) => held[m] === mods.has(m));
}

export function isBareKeybinding(combo: string): boolean {
  const { mods } = parseChord(combo);
  return !mods.has("ctrl") && !mods.has("alt") && !mods.has("meta");
}

const MAC_CAP: Record<string, string> = { ctrl: "⌃", alt: "⌥", shift: "⇧", meta: "⌘" };
const PC_CAP: Record<string, string> = { ctrl: "Ctrl", alt: "Alt", shift: "Shift", meta: "Win" };
const MOD_ORDER = ["ctrl", "alt", "shift", "meta"] as const;

export function formatKeybindingCaps(
  combo: string,
  platform: ChordPlatform = hostChordPlatform(),
): string[] {
  const { mods, keys } = parseChord(combo);
  const names = platform === "mac" ? MAC_CAP : PC_CAP;
  const formatKey = (token: string) => {
    if (token === "space") return "Space";
    if (token.length === 1) return token.toUpperCase();
    return token[0].toUpperCase() + token.slice(1);
  };
  return [...MOD_ORDER.filter((m) => mods.has(m)).map((m) => names[m]), ...keys.map(formatKey)];
}

interface KeybindingsState {
  overrides: Record<string, string>;
  loaded: boolean;
  loading: boolean;
  error: string | null;
  hydrate: () => Promise<void>;
  setOverride: (action: string, combo: string) => Promise<void>;
  resetOverride: (action: string) => Promise<void>;
  resetAll: () => Promise<void>;
}

async function persistOverrides(overrides: Record<string, string>): Promise<Record<string, string>> {
  const res = await fetch("/api/settings/keybindings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ overrides }),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  const data = (await res.json()) as { overrides?: Record<string, string> };
  return data.overrides ?? overrides;
}

export const useKeybindingsStore = create<KeybindingsState>((set, get) => ({
  overrides: {},
  loaded: false,
  loading: false,
  error: null,
  hydrate: async () => {
    if (get().loading) return;
    set({ loading: true, error: null });
    try {
      const res = await fetch("/api/settings/keybindings", {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as { overrides?: Record<string, string> };
      const overrides =
        data && typeof data.overrides === "object" && data.overrides !== null
          ? data.overrides
          : {};
      set({ overrides, loaded: true, loading: false, error: null });
    } catch (err) {
      set({
        loaded: true,
        loading: false,
        error: err instanceof Error ? err.message : "Failed to load keybindings",
      });
    }
  },
  setOverride: async (action, combo) => {
    const next = { ...get().overrides, [action]: combo.trim().toLowerCase() };
    const prev = get().overrides;
    set({ overrides: next, error: null });
    try {
      const saved = await persistOverrides(next);
      set({ overrides: saved, error: null });
    } catch (err) {
      set({
        overrides: prev,
        error: err instanceof Error ? err.message : "Failed to save keybinding",
      });
    }
  },
  resetOverride: async (action) => {
    const next = { ...get().overrides };
    delete next[action];
    const prev = get().overrides;
    set({ overrides: next, error: null });
    try {
      const saved = await persistOverrides(next);
      set({ overrides: saved, error: null });
    } catch (err) {
      set({
        overrides: prev,
        error: err instanceof Error ? err.message : "Failed to reset keybinding",
      });
    }
  },
  resetAll: async () => {
    const prev = get().overrides;
    set({ overrides: {}, error: null });
    try {
      const saved = await persistOverrides({});
      set({ overrides: saved, error: null });
    } catch (err) {
      set({
        overrides: prev,
        error: err instanceof Error ? err.message : "Failed to reset keybindings",
      });
    }
  },
}));
