/**
 * "How it pays" in the New-agent dialog: subscription, API key or local, as
 * one radio group. Arrow keys move the choice (one tab stop, the WAI-ARIA
 * radio pattern).
 */
import { useId, useRef, type KeyboardEvent } from "react";
import { useT } from "@/i18n";
import type { AccessOption } from "./seatChoice";
import "../calmSheet.css";

export function AccessChoice({ options, value, hint, warn = false, disabled, onChange }: {
  options: AccessOption[];
  /** The picked kind; "" when no access can be picked. */
  value: string;
  /** The sentence under the group that explains the picked access. */
  hint: string;
  /** The picked access bills every use: the hint reads as a warning. */
  warn?: boolean;
  disabled: boolean;
  onChange: (kind: string) => void;
}) {
  const t = useT();
  const id = useId();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const focusKind = options.some((option) => option.kind === value) ? value : options[0]?.kind ?? "";

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, kind: string) {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step || options.length < 2) return;
    event.preventDefault();
    const index = options.findIndex((option) => option.kind === kind);
    const next = options[(index + step + options.length) % options.length];
    onChange(next.kind);
    buttons.current[options.indexOf(next)]?.focus();
  }

  return (
    <div className="flex flex-col gap-2">
      <span className="cs-label" id={`${id}-label`}>{t("society.create_agent.access_label")}</span>
      <div
        className="cs-tabs"
        data-fill="true"
        role="radiogroup"
        aria-labelledby={`${id}-label`}
        aria-describedby={hint ? `${id}-hint` : undefined}
        data-testid="create-agent-access"
      >
        {options.map((entry, index) => {
          const checked = entry.kind === value;
          return (
            <button
              key={entry.kind}
              ref={(node) => { buttons.current[index] = node; }}
              type="button"
              role="radio"
              aria-checked={checked}
              tabIndex={entry.kind === focusKind ? 0 : -1}
              disabled={disabled}
              onClick={() => onChange(entry.kind)}
              onKeyDown={(event) => onKeyDown(event, entry.kind)}
              className="cs-tab"
            >
              {t(`society.create.kind_${entry.kind}`)}
            </button>
          );
        })}
      </div>
      {hint ? (
        <p id={`${id}-hint`} className="cs-hint" data-tone={warn ? "warn" : undefined}
          data-testid={warn ? "create-agent-access-cost" : undefined}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}
