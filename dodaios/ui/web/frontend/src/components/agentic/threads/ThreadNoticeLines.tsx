import { ArrowLeftRight } from "lucide-react";
import { contextHandoverText } from "@/components/agentchat/contextHandover";
import { MODEL_FALLBACK_EXHAUSTED_KIND, modelFallbackText } from "@/components/agentchat/modelFallback";
import type { NoticeItem } from "@/components/agentchat/reduce";
import { useRunLocale } from "@/components/runs/format";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

/** The thread moved to another model at a limit, or every model is limited: one quiet line. */
export function ModelFallbackLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const locale = useRunLocale();
  const stopped = item.kind === MODEL_FALLBACK_EXHAUSTED_KIND;
  return (
    <p
      data-testid="model-fallback-notice"
      role={stopped ? "alert" : "note"}
      className={cn("text-center text-xs", stopped ? "text-destructive" : "text-muted-foreground")}
    >
      {modelFallbackText(item, t, locale)}
    </p>
  );
}

/** Where the thread handed its conversation context over to another agent/model or fresh session. */
export function ContextHandoverLine({ item }: { item: NoticeItem }) {
  const t = useT();
  const locale = useRunLocale();
  return (
    <div data-testid="context-handover-notice" role="note" className="flex items-center gap-3 py-1 text-xs text-muted-foreground">
      <span aria-hidden className="h-px flex-1 bg-border/80" />
      <span className="inline-flex max-w-[85%] items-center gap-1.5 rounded-full border border-border bg-secondary/40 px-3 py-1 text-center text-xs text-muted-foreground">
        <ArrowLeftRight aria-hidden className="h-3 w-3 shrink-0 text-accent" />
        <span className="truncate">{contextHandoverText(item, t, locale)}</span>
      </span>
      <span aria-hidden className="h-px flex-1 bg-border/80" />
    </div>
  );
}

/** Where `/clear` started the conversation over: the agent knows nothing from before this line. */
export function ClearedLine() {
  const t = useT();
  return <p role="note" data-testid="thread-cleared" className="text-center text-xs text-muted-foreground">{t("thread_turn.cleared")}</p>;
}
