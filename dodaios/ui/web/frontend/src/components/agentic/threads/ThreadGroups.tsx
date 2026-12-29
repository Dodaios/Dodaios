import { useRef, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight, MoreHorizontal, SquarePen } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { THREAD_GROUP_NAME_MAX, type ThreadGroup } from "@/lib/threadGroupsApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { orderAfterMove } from "../projectOrder";
import { SidebarRename } from "./SidebarRename";
import { ThreadGroupMenu } from "./ThreadGroupMenu";
import { ThreadGroupIcon } from "./threadGroupIcons";
import { THREAD_GROUP_DRAG_MIME, foldedRows, groupState, type GroupRows } from "./threadGroupModel";
import { THREAD_DRAG_MIME, asksPerson, type ThreadRowState } from "./threadModel";
import { FOCUS_RING, FOLDER_DOT, FOLDER_LABEL, HOVER_ACTION, PROJECT_ACTIONS_SHOWN, ROW, StatusDot, StatusMark, dropAbove } from "./threadTreeParts";

/** Chats a group shows before "Show more". */
const GROUP_FOLDED = 20;

/**
 * A project's chat groups, between its team threads and the chats in no
 * group. A heading opens and folds its group, takes a chat dropped on it and
 * can be dragged to a new place among the project's groups; its rows are the
 * tree's own (`renderRow`), set in along a hairline so the group's end shows.
 */
