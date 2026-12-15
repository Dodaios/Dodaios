import { create } from "zustand";
import type { TurnItem } from "@/components/agentchat/reduce";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useIdeThreadsStore } from "@/store/ideThreads";

/** Deliver an explicit turn selection even when the lazy panel has not mounted yet. */
interface TurnReview {
  session: string | null;
  nonce: number;
  target: string | null;
  turn: TurnItem;
  folder: string;
}

export const useTurnReview = create<{ request: TurnReview | null }>(() => ({ request: null }));

let nonce = 0;
export function openTurnReview(turn: TurnItem, folder: string, target?: string | null) {
  const session = useIdeThreadsStore.getState().selection.sessionId;
  useTurnReview.setState({ request: { session, nonce: ++nonce, target: target || session, turn, folder } });
  useIdeSidePanelStore.getState().openTab("changes");
}
