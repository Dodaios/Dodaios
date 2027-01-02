import { Wifi } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { NoticeItem } from "./chatNotice";

/** One quiet line where the connection dropped: it shines while the agent waits, then says how the wait ended. */
export function NetworkResumeLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const waiting = item.kind === "network_waiting";
  return (
    <div role="status" data-testid={waiting ? "network-waiting-notice" : "network-resumed-notice"}
      className="flex min-w-0 items-start gap-2 text-[15px] leading-[21px] text-muted-foreground">
      <Wifi aria-hidden className="mt-[2.5px] size-4 shrink-0" />
      <span className={cn("min-w-0", waiting && !item.pausedEarlier && "live-tool-shine")}>
        {t(item.pausedEarlier ? "thread_turn.network_paused" : `thread_turn.${item.kind}`)}
      </span>
    </div>
  );
}
