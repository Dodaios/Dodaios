import { ArrowLeft, ArrowRight, House, PanelLeft } from "lucide-react";

import { useT } from "@/i18n";
import { useEventStore } from "@/store/events";
import { goHome } from "@/components/layout/homeNav";
import { isPluginSection, useSectionCoversSidebar } from "@/lib/fullscreenSections";
import { useNavSidebarStore } from "@/store/navSidebar";
import { goBack, goForward, useViewHistory } from "@/store/viewHistory";

/**
 * One shape for every caption control in this group.
 *
 * Theme tokens only, so the buttons read in light and dark mode alike. A
 * disabled direction goes quiet (no hover lift, low opacity) but keeps its
 * tooltip — a forward button that cannot explain itself teaches nothing.
 */
const NAV_BUTTON =
  "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground " +
  "transition-colors hover:bg-secondary hover:text-foreground " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring " +
  "disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground";

/**
 * The caption's leading navigation: the sidebar, back and forward.
 *
 * Rendered at the far left of the window caption (see TopBar), so it is on
 * screen for EVERY section — chat, agents, voice, settings — with no second
 * bar per view. Back/forward walk the visited places (`store/viewHistory`):
 * back returns to what was open before the last step (a file, a thread, a
 * section), and forward only re-applies an undone step. With nowhere to go a
 * button is disabled.
 * The first button folds the sidebar's list away and brings it back. A
 * section that fills the window has no sidebar, and so no house on its rail:
 * there the first button is Home instead.
 * A detached solo window is pinned to one view, so the group stays out of it.
 */
export function SectionNavButtons() {
  const t = useT();
  const solo = useEventStore((s) => s.solo);
  const { canGoBack, canGoForward } = useViewHistory();

  if (solo) return null;

  const backLabel = t("topbar.nav_back");
  const forwardLabel = t("topbar.nav_forward");
  const homeLabel = t("topbar.nav_home");
  const coversSidebar = useSectionCoversSidebar();
  const inPlugins = useEventStore((state) => isPluginSection(state.activeSection));
  const navFolded = useNavSidebarStore((state) => state.collapsed || state.narrow);
  const extensionsFolded = useNavSidebarStore((state) => state.extensionsCollapsed);
  const folded = inPlugins ? extensionsFolded : navFolded;
  const sidebarLabel = t(folded ? "topbar.sidebar_show" : "topbar.sidebar_hide");

  return (
    <div
      className="flex shrink-0 items-center"
      data-testid="section-nav-buttons"
      role="group"
      aria-label={t("sidebar.sections")}
    >
      {coversSidebar ? (
        <button
          type="button"
          data-testid="section-nav-home"
          onClick={() => goHome()}
          aria-label={homeLabel}
          title={homeLabel}
          className={NAV_BUTTON}
        >
          <House className="h-4 w-4" aria-hidden />
        </button>
      ) : (
        <button
          type="button"
          data-testid="section-nav-sidebar"
          onClick={() => {
            const store = useNavSidebarStore.getState();
            if (inPlugins) {
              store.toggleExtensions();
            } else {
              store.toggle();
            }
          }}
          aria-label={sidebarLabel}
          aria-expanded={!folded}
          title={sidebarLabel}
          className={NAV_BUTTON}
        >
          <PanelLeft className="h-4 w-4" aria-hidden />
        </button>
      )}
      <button
        type="button"
        data-testid="section-nav-back"
        onClick={() => void goBack()}
        disabled={!canGoBack}
        aria-label={backLabel}
        title={backLabel}
        className={NAV_BUTTON}
      >
        <ArrowLeft className="h-4 w-4" aria-hidden />
      </button>
      <button
        type="button"
        data-testid="section-nav-forward"
        onClick={() => void goForward()}
        disabled={!canGoForward}
        aria-label={forwardLabel}
        title={forwardLabel}
        className={NAV_BUTTON}
      >
        <ArrowRight className="h-4 w-4" aria-hidden />
      </button>
    </div>
  );
}
