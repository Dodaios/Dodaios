import { useEffect, useState } from "react";
import { ChevronRight, Clock3, Info } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useT, useUiLanguage } from "@/i18n";
import { cn } from "@/lib/utils";

const units = [1440, 60, 1] as const;
const presets = [1, 5, 15, 30, 60, 1440];
type Parts = Record<(typeof units)[number], string>;
const key = (name: string) => "thread_overview." + name;

export function intervalParts(minutes: number): Parts {
  return {
    1440: String(Math.floor(minutes / 1440)),
    60: String(Math.floor(minutes / 60) % 24),
    1: String(minutes % 60),
  };
}

export function intervalMinutes(parts: Parts): number {
  if (units.some(unit => !/^[0-9]*$/.test(parts[unit]))) return 0;
  const total = units.reduce((sum, unit) => sum + Number(parts[unit]) * unit, 0);
  return total <= 366 * 1440 ? total : 0;
}

export function intervalLabel(minutes: number, t: ReturnType<typeof useT>) {
  const parts = intervalParts(minutes);
  return units.filter(unit => Number(parts[unit]) > 0)
    .map(unit => parts[unit] + " " + t(key("unit_" + unit))).join(" ");
}

export function LoopInterval({ parts, onChange, paused }: {
  parts: Parts; onChange: (value: Parts) => void; paused: boolean;
}) {
  const t = useT();
  const [now, setNow] = useState(Date.now);
  const minutes = intervalMinutes(parts);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 10000);
    return () => window.clearInterval(timer);
  }, []);
  const next = new Date(now + minutes * 60000);
  const locale = useUiLanguage();
  return <>
    <fieldset className="min-w-0 space-y-2">
      <legend className="flex w-full items-center justify-between gap-1 font-medium">
        {t(key("interval"))}
        <span className="truncate tabular-nums text-accent">{intervalLabel(minutes, t)}</span>
      </legend>
      <div className="grid grid-cols-3 gap-1.5">
        {presets.map(value => <Button type="button" variant="secondary" size="sm" key={value}
          aria-pressed={minutes === value} data-testid={"loop-preset-" + value}
          className={cn("min-w-0 px-1 tabular-nums", minutes === value &&
            "bg-accent/15 text-accent ring-1 ring-inset ring-accent/50 hover:bg-accent/20")}
          onClick={() => onChange(intervalParts(value))}>{intervalLabel(value, t)}</Button>)}
      </div>
      <div className="grid grid-cols-3 gap-1.5">
        {units.map(unit => <label key={unit} className="flex min-w-0 flex-col gap-1 text-center text-muted-foreground">
          <span>{t(key("name_" + unit))}</span>
          <Input type="number" inputMode="numeric" min={0} step={1} max={Math.floor(527040 / unit)}
            value={parts[unit]} placeholder="0" data-testid={"loop-part-" + unit}
            className="h-8 px-1 text-center tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none"
            onFocus={event => event.currentTarget.select()}
            onChange={event => onChange({ ...parts, [unit]: event.target.value })} />
        </label>)}
      </div>
    </fieldset>
    <div aria-live="polite" className="flex items-center gap-1.5 text-foreground-secondary">
      {!minutes ? <span className="text-destructive">{t(key("range"))}</span> : <>
        <Clock3 aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        {paused ? t(key("stay_paused")) : <span className="flex flex-1 flex-wrap justify-between gap-x-1">
          {t(key("next"))}
          <time className="tabular-nums" dateTime={next.toISOString()}>
            {next.toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
          </time>
        </span>}
      </>}
    </div>
    <details className="group text-muted-foreground">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 hover:text-foreground">
        <Info aria-hidden className="size-4 shrink-0" />
        {t(key("cost"))}
        <ChevronRight aria-hidden className="ml-auto size-4 group-open:rotate-90" />
      </summary>
      <p className="pt-1.5 leading-relaxed">{t(key("hint"))}</p>
    </details>
  </>;
}
