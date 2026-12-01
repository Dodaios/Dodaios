import { Loader2 } from "lucide-react";

import { PetMark } from "@/components/pets/PetMark";
import { RAIL_BUTTON, RAIL_BUTTON_ON } from "@/components/layout/NavRail";
import { useAssistantActivity, useAssistantOnStage } from "@/components/layout/assistantActivity";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useVoiceIndicator } from "@/hooks/useVoiceIndicator";
import { useT } from "@/i18n";
import { NEUTRAL_ASSISTANT_NAME } from "@/lib/assistantNameCache";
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
 * The person's own assistant, first in the sidebar and set apart from the
 * chats under it: its face (the pet chosen in My Pets), the name the person
 * gave it, and what it is doing.
 *
 * Two states show here, both read from what the app already knows. The dot
 * on the face is the voice path: green while it is up, amber while it comes
 * up, red when it broke (`useVoiceIndicator`); a state that is news is also
 * written under the name. The mark at the row's end is the conversation: a
 * turn that runs, or something that arrived while another page was on screen
 * (`useAssistantActivity`).
 *
 * On the rail the row is the round button on top of it.
 */
export function AssistantRow({ railed = false }: { railed?: boolean }) {
  const t = useT();
  const ownName = useEventStore((state) => state.assistantName);
  // The name the person set; the product's word until one is known.
  const name = ownName && ownName !== NEUTRAL_ASSISTANT_NAME ? ownName : t("sidebar.conversation");
  const voice = useVoiceIndicator();
  const activity = useAssistantActivity();
  const here = useAssistantOnStage();
  const activityLabel = activity === "working" ? t("sidebar.assistant_working") : activity === "unseen" ? t("sidebar.assistant_new") : "";

  const face = (size: number) => (
    <span className="relative flex shrink-0 items-center justify-center" style={{ width: size, height: size }} data-testid="sidebar-assistant-pet">
      <PetMark size={size} reactive />
      {voice.spinning ? (
        <Loader2 role="img" aria-label={voice.label} data-testid="voice-starting-spinner"
          className="absolute -bottom-1 -right-1 h-3 w-3 animate-spin rounded-full bg-sidebar text-muted-foreground" />
      ) : (
        <span data-testid="assistant-voice-dot" role="img" aria-label={voice.label} title={voice.label}
          className={cn("absolute -bottom-0.5 -right-0.5 h-2 w-2 rounded-full ring-2 ring-sidebar", voice.dot, voice.pulse && "animate-jarvis-pulse")} />
      )}
    </span>
  );
  const mark = activity === "working" ? (
    <Loader2 role="img" aria-label={activityLabel} data-testid="assistant-activity" data-activity="working"
      className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
  ) : activity === "unseen" ? (
    <span role="img" aria-label={activityLabel} title={activityLabel} data-testid="assistant-activity" data-activity="unseen"
      className="h-2 w-2 shrink-0 rounded-full bg-accent" />
  ) : null;

  if (railed) {
    return (
      <QuickTooltip content={voice.news ? `${name} · ${voice.label}` : name} side="right" className="flex">
        <button type="button" data-testid="sidebar-assistant" data-tour="nav-chats" onClick={openAssistantConversation}
          aria-label={name} aria-current={here ? "page" : undefined}
          className={cn(RAIL_BUTTON, here && RAIL_BUTTON_ON)}>
          {face(26)}
          {mark && <span className="absolute right-1 top-1 flex">{mark}</span>}
        </button>
      </QuickTooltip>
    );
  }

  return (
    <button type="button" data-testid="sidebar-assistant" data-tour="nav-chats" onClick={openAssistantConversation}
      aria-current={here ? "page" : undefined}
      className={cn(
        "group flex min-h-11 w-full min-w-0 items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-secondary",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        here && "jarvis-nav-active bg-secondary",
      )}>
      {face(24)}
      <span className="flex min-w-0 flex-1 flex-col">
        <span data-testid="sidebar-assistant-name" className={cn("truncate text-base font-medium", here ? "text-foreground-strong" : "text-foreground")}>{name}</span>
        {/* The state is spelled out only when it is news: starting, offline, listening. At rest the dot says "fine" on its own. */}
        {voice.news && <span data-testid="sidebar-voice-label" className="truncate text-xs text-muted-foreground">{voice.label}</span>}
      </span>
      {mark}
    </button>
  );
}
