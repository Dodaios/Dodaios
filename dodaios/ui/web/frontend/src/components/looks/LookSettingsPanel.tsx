/**
 * Host-rendered controls for a look's optional declarative `settings`
 * (`docs/looks.md`). The look itself never renders interactive chrome or
 * touches storage; Dodaios renders these controls, persists the user's values
 * and forwards them to the sandboxed frame via `look:settings`.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw, SlidersHorizontal, X } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { useT, useUiLanguage } from "@/i18n";
import type { Look, LookSetting, LookSettingOption } from "@/lib/looksApi";
import { cn } from "@/lib/utils";
import { useLookSettings, useLooksStore } from "@/store/looks";

function localizedText(
  fallback: string,
  map: Record<string, string> | undefined,
  locale: string,
): string {
  if (!map) return fallback;
  const lower = locale.toLowerCase();
  if (map[lower]) return map[lower];
  const base = lower.split("-")[0];
  if (base && map[base]) return map[base];
  return fallback;
}

interface SettingGroup {
  name: string;
  items: LookSetting[];
}

function groupSettings(settings: LookSetting[], locale: string): SettingGroup[] {
  const order: string[] = [];
  const buckets = new Map<string, LookSetting[]>();
  for (const item of settings) {
    const label = item.group
      ? localizedText(item.group, item.groups, locale)
      : "";
    if (!buckets.has(label)) {
      order.push(label);
      buckets.set(label, []);
    }
    buckets.get(label)!.push(item);
  }
  return order.map((name) => ({ name, items: buckets.get(name)! }));
}

function optionLabel(opt: LookSettingOption, locale: string): string {
  return localizedText(opt.label, opt.labels, locale);
}

export function LookSettingsPanel({
  look,
  compact = false,
  onResetPlacement,
  canResetPlacement = false,
  className,
}: {
  look: Look;
  compact?: boolean;
  onResetPlacement?: () => void;
  canResetPlacement?: boolean;
  className?: string;
}) {
  const t = useT();
  const locale = useUiLanguage();
  const setLookSetting = useLooksStore((s) => s.setLookSetting);
  const resetLookSettings = useLooksStore((s) => s.resetLookSettings);
  const { values, customized } = useLookSettings(look);
  const settings = look.settings ?? [];
  const groups = useMemo(() => groupSettings(settings, locale), [settings, locale]);

  if (settings.length === 0 && !canResetPlacement) return null;

  return (
    <div
      data-testid="look-settings-panel"
      className={cn(
        "flex flex-col gap-3 rounded-lg border border-border bg-card/95 p-3 text-card-foreground",
        compact && "max-h-[360px] overflow-y-auto",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-xs font-semibold text-foreground">{look.name}</span>
        <div className="flex items-center gap-1.5">
          {canResetPlacement && onResetPlacement && (
            <button
              type="button"
              data-testid="look-reset-placement"
              onClick={onResetPlacement}
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              {t("settings_view.look.reset_placement")}
            </button>
          )}
          {customized && (
            <button
              type="button"
              data-testid="look-reset-defaults"
              onClick={() => resetLookSettings(look.id)}
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              {t("settings_view.look.reset_defaults")}
            </button>
          )}
        </div>
      </div>

      {groups.map((group) => (
        <div key={group.name || "_default"} className="flex flex-col gap-2">
          {group.name && (
            <div className="border-b border-border/60 pb-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {group.name}
            </div>
          )}
          {group.items.map((spec) => {
            const label = localizedText(spec.label, spec.labels, locale);
            const current = values[spec.key] ?? spec.default;
            const inputId = `look-setting-${look.id}-${spec.key}`;

            if (spec.type === "range") {
              const num = typeof current === "number" ? current : Number(spec.default);
              const step = spec.step ?? 0.01;
              return (
                <div key={spec.key} className="flex flex-col gap-1">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <label htmlFor={inputId} className="truncate text-foreground">
                      {label}
                    </label>
                    <span className="tabular-nums text-muted-foreground">
                      {Number.isInteger(step) ? Math.round(num) : num.toFixed(2)}
                    </span>
                  </div>
                  <input
                    id={inputId}
                    type="range"
                    data-testid={`look-setting-${spec.key}`}
                    min={spec.min}
                    max={spec.max}
                    step={step}
                    value={num}
                    onChange={(event) => {
                      const next = Number(event.currentTarget.value);
                      if (Number.isFinite(next)) setLookSetting(look.id, spec.key, next);
                    }}
                    className="h-1.5 w-full cursor-pointer accent-primary"
                  />
                </div>
              );
            }

            if (spec.type === "color") {
              const hex = typeof current === "string" ? current : String(spec.default);
              return (
                <div key={spec.key} className="flex items-center justify-between gap-2 text-xs">
                  <label htmlFor={inputId} className="truncate text-foreground">
                    {label}
                  </label>
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-[11px] text-muted-foreground">{hex}</span>
                    <input
                      id={inputId}
                      type="color"
                      data-testid={`look-setting-${spec.key}`}
                      value={hex}
                      onChange={(event) =>
                        setLookSetting(look.id, spec.key, event.currentTarget.value.toLowerCase())
                      }
                      className="h-6 w-8 cursor-pointer rounded border border-border bg-transparent p-0.5"
                    />
                  </div>
                </div>
              );
            }

            if (spec.type === "boolean") {
              const checked = Boolean(current);
              return (
                <label
                  key={spec.key}
                  htmlFor={inputId}
                  className="flex cursor-pointer items-center justify-between gap-2 text-xs"
                >
                  <span className="truncate text-foreground">{label}</span>
                  <input
                    id={inputId}
                    type="checkbox"
                    data-testid={`look-setting-${spec.key}`}
                    checked={checked}
                    onChange={(event) =>
                      setLookSetting(look.id, spec.key, event.currentTarget.checked)
                    }
                    className="h-4 w-4 cursor-pointer accent-primary"
                  />
                </label>
              );
            }

            const selected = typeof current === "string" ? current : String(spec.default);
            const selectOptions = (spec.options ?? []).map((opt) => ({
              value: opt.value,
              label: optionLabel(opt, locale),
            }));
            return (
              <div key={spec.key} className="flex items-center justify-between gap-2 text-xs">
                <label htmlFor={inputId} className="truncate text-foreground">
                  {label}
                </label>
                <BrandedSelect
                  id={inputId}
                  testId={`look-setting-${spec.key}`}
                  ariaLabel={label}
                  value={selected}
                  options={selectOptions}
                  onValueChange={(next) => setLookSetting(look.id, spec.key, next)}
                  className="max-w-[58%] text-xs"
                />
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

/**
 * Compact gear button + popover for customizing the active look right beside it.
 * Used by both `VoiceBubble` and `MovableLookStage`.
 */
