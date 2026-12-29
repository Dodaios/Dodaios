import { ArchiveRestore, ChevronDown, ChevronRight } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { ThreadFlagMark } from "./ThreadFlags";
import { REVIEW_ROW, type useSidebarReview } from "./ReviewLocation";
import { FOCUS_RING, ROW, TITLE_INSET, ThreadSpinner } from "./threadTreeParts";
import { shortAge, threadTitle } from "./threadModel";

/** A project's archived threads, folded under their count; each can be opened or brought back. */
export function ArchivedThreads({ projectId, threads, open, onToggle, selectedId, reviewedId, review, menuId, busyId, onOpen, onRestore, onMenu }: {
  projectId: string;
  threads: readonly AgentChatSession[];
  open: boolean;
  onToggle: () => void;
  selectedId: string | null;
  reviewedId: string | null;
  review: ReturnType<typeof useSidebarReview>;
  /** The thread whose menu is open. */
  menuId: string | null;
  busyId: string | null;
  onOpen: (sessionId: string) => void;
  onRestore: (sessionId: string) => void;
  onMenu: (sessionId: string, anchor: HTMLElement) => void;
}) {
  const t = useT();
  if (threads.length === 0) return null;
  return <>
    <button type="button" aria-expanded={open} data-testid={`thread-archived-${projectId}`} onClick={onToggle}
      className={cn("flex min-h-[30px] items-center gap-1 rounded-md pl-[30px] text-left text-sm text-muted-foreground hover:text-foreground", FOCUS_RING)}>
      {open ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
      {fill(t("ide_threads.archived_count"), { count: threads.length })}
    </button>
    {open && threads.map((session) => {
      const selected = session.session_id === selectedId;
      const reviewing = reviewedId === session.session_id;
      const menuOpen = menuId === session.session_id;
      return <div key={session.session_id} data-testid={`thread-archived-row-${session.session_id}`}
        ref={reviewing ? review.reveal : undefined} data-review-current={reviewing ? review.focus?.id : undefined}
        className={cn("group/thread relative flex min-h-[30px] items-center rounded-lg transition-colors hover:bg-muted", (selected || menuOpen) && "bg-muted", reviewing && REVIEW_ROW)}
        onContextMenu={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onMenu(session.session_id, event.currentTarget);
        }}>
        <button type="button" aria-current={reviewing ? "true" : selected ? "page" : undefined}
          onClick={() => onOpen(session.session_id)} title={threadTitle(session)}
          className={cn(ROW, "flex-1 text-muted-foreground", TITLE_INSET, FOCUS_RING)}>
          <span className="min-w-0 flex-1 truncate">{threadTitle(session)}</span>
          <ThreadFlagMark sessionId={session.session_id} />
          {busyId === session.session_id
            ? <ThreadSpinner />
            : <span className="shrink-0 text-micro tabular-nums transition-opacity group-hover/thread:opacity-0 [@media(hover:none)]:opacity-0">{shortAge(session.updated_ms)}</span>}
        </button>
        <div className={cn(
          "absolute inset-y-0 right-0 flex items-center rounded-r-md bg-gradient-to-l from-muted from-60% to-transparent pl-5 pr-1 transition-opacity",
          menuOpen ? "opacity-100" : "pointer-events-none opacity-0 group-hover/thread:pointer-events-auto group-hover/thread:opacity-100 group-focus-within/thread:pointer-events-auto group-focus-within/thread:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100",
        )}>
          <button type="button" aria-label={fill(t("ide_threads.restore_named"), { target: threadTitle(session) })} title={t("ide_threads.restore")}
            onClick={() => onRestore(session.session_id)}
            className="rounded p-1 text-muted-foreground hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <ArchiveRestore className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>;
    })}
  </>;
}
