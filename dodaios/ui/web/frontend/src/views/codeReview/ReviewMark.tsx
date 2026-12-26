import { Bot } from "lucide-react";
import { AgentMark, agentLogoAsset } from "@/components/agentic/AgentMark";
import { useThreadMarks } from "@/components/agentic/threads/threadMarks";

/** Older PR receipts have a display name only. Match it against the same live catalog. */
export function ReviewMark({ label, agent, small = false }: { label: string; agent?: string; small?: boolean }) {
  const marks = useThreadMarks();
  const key = agent || [...marks.values()].find((m) => m.label === label)?.agent;
  return key && agentLogoAsset(key)
    ? <AgentMark agent={key} label={label} variant="plain" size={small ? "sm" : "md"}/>
    : <Bot size={small ? 16 : 20} aria-hidden className="shrink-0 text-muted-foreground"/>;
}