export function LookSettingsPopover({
  look,
  buttonClassName,
  panelClassName,
  onResetPlacement,
  canResetPlacement = false,
}: {
  look: Look;
  buttonClassName?: string;
  panelClassName?: string;
  onResetPlacement?: () => void;
  canResetPlacement?: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest('[role="listbox"], [data-radix-popper-content-wrapper]')) return;
      if (rootRef.current && !rootRef.current.contains(target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if ((look.settings ?? []).length === 0) return null;

  return (
    <div ref={rootRef} className="relative" data-no-drag>
      <button
        type="button"
        data-no-drag
        data-testid="look-settings-toggle"
        aria-expanded={open}
        title={t("settings_view.look.customize")}
        aria-label={t("settings_view.look.customize")}
        onClick={() => setOpen((prev) => !prev)}
        className={buttonClassName}
      >
        {open ? (
          <X className="h-4 w-4" aria-hidden="true" />
        ) : (
          <SlidersHorizontal className="h-4 w-4" aria-hidden="true" />
        )}
      </button>
      {open && (
        <div
          data-no-drag
          className={cn(
            "pointer-events-auto absolute z-50 w-72 shadow-xl backdrop-blur-md",
            panelClassName ?? "bottom-full right-0 mb-2",
          )}
        >
          <LookSettingsPanel
            look={look}
            compact
            onResetPlacement={onResetPlacement}
            canResetPlacement={canResetPlacement}
          />
        </div>
      )}
    </div>
  );
}
