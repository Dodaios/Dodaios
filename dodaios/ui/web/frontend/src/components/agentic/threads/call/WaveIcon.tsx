import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import "./threadCall.css";

const BARS = [[1.5, 3], [5, 7], [8.5, 15], [12, 7], [15.5, 3]] as const;

/** Five sound bars: the voice button, and the mark of what an agent said aloud. */
export function WaveIcon({ className }: { className?: string }) {
  return <svg aria-hidden viewBox="0 0 17 17" className={cn("call-wave", className)}>
    {BARS.map(([x, h], i) => <rect key={x} x={x - 0.75} y={8.5 - h / 2} width={1.5} height={h} rx={0.75} fill="currentColor" style={{ "--i": i } as React.CSSProperties} />)}
  </svg>;
}

/** Stands in the margin beside what the agent said aloud; what it only wrote has none. */
export function SpokenMark() {
  const label = useT()("ide_threads.voice.call.spoken");
  return <span role="img" aria-label={label} title={label} data-testid="thread-spoken" className="absolute -left-[18px] top-[4px] text-muted-foreground">
    <WaveIcon className="h-3 w-3" />
  </span>;
}
