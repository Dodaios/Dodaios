import { PanelRight } from "lucide-react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAssistantPanelStore } from "@/store/assistantPanel";

/** The panel's id, so the button can name what it opens. */
export const ASSISTANT_PANEL_ID = "assistant-panel";

/**
 * Opens and shuts the assistant's panel, to the right of its conversation.
 *
 * It stands at the right end of the window caption, where the coding thread's
 * side panel has its button, so the right-hand panel is opened from one place
 * whatever the main area shows. The panel needs a wide window (the front page
 * hides it below that), and so does its button. Kept free of the panel's own
 * module: the caption is in the startup chunk.
 */
export function AssistantPanelToggle({ className }: { className?: string }) {
  const t = useT();
  const open = useAssistantPanelStore((state) => state.open);
  const setOpen = useAssistantPanelStore((state) => state.setOpen);
  const label = t(open ? "sidebar.assistant_panel_hide" : "sidebar.assistant_panel_show");
  return (
    <button
      type="button"
      onClick={() => setOpen(!open)}
      title={label}
      aria-label={label}
      aria-expanded={open}
      aria-controls={ASSISTANT_PANEL_ID}
      data-testid="assistant-panel-toggle"
      className={cn(
        "hidden h-8 w-8 shrink-0 items-center justify-center rounded-md lg:inline-flex",
        "text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        open && "bg-secondary text-foreground",
        className,
      )}
    >
      <PanelRight aria-hidden className="h-4 w-4" />
    </button>
  );
}
