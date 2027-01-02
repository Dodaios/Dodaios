import type { ReactNode } from "react";
import { Combobox, type ComboboxGroup } from "@/components/ui/combobox";
import { cn } from "@/lib/utils";

/** One pick on the IDE composer's bottom row — a pill-sized Combobox. */
export function ComposerPick({
  testId,
  ariaLabel,
  value,
  groups,
  onChange,
  fallbackLabel,
  searchPlaceholder,
  icon,
  disabled,
  title,
  className,
}: {
  testId: string;
  ariaLabel: string;
  value: string;
  groups: ComboboxGroup[];
  onChange: (value: string) => void;
  fallbackLabel?: string;
  searchPlaceholder?: string;
  icon?: ReactNode;
  disabled?: boolean;
  title?: string;
  className?: string;
}) {
  // The Combobox draws the selected option's own icon; the leading glyph here
  // is the column's, shown when the option has none (model, effort, permission).
  const selectedHasIcon = groups.some((g) => g.options.some((o) => o.value === value && o.icon));
  return (
    <span className={cn("inline-flex min-w-0 items-center", className)} title={title}>
      {icon && !selectedHasIcon && (
        <span className="-mr-6 ml-2 shrink-0 text-muted-foreground" aria-hidden>
          {icon}
        </span>
      )}
      <Combobox
        value={value}
        groups={groups}
        onChange={onChange}
        ariaLabel={ariaLabel}
        fallbackLabel={fallbackLabel}
        searchPlaceholder={searchPlaceholder}
        disabled={disabled}
        testId={testId}
        triggerHint={false}
        className={cn(
          "h-7 w-auto max-w-[200px] gap-1.5 rounded-lg border-transparent bg-transparent py-0 pr-1.5 text-xs font-medium text-foreground shadow-none",
          "hover:border-transparent hover:bg-secondary focus-visible:ring-1",
          icon && !selectedHasIcon ? "pl-7" : "pl-1.5",
        )}
      />
    </span>
  );
}
