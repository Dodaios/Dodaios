import { openAssistantConversation } from "@/components/layout/AssistantRow";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { useEventStore, type SectionId } from "@/store/events";
import { useNavSidebarStore } from "@/store/navSidebar";

/**
 * The way home, on its own so the caption's Home button does not pull the whole
 * rail (its notices, the status light and the attention store) into the
 * startup chunk.
 */

/** The chats are the app's home: the assistant's conversation and the coding chats. */
export const isHome = (section: string) => section === "chats" || IDE_SECTIONS.includes(section);

/** The home page that was on screen last, so the house leads back to it from any other page. */
let lastHome: SectionId = "chats";

/** Remember the home page on screen; any other section leaves the memory alone. */
export function noteHomeSection(section: SectionId): void {
  if (isHome(section)) lastHome = section;
}

/**
 * Return to home with the sidebar list visible.
 *
 * - Always expands a collapsed or dragged-shut sidebar so the chats list is shown.
 * - From any non-home page, returns to the last home section (`lastHome`).
 * - From the assistant conversation (`chats`), switches to the coding chats (`agentic-ide`).
 * - From a coding chat, opens the assistant conversation once the sidebar is already visible.
 */
export function goHome(): void {
  const sidebar = useNavSidebarStore.getState();
  const wasFolded = sidebar.collapsed || sidebar.narrow;
  sidebar.expand();

  const { activeSection, setActiveSection } = useEventStore.getState();
  if (!isHome(activeSection)) {
    setActiveSection(lastHome);
    return;
  }
  if (activeSection === "chats") {
    setActiveSection("agentic-ide");
    return;
  }
  if (!wasFolded) openAssistantConversation();
}
