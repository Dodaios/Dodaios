// Where a work-summary front's click lands, shared by the summary page and
// the rail's quick list. Mirrors the `open` payload of
// dodaios/work_resume/service.py.
import { openPaneSession } from "@/components/agentic/openPaneSession";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import type { WorkFront } from "@/lib/workResumeApi";

/** Open the front's own place: its thread, team, pane or mission view. */
export function openWorkFront(front: WorkFront): void {
  const events = useEventStore.getState();
  const open = front.open;
  if (open.session_id) {
    if (!IDE_SECTIONS_LIKE.includes(events.activeSection)) events.setActiveSection("agentic-ide");
    useIdeThreadsStore.getState().openThread(open.session_id, "");
    return;
  }
  if (open.team_id) {
    if (!IDE_SECTIONS_LIKE.includes(events.activeSection)) events.setActiveSection("agentic-ide");
    useIdeThreadsStore.getState().openTeam(open.team_id, "");
    return;
  }
  if (open.workspace_id && open.name) {
    openPaneSession({ workspace_id: open.workspace_id, name: open.name });
    return;
  }
  // A routine run lives beside the assistant's conversation.
  if (open.mission_id) {
    if (events.activeSection !== "chats") events.setActiveSection("chats");
  }
}

const IDE_SECTIONS_LIKE = ["agentic-ide", "agentic-ide-classic", "chat-workspace"];
