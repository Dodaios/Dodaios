import { Loader2 } from "lucide-react";

import { PetMark } from "@/components/pets/PetMark";
import { RAIL_BUTTON, RAIL_BUTTON_ON } from "@/components/layout/railStyles";
import { useAssistantActivity, useAssistantOnStage } from "@/components/layout/assistantActivity";
import { badgeVariants } from "@/components/ui/badge";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useVoiceIndicator } from "@/hooks/useVoiceIndicator";
import { useT } from "@/i18n";
import { focusChatComposer, startNewTextChat } from "@/lib/newChat";
import { cn } from "@/lib/utils";
import { readLeadSessionId, useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useHomeStore } from "@/store/home";

/**
 * Open the assistant's conversation in the main area.
 *
 * From another page it comes back as it was left: what was typed, a running
 * call, the place in the conversation. Already on screen, nothing is opened
 * again and the caret goes to its box. Only when something else holds the
 * front page (an agent's own chat, an archived voice chat, an earlier chat)
 * is the one conversation put back on it (`startNewTextChat`, as the
 * caption's Home button does).
 */
export function openAssistantConversation(): void {
  const events = useEventStore.getState();
  const home = useHomeStore.getState();
  const otherChat = home.agentChatId !== null || (events.activeKind === "voice" && Boolean(events.activeThreadId));
  const open = useAgentChatStore.getState().activeSessionId;
  const lead = readLeadSessionId();
  // An id still on its way, or one this window cannot name, counts as the conversation.
  const holdsConversation = !otherChat && (open === null || lead === null || open === lead);
  if (!holdsConversation) {
    startNewTextChat();
    return;
  }
  if (home.surface !== "chat") home.setSurface("chat");
  if (events.activeSection !== "chats") events.setActiveSection("chats");
  else focusChatComposer();
}

/**
 * The person's own assistant, right under "New chat" in the sidebar's head: its
 * face (the pet chosen in My Pets), the name the person gave it, and what it
 * is doing. A row like every other in the list, the same height and type.
 *
 * Two states show here, both read from what the app already knows. The dot
 * on the face is the voice path: green while it is up, amber while it comes
 * up, red when it broke (`useVoiceIndicator`); a state that is news is also
 * written at the end of the row. The mark at the row's end is the conversation: a
 * turn that runs, or something that arrived while another page was on screen
 * (`useAssistantActivity`).
 *
 * With the list folded away the row is a tile on the rail.
 */
export function AssistantRow({
  railed = false,
  prominent = false,
}: {
  railed?: boolean;
  prominent?: boolean;
}) {
  const t = useT();
  // Fixed orchestrator identity: always "Dodaios" with the single official Dodaios pet mark.
  const name = "Dodaios";
  const voice = useVoiceIndicator();
  const activity = useAssistantActivity();
  const here = useAssistantOnStage();
  const activityLabel = activity === "working" ? t("sidebar.assistant_working") : activity === "unseen" ? t("sidebar.assistant_new") : "";

  const face = (size: number, ground: string) => (
    <span className="relative flex shrink-0 items-center justify-center" style={{ width: size, height: size }} data-testid="sidebar-assistant-pet">
      <PetMark size={size} reactive />
      {voice.spinning ? (
        <Loader2 role="img" aria-label={voice.label} data-testid="voice-starting-spinner"
          className={cn("absolute -bottom-1 -right-1 h-2.5 w-2.5 animate-spin rounded-full text-muted-foreground", ground)} />
      ) : (
        <span data-testid="assistant-voice-dot" role="img" aria-label={voice.label} title={voice.label}
          className={cn("absolute -bottom-0.5 -right-0.5 h-1.5 w-1.5 rounded-full", voice.dot, voice.pulse && "animate-jarvis-pulse")} />
      )}
    </span>
  );
  const working = activity === "working" ? (
    <Loader2 role="img" aria-label={activityLabel} data-testid="assistant-activity" data-activity="working"
      className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
  ) : null;
  // News is written out in the row, as on a thread's row; the rail's tile has room for a dot only.
  const mark = working ?? (activity === "unseen" ? (
    railed ? (
      <span role="img" aria-label={activityLabel} title={activityLabel} data-testid="assistant-activity" data-activity="unseen"
        className="h-2 w-2 shrink-0 rounded-full bg-accent" />
    ) : (
      <span aria-label={activityLabel} title={activityLabel} data-testid="assistant-activity" data-activity="unseen"
        className={cn(badgeVariants({ variant: "accent" }), "h-[18px] shrink-0 rounded-full px-1.5")}>
        {t("sidebar.assistant_new_short")}
      </span>
    )
  ) : null);

  if (railed) {
    return (
      <QuickTooltip content={voice.news ? `${name} · ${voice.label}` : name} side="right" className="flex">
        <button type="button" data-testid="sidebar-assistant" data-tour="nav-chats" onClick={openAssistantConversation}
          aria-label={name} aria-current={here ? "page" : undefined}
          className={cn(RAIL_BUTTON, here && RAIL_BUTTON_ON)}>
          {face(22, "bg-background")}
          {mark && <span className="absolute right-1 top-1 flex">{mark}</span>}
        </button>
      </QuickTooltip>
    );
  }

  return (
    <button type="button" data-testid="sidebar-assistant" data-tour="nav-chats" onClick={openAssistantConversation}
      aria-current={here ? "page" : undefined}
      className={cn(
        prominent
          ? "mb-2 flex h-9 w-full min-w-0 items-center gap-2.5 rounded-lg border border-border/65 bg-secondary/70 px-3 text-left text-[13.5px] font-medium text-foreground-strong transition-colors hover:bg-secondary"
          : "flex h-[34px] w-full min-w-0 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] font-normal text-foreground/90 transition-colors hover:bg-secondary/75 hover:text-foreground-strong",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        here && (prominent ? "bg-secondary border-border-strong/70" : "bg-secondary font-medium text-foreground-strong"),
      )}>
      {/* The face sits in the same 16px icon column as the nav rows below. */}
      <span className="flex w-4 shrink-0 justify-center">{face(prominent ? 20 : 18, "bg-sidebar")}</span>
      <span data-testid="sidebar-assistant-name" className="min-w-0 flex-1 truncate">{name}</span>
      {/* The state is spelled out only when it is news: starting, offline, listening. At rest the dot says "fine" on its own. */}
      {voice.news && <span data-testid="sidebar-voice-label" className="max-w-[50%] shrink-0 truncate text-xs text-muted-foreground">{voice.label}</span>}
      {mark}
    </button>
  );
}
