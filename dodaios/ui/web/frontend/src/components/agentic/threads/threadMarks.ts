import { useMemo } from "react";
import { useThreadChatStore } from "./threadModel";

/** Session provider IDs and the registry keys used by AgentMark are different. */
export function useThreadMarks() {
  const catalog = useThreadChatStore((state) => state.catalog);
  return useMemo(() => {
    const marks = new Map<string, { agent: string; label: string }>();
    for (const provider of catalog?.providers ?? []) {
      if (provider.agent) marks.set(provider.id, { agent: provider.agent, label: provider.label });
    }
    return marks;
  }, [catalog]);
}
