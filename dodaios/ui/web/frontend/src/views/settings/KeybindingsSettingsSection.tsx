/**
 * Settings section for viewing and remapping global UI keybindings persisted in
 * `jarvis.toml` under `[ui.keybindings]` via `/api/settings/keybindings`.
 */
import { useEffect, useState } from "react";
import { RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import {
  KEYBINDING_DEFINITIONS,
  effectiveKeybinding,
  formatKeybindingCaps,
  keyEventToCombo,
  useKeybindingsStore,
  type UiKeybindingAction,
} from "@/store/keybindings";

export function KeybindingsSettingsSection() {
  const t = useT();
  const overrides = useKeybindingsStore((s) => s.overrides);
  const loaded = useKeybindingsStore((s) => s.loaded);
  const error = useKeybindingsStore((s) => s.error);
  const hydrate = useKeybindingsStore((s) => s.hydrate);
  const setOverride = useKeybindingsStore((s) => s.setOverride);
  const resetOverride = useKeybindingsStore((s) => s.resetOverride);
  const resetAll = useKeybindingsStore((s) => s.resetAll);

  const [recording, setRecording] = useState<UiKeybindingAction | null>(null);

  useEffect(() => {
    if (!loaded) {
      void hydrate();
    }
  }, [loaded, hydrate]);

  useEffect(() => {
    if (!recording) return;
    const onKeyDown = (event: KeyboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") {
        setRecording(null);
        return;
      }
      const combo = keyEventToCombo(event);
      if (!combo) return;
      const target = recording;
      setRecording(null);
      void setOverride(target, combo);
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [recording, setOverride]);

  const hasOverrides = Object.keys(overrides).length > 0;

  return (
    <section
      data-testid="keybindings-settings-section"
      data-keybind-recording={recording ? "true" : undefined}
      className="rounded-xl border border-border bg-card"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
        <div>
          <h2 className="text-sm font-semibold text-foreground">
            {t("keybindings_settings.title")}
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {t("keybindings_settings.description")}
          </p>
        </div>
        {hasOverrides && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            data-testid="keybindings-reset-all"
            onClick={() => void resetAll()}
          >
            <RotateCcw className="mr-1.5 h-3.5 w-3.5" aria-hidden />
            {t("keybindings_settings.reset_all")}
          </Button>
        )}
      </header>

      {error && (
        <p className="px-5 pt-3 text-xs text-destructive" role="alert">
          {error}
        </p>
      )}

      <ul className="divide-y divide-border">
        {KEYBINDING_DEFINITIONS.map((def) => {
          const isRecording = recording === def.id;
          const isCustom = Boolean(overrides[def.id]);
          const combo = effectiveKeybinding(def.id, overrides);
          const caps = formatKeybindingCaps(combo);

          return (
            <li
              key={def.id}
              data-testid={`keybinding-row-${def.id}`}
              className="flex flex-wrap items-center justify-between gap-3 px-5 py-3"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-foreground">
                    {t(def.labelKey)}
                  </span>
                  {isCustom && (
                    <span className="rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">
                      {t("keybindings_settings.custom_badge")}
                    </span>
                  )}
                </div>
                <p className="text-xs text-muted-foreground">{t(def.descriptionKey)}</p>
              </div>

              <div className="flex items-center gap-2">
                {isRecording ? (
                  <span
                    data-testid={`keybinding-listening-${def.id}`}
                    className="rounded-md border border-accent bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent"
                  >
                    {t("keybindings_settings.press_keys")}
                  </span>
                ) : (
                  <span
                    data-testid={`keybinding-combo-${def.id}`}
                    className="inline-flex items-center gap-1"
                  >
                    {caps.map((cap, idx) => (
                      <kbd
                        key={`${cap}-${idx}`}
                        className="inline-flex h-6 min-w-6 items-center justify-center rounded border border-border bg-secondary px-1.5 font-sans text-xs font-medium text-foreground"
                      >
                        {cap}
                      </kbd>
                    ))}
                  </span>
                )}

                <Button
                  type="button"
                  size="sm"
                  variant={isRecording ? "secondary" : "outline"}
                  data-testid={`keybinding-record-${def.id}`}
                  onClick={() => setRecording(isRecording ? null : def.id)}
                >
                  {isRecording
                    ? t("keybindings_settings.cancel")
                    : t("keybindings_settings.record")}
                </Button>

                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={!isCustom}
                  data-testid={`keybinding-reset-${def.id}`}
                  onClick={() => void resetOverride(def.id)}
                >
                  {t("keybindings_settings.reset")}
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
