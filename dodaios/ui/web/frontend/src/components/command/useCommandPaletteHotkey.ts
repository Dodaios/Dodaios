import { useEffect } from "react";

import { isTextEntryTarget } from "@/lib/shortcutOverlayTrigger";
import {
  effectiveKeybinding,
  eventMatchesKeybinding,
  isBareKeybinding,
  useKeybindingsStore,
} from "@/store/keybindings";
import { useCommandPaletteStore } from "@/components/command/commandPaletteStore";

/**
 * The always-on half of the command palette: persisted keys plus the global
 * listener. The palette UI itself stays lazy and mounts when this opens it.
 */
export function useCommandPaletteHotkey(): void {
  const overrides = useKeybindingsStore((s) => s.overrides);
  const hydrate = useKeybindingsStore((s) => s.hydrate);
  const loaded = useKeybindingsStore((s) => s.loaded);
  const toggle = useCommandPaletteStore((s) => s.toggle);

  useEffect(() => {
    if (!loaded) {
      void hydrate();
    }
  }, [loaded, hydrate]);

  const paletteCombo = effectiveKeybinding("command_palette", overrides);
  useEffect(() => {
    if (!paletteCombo) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.repeat) return;
      if (document.querySelector('[data-keybind-recording="true"]')) return;
      if (!eventMatchesKeybinding(event, paletteCombo)) return;
      if (isBareKeybinding(paletteCombo) && isTextEntryTarget(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
      toggle();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [paletteCombo, toggle]);
}
