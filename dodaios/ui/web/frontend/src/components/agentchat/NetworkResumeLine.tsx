import { useEffect, useState } from "react";
import { LoaderCircle, Wifi, WifiOff } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { NoticeItem } from "./chatNotice";

function ProbeStatus({ probe }: { probe: NonNullable<NoticeItem["probe"]> }) {
  const t = useT();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!probe.deadline) return;
    setNow(Date.now());
    const timer = window.setInterval(() => {
      const current = Date.now();
      setNow(current);
      if (current >= probe.deadline) window.clearInterval(timer);
    }, 250);
    return () => window.clearInterval(timer);
  }, [probe.deadline]);
  const seconds = Math.max(0, Math.ceil((probe.deadline - now) / 1000));
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground tabular-nums">
      <span>{fill(t("thread_turn.network_attempt"), { count: probe.number })}</span>
      <span aria-hidden>·</span>
      <span role="timer" aria-live="off">
        {seconds ? fill(t("thread_turn.network_next"), { seconds }) : t("thread_turn.network_checking")}
      </span>
    </div>
  );
}

export function NetworkResumeLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const waiting = item.kind === "network_waiting";
  if (waiting && item.probe) {
    return (
      <div data-testid="network-waiting-notice" className="mx-auto flex w-fit max-w-full items-center gap-3 rounded-xl border border-border bg-secondary/40 px-3 py-2">
        <span className="relative grid size-8 shrink-0 place-items-center text-warning" aria-hidden>
          <LoaderCircle className="absolute size-8 opacity-60 motion-safe:animate-spin" />
          <WifiOff className="size-3.5" />
        </span>
        <div className="min-w-0 space-y-1">
          <div role="status" className="text-xs font-medium text-foreground">{t("thread_turn.network_active")}</div>
          <ProbeStatus probe={item.probe} />
        </div>
      </div>
    );
  }
  return (
    <div role="status" data-testid={waiting ? "network-waiting-notice" : "network-resumed-notice"}
      className="mx-auto flex w-fit max-w-full items-center gap-2 rounded-xl border border-border bg-secondary/40 px-3 py-1 text-xs text-muted-foreground">
      {waiting ? <WifiOff aria-hidden className="size-3.5 shrink-0 text-warning" />
        : <Wifi aria-hidden className="size-3.5 shrink-0 text-accent" />}
      <span>{item.pausedEarlier ? t("thread_turn.network_paused") : t(`thread_turn.${item.kind}`)}</span>
    </div>
  );
}
