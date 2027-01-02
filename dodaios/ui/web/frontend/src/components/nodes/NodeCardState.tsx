/** What a node's card says about itself besides its date. */
import { Loader2 } from "lucide-react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { cardIsWorking } from "./NodeCardMenu";
import type { NodeCard } from "./nodeModel";

/** Being built, failed, unfinished or kept current; nothing for a plain finished node. */
export function NodeCardState({ card }: { card: NodeCard }) {
  const t = useT();
  if (cardIsWorking(card)) {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5" data-testid="node-card-state" data-state="building">
        <Loader2 className="h-3 w-3 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />
        <span className="truncate">{t("nodes.card.building")}</span>
      </span>
    );
  }
  if (card.status === "error") {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5" data-testid="node-card-state" data-state="error">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-destructive" aria-hidden />
        <span className="truncate">{t("nodes.card.failed")}</span>
      </span>
    );
  }
  if (card.unfinished) {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5" data-testid="node-card-state" data-state="unfinished">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-warning" aria-hidden />
        <span className="truncate">{t("nodes.card.unfinished")}</span>
      </span>
    );
  }
  if (!card.kept_current) return null;
  return (
    <span
      className="inline-flex min-w-0 items-center gap-1.5"
      data-testid="node-card-state"
      data-state={card.refreshing ? "kept" : "paused"}
    >
      <span
        className={cn("h-1.5 w-1.5 shrink-0 rounded-full", card.refreshing ? "bg-success" : "bg-foreground-faint")}
        aria-hidden
      />
      <span className="truncate">{t(card.refreshing ? "nodes.card.kept_current" : "nodes.card.paused")}</span>
    </span>
  );
}
