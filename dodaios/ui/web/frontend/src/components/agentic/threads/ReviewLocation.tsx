import { useCallback, useState } from "react";
import { useEventStore } from "@/store/events";
import { useReviewFocus, type ReviewFocus } from "@/store/reviewFocus";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { AgentMark } from "../AgentMark";
import { openCodingThread } from "./openCodingThread";
import { ROW } from "./threadTreeParts";

export const REVIEW_ROW = "bg-primary/[0.12] text-foreground-strong shadow-[inset_3px_0_0_hsl(var(--primary))] rtl:shadow-[inset_-3px_0_0_hsl(var(--primary))]";

/** Reveal the exact row once per selection. Polls must not keep pulling the list back. */
export function useSidebarReview() {
  const active = useEventStore((s) => s.activeSection === "code-review");
  const focus = useReviewFocus((s) => active ? s.current : null);
  const [folded, fold] = useState<ReviewFocus | null>(null);
  const reveal = useCallback((row: HTMLDivElement | null) => {
    if (row && focus) row.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [focus]);
  return { focus, reveal, folded: focus === folded, hide: () => fold(focus) };
}

/** A terminal, team member or filtered-out session can have no individual row in this list. */
export function ReviewLocation({ focus, reveal }: {
  focus: ReviewFocus; reveal: (row: HTMLDivElement | null) => void;
}) {
  const t = useT();
  const title = focus.title || focus.label || t("ide_threads.new_thread");
  const content = <>
    <AgentMark agent={focus.agent} label={focus.label} variant="plain" size="sm"/>
    <span className="min-w-0 flex-1 truncate">{title}</span>
  </>;
  return <div ref={reveal} data-review-current={focus.id} className={cn("my-1 rounded-lg", REVIEW_ROW)}>
    {focus.thread ? <button type="button" className={ROW} aria-current="true" title={title}
      onClick={() => openCodingThread(focus.thread!)}>{content}</button> :
      <span className={ROW} aria-current="true" title={title}>{content}</span>}
  </div>;
}
