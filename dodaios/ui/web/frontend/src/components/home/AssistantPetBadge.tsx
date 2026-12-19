import { ASSISTANT_PANEL_ID } from "@/components/home/AssistantPanelToggle";
import { PetMark } from "@/components/pets/PetMark";
import { useT } from "@/i18n";
import { NEUTRAL_ASSISTANT_NAME } from "@/lib/assistantNameCache";
import { cn } from "@/lib/utils";
import { useAssistantPanelStore } from "@/store/assistantPanel";
import { useEventStore } from "@/store/events";

/**
 * Floating top-center assistant badge inside the Dodaios conversation.
 *
 * Shows only the chosen pet sprite above a compact rounded name pill in the
 * Dodaios surface palette. Clicking it toggles the right-hand assistant side
 * tab so the conversation starts uncluttered while specifications, routines,
 * computers, activity and library stay one click away.
 */
export function AssistantPetBadge({ className }: { className?: string } = {}) {
  const t = useT();
  const assistantName = useEventStore((s) => s.assistantName);
  const open = useAssistantPanelStore((s) => s.open);
  const toggle = useAssistantPanelStore((s) => s.toggle);

  const ownName = assistantName.trim();
  const name = ownName && ownName !== NEUTRAL_ASSISTANT_NAME ? ownName : t("sidebar.conversation");
  const actionLabel = t(open ? "sidebar.assistant_panel_hide" : "sidebar.assistant_panel_show");

  return (
    <div
      data-testid="assistant-pet-header"
      className={cn(
        "pointer-events-none absolute inset-x-0 top-0 z-20 flex justify-center bg-gradient-to-b from-background via-background/85 to-transparent pb-3 pt-2",
        className,
      )}
    >
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-controls={ASSISTANT_PANEL_ID}
        aria-label={`${name} — ${actionLabel}`}
        title={actionLabel}
        data-testid="assistant-pet-toggle"
        className={cn(
          "pointer-events-auto group flex flex-col items-center rounded-2xl px-2 py-0.5 transition-transform duration-150 ease-out",
          "motion-safe:active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        )}
      >
        <span className="relative z-10 flex items-center justify-center transition-transform duration-150 ease-out motion-safe:group-hover:-translate-y-0.5">
          <PetMark size={48} reactive />
        </span>
        <span
          data-testid="assistant-pet-name"
          className={cn(
            "relative z-20 -mt-2 max-w-[168px] truncate rounded-full border px-3 py-0.5 text-xs font-semibold leading-5 tracking-tight shadow-sm transition-colors duration-150",
            open
              ? "border-border-strong bg-secondary text-foreground-strong ring-1 ring-accent/40"
              : "border-border bg-card text-foreground-strong group-hover:border-border-strong group-hover:bg-secondary",
          )}
        >
          {name}
        </span>
      </button>
    </div>
  );
}
