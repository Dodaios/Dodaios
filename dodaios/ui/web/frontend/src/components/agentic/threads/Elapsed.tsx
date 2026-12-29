import { useEffect, useRef } from "react";
import { traceDuration } from "@/components/agentchat/traceEntries";

/** Whole seconds: the clock ticks once a second. */
const reading = (since: number) => {
  const ms = Math.max(0, Date.now() - since);
  return ms < 10_000 ? `${Math.floor(ms / 1000)}s` : traceDuration(ms);
};

/**
 * The running turn's clock. It writes its own text once a second, so the
 * timeline never re-renders to tick.
 */
export function Elapsed({ since }: { since: number }) {
  const ref = useRef<HTMLSpanElement | null>(null);
  useEffect(() => {
    const tick = () => { if (ref.current) ref.current.textContent = reading(since); };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [since]);
  return <span ref={ref} className="tabular-nums">{reading(since)}</span>;
}
