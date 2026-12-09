import { requestAgentBrowserStage } from "@/components/home/chatBrowser/openEvent";
import { requestApiKeysTab } from "@/lib/apiKeysTab";
import { useEventStore, type SectionId } from "@/store/events";
import { openAgent, type CardKind } from "@/views/society/agentNavigation";

import type { StatusRow } from "./statusLightStore";

const CARD_KINDS: readonly string[] = ["question", "approval", "credential", "proposal", "browser_takeover"];

/**
 * Go to the place a status row stands for.
 *
 * A card (a question, an approval) lives in the assistant's one conversation,
 * so the row opens the conversation and marks the card there; every other row
 * names a section.
 */
export function goToStatusRow(row: StatusRow): void {
  const { link } = row;
  const kind = CARD_KINDS.includes(row.kind) ? (row.kind as CardKind) : undefined;
  if (row.kind === "browser_takeover" && link.agent_id) {
    openAgent(link.agent_id, {
      sessionId: link.session_id || undefined,
      cardRef: link.ref_id || row.id || undefined,
      kind: "browser_takeover",
    });
    requestAgentBrowserStage(link.agent_id, { takeover: true });
    return;
  }
  if (link.agent_id) {
    openAgent(link.agent_id, { sessionId: link.session_id || undefined, cardRef: link.ref_id || undefined, kind });
  } else if (link.section) {
    useEventStore.getState().setActiveSection(link.section as SectionId);
  }
}

/** Open the API keys page on the failing provider's tab and row, when known. */
export function openKeys(opts?: { providerId?: string; tab?: "agents" | "voice" }): void {
  if (opts?.tab || opts?.providerId) {
    requestApiKeysTab(opts.tab ?? null, null, opts.providerId ?? null);
  }
  useEventStore.getState().setActiveSection("apikeys");
}