export function ThreadGroups({ projectId, sections, draftIn, draftRow, openSessionId, revealed, draggedThread, isOpen, setOpen, stateOf, renderRow, onDropThread, onNewThread }: {
  projectId: string;
  sections: readonly GroupRows[];
  /** The group a new chat is being written in, with the row that stands for it. */
  draftIn: string | null;
  draftRow: ReactNode;
  /** The chat on screen: a shut group that holds it is lit in its place. */
  openSessionId: string | null;
  /** A chat that has to be in sight whatever is folded. */
  revealed: string | null;
  /** The chat being dragged, when it is one of this project's. */
  draggedThread: string | null;
  isOpen: (groupId: string) => boolean;
  setOpen: (groupId: string, open: boolean) => void;
  stateOf: (session: AgentChatSession) => ThreadRowState;
  renderRow: (session: AgentChatSession, above?: AgentChatSession, below?: AgentChatSession) => ReactNode;
  onDropThread: (sessionId: string, groupId: string) => void;
  onNewThread: (groupId: string) => void;
}) {
  const t = useT();
  const [renaming, setRenaming] = useState<string | null>(null);
  const [showAll, setShowAll] = useState<Record<string, boolean>>({});
  const [menu, setMenu] = useState<{ groupId: string; point: { x: number; y: number } | null } | null>(null);
  const menuAnchor = useRef<HTMLElement | null>(null);
  const [dragged, setDragged] = useState<string | null>(null);
  // Where the drag stands: a chat over a heading joins that group, a heading over another takes a place beside it.
  const [drop, setDrop] = useState<{ id: string; place: "in" | "before" | "after" } | null>(null);
  const ids = sections.map((section) => section.group.group_id);
  const menuAt = ids.indexOf(menu?.groupId ?? "");

  const move = (sourceId: string, targetId: string, before: boolean) => {
    const next = orderAfterMove(ids, sourceId, targetId, before);
    if (next) void useThreadGroupsStore.getState().reorder(projectId, next);
  };
  const clear = () => { setDragged(null); setDrop(null); };

  const heading = (group: ThreadGroup, rows: AgentChatSession[], open: boolean, neighbours: [string | undefined, string | undefined]) => {
    const id = group.group_id;
    const state = open ? "idle" : groupState(rows.map(stateOf));
    const menuOpen = menu?.groupId === id;
    const holdsOpenChat = !open && rows.some((row) => row.session_id === openSessionId);
    const place = drop?.id === id ? drop.place : null;
    /** What a drop here would do right now; null leaves the drag to whatever else takes it. */
    const placeFor = (event: React.DragEvent<HTMLElement>) => {
      const { types } = event.dataTransfer;
      if (dragged && dragged !== id && types.includes(THREAD_GROUP_DRAG_MIME)) return dropAbove(event) ? "before" as const : "after" as const;
      return draggedThread && types.includes(THREAD_DRAG_MIME) ? "in" as const : null;
    };
    return <div draggable data-testid={`thread-group-header-${id}`} data-drop-active={place === "in" || undefined}
      onContextMenu={(event) => {
        event.preventDefault();
        // Keep the app-wide edit menu (EditContextMenu) from opening on top.
        event.stopPropagation();
        menuAnchor.current = event.currentTarget;
        setMenu({ groupId: id, point: { x: event.clientX, y: event.clientY } });
      }}
      onDragStart={(event) => {
        event.dataTransfer.setData(THREAD_GROUP_DRAG_MIME, id);
        event.dataTransfer.effectAllowed = "move";
        setDragged(id);
      }}
      onDragEnd={clear}
      onDragOver={(event) => {
        const next = placeFor(event);
        if (!next) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setDrop((current) => current?.id === id && current.place === next ? current : { id, place: next });
      }}
      onDragLeave={(event) => {
        const next = event.relatedTarget;
        if (next instanceof Node && event.currentTarget.contains(next)) return;
        setDrop((current) => current?.id === id ? null : current);
      }}
      onDrop={(event) => {
        const next = placeFor(event);
        if (!next) return;
        event.preventDefault();
        if (next === "in") onDropThread(event.dataTransfer.getData(THREAD_DRAG_MIME), id);
        else if (dragged) move(dragged, id, next === "before");
        clear();
      }}
      className={cn("group relative flex min-h-[30px] items-center rounded-lg pr-1 transition-colors hover:bg-muted",
        (menuOpen || holdsOpenChat) && "bg-muted",
        place === "in" && "bg-primary/10 ring-1 ring-inset ring-primary/40",
        dragged === id && "opacity-40",
        place === "before" && "before:absolute before:-top-0.5 before:left-2 before:right-2 before:h-0.5 before:rounded-full before:bg-primary",
        place === "after" && "after:absolute after:-bottom-0.5 after:left-2 after:right-2 after:h-0.5 after:rounded-full after:bg-primary")}>
      <button type="button" aria-expanded={open} aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown F2"
        aria-label={fill(t(rows.length === 1 ? "ide_threads.groups.heading_one" : "ide_threads.groups.heading_other"), { group: group.name, count: rows.length })}
        title={group.name}
        onClick={() => setOpen(id, !open)}
        onDoubleClick={() => setRenaming(id)}
        onKeyDown={(event) => {
          if (event.key === "F2") { event.preventDefault(); setRenaming(id); return; }
          if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
          event.preventDefault();
          const up = event.key === "ArrowUp";
          const neighbour = neighbours[up ? 0 : 1];
          if (neighbour) move(id, neighbour, up);
        }}
        className={cn(ROW, "flex-1 cursor-grab font-medium active:cursor-grabbing", FOCUS_RING,
          holdsOpenChat ? "text-foreground-strong" : "text-foreground-secondary group-hover:text-foreground")}>
        {/* The icon stands over its chats' logos, the arrow over the line that leads down to them. */}
        <span aria-hidden className="flex shrink-0 items-center gap-0.5 text-muted-foreground">
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          <ThreadGroupIcon group={group} />
        </span>
        <span className="min-w-0 truncate">{group.name}</span>
        <span aria-hidden className="flex-1 text-micro font-normal tabular-nums text-muted-foreground">{/* A request needs the room more than the count does. */ asksPerson(state) ? null : rows.length || null}</span>
        {asksPerson(state)
          ? <><StatusMark status={state} className={FOLDER_LABEL} /><StatusDot status={state} className={FOLDER_DOT} /></>
          : <StatusMark status={state} />}
      </button>
      <div className={cn("flex shrink-0 items-center overflow-hidden", menuOpen ? "w-auto" : PROJECT_ACTIONS_SHOWN)}>
        <button type="button" aria-label={fill(t("ide_threads.groups.new_chat_in"), { group: group.name })} title={t("ide_threads.groups.new_chat")}
          data-testid={`thread-group-new-${id}`} onClick={() => onNewThread(id)} className={HOVER_ACTION}>
          <SquarePen className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
        <button type="button" aria-label={fill(t("ide_threads.groups.actions_for"), { group: group.name })} title={t("ide_threads.groups.actions")}
          aria-haspopup="menu" aria-expanded={menuOpen} data-testid={`thread-group-more-${id}`}
          onClick={(event) => {
            menuAnchor.current = event.currentTarget;
            setMenu(menuOpen ? null : { groupId: id, point: null });
          }}
          className={cn(HOVER_ACTION, menuOpen && "opacity-100")}>
          <MoreHorizontal className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>;
  };

  return <>
    {sections.map(({ group, rows }, index) => {
      const id = group.group_id;
      const open = isOpen(id) || rows.some((row) => row.session_id === revealed);
      const shown = foldedRows(rows, GROUP_FOLDED, Boolean(showAll[id]),
        (row) => row.session_id === revealed || asksPerson(stateOf(row)));
      return <div key={id} role="group" aria-label={group.name} data-testid={`thread-group-${id}`}>
        {renaming === id
          ? <SidebarRename className="pl-[38px] pr-1" value={group.name} maxLength={THREAD_GROUP_NAME_MAX} selectAll
            testId={`thread-group-rename-${id}`}
            label={fill(t("ide_projects.rename_named"), { target: group.name })} saveLabel={t("ide_threads.save_name")}
            onCancel={() => setRenaming(null)}
            onSave={(value) => {
              setRenaming(null);
              const name = value.trim();
              if (name && name !== group.name) void useThreadGroupsStore.getState().update(id, { name });
            }} />
          : heading(group, rows, open, [ids[index - 1], ids[index + 1]])}
        {open && <div data-testid={`thread-group-rows-${id}`}
          className="relative mb-1 flex flex-col gap-px pl-3.5 pt-px before:absolute before:bottom-1 before:left-[13.5px] before:top-0.5 before:w-px before:rounded-full before:bg-border">
          {draftIn === id && draftRow}
          {shown.map((session, at) => renderRow(session, shown[at - 1], shown[at + 1]))}
          {(rows.length > shown.length || (showAll[id] && rows.length > GROUP_FOLDED)) && <button type="button"
            onClick={() => setShowAll((current) => ({ ...current, [id]: !current[id] }))}
            className={cn("flex min-h-[30px] items-center rounded-md pl-8 text-left text-sm text-muted-foreground hover:text-foreground", FOCUS_RING)}>
            {showAll[id] ? t("ide_threads.show_less") : fill(t("ide_threads.show_more"), { count: rows.length - shown.length })}
          </button>}
          {rows.length === 0 && draftIn !== id && <p className="flex min-h-[30px] items-center pl-8 text-sm text-muted-foreground">{t("ide_threads.groups.empty")}</p>}
        </div>}
      </div>;
    })}
    <ThreadGroupMenu anchor={menuAnchor} point={menu?.point ?? null} group={sections[menuAt]?.group ?? null}
      above={sections[menuAt - 1]?.group} below={menuAt >= 0 ? sections[menuAt + 1]?.group : undefined}
      onClose={() => setMenu(null)} onNewThread={(group) => onNewThread(group.group_id)}
      onRename={(group) => setRenaming(group.group_id)} onMove={move} />
  </>;
}
