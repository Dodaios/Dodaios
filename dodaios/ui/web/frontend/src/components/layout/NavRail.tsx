import { lazy, Suspense, useEffect, type ReactNode } from "react";
import { House, type LucideIcon } from "lucide-react";

import { NodesIcon, CaptureIcon, ExtensionsIcon, FactoryIcon, FolioIcon, SpeechIcon } from "@/components/icons/sectionIcons";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useEventStore, type SectionId } from "@/store/events";
import { useNavSidebarStore } from "@/store/navSidebar";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { AssistantRow, openAssistantConversation } from "@/components/layout/AssistantRow";
import { RAIL_BUTTON, RAIL_BUTTON_ON, RAIL_GLYPH } from "@/components/layout/railStyles";

import { useRailNotices } from "./railNotices";
import { ResumeTile } from "@/components/workresume/ResumeTile";
import { FirstOpenNotice } from "@/components/workresume/FirstOpenNotice";

// Logos, faces and the reconnect sign-in: fetched when the first notice shows.
const RailNoticeTiles = lazy(() => import("./RailNoticeTiles"));

/** The pages reached most, in the maintainer's order. The assistant and the chats stand in the list beside the rail. */
const SHORTCUTS: readonly { id: SectionId; labelKey: string; Icon: LucideIcon; also: readonly SectionId[] }[] = [
  { id: "plugins", labelKey: "nav.plugins", Icon: ExtensionsIcon, also: ["skills", "mcps"] },
  { id: "dictation", labelKey: "nav.dictation", Icon: SpeechIcon, also: ["dictionary", "voice-language", "voice-api-keys"] },
  { id: "visualization", labelKey: "nav.visualization", Icon: NodesIcon, also: [] },
  // Folio: the work proposed and built in the person's coding projects waits there for a seal or a review.
  { id: "folio", labelKey: "nav.folio", Icon: FolioIcon, also: [] },
  // Factory: the coding threads' orders as pieces on a walkable production line.
  { id: "factory", labelKey: "nav.factory", Icon: FactoryIcon, also: [] },
  { id: "appshots", labelKey: "nav.appshots", Icon: CaptureIcon, also: [] },
];

/** The chats are the app's home: the assistant's conversation and the coding chats. */
const isHome = (section: string) => section === "chats" || IDE_SECTIONS.includes(section);
/** The home page that was on screen last, so the house leads back to it from any other page. */
let lastHome: SectionId = "chats";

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

function Divider() {
  return <span aria-hidden className="my-1.5 h-px w-6 shrink-0 bg-border" />;
}

/** A rail icon says its name in a bubble to the right, never in a native tooltip. */
function Named({ name, children }: { name: string; children: ReactNode }) {
  return <QuickTooltip content={name} side="right" className="flex">{children}</QuickTooltip>;
}

/**
 * What needs the person, as round tiles under the shortcuts: a connection that
 * ended, a provider that stopped working, an agent that asks (`railNotices`).
 * Each tile shows whose notice it is and what is asked; nothing shows while
 * nothing needs the person. The tiles are loaded once there is one to draw.
 */
function RailNotices() {
  const t = useT();
  const notices = useRailNotices();
  if (notices.length === 0) return null;
  return (
    <section aria-label={t("rail_notice.title")} data-testid="rail-notices" className="flex min-h-0 w-full flex-1 flex-col items-center gap-1.5">
      <Divider />
      <Suspense fallback={null}><RailNoticeTiles notices={notices} /></Suspense>
    </section>
  );
}

/**
 * The sidebar's rail of icons, on every page. On top the house, which leads
 * to the chats, and the pages reached most; under them only what needs the
 * person right now. Every icon says its name on hover, so the rail needs no
 * words of its own. Search is in the head of the list beside it.
 *
 * The rail lists no artifacts and no running work (both did until 2026-11-13):
 * tiles that change by themselves and ask for nothing read as noise, and the
 * maintainer could not tell what the rail was showing. Artifacts have their
 * page one icon above.
 */
export function NavRail({ railed = false }: {
  /** The list is folded away, so the assistant stands on the rail, under the house. */
  railed?: boolean;
} = {}) {
  const t = useT();
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const homeLabel = t("topbar.nav_home");
  // With the assistant on the rail too, its own tile says that its chat is open.
  const home = isHome(active) && !(railed && active === "chats");
  useEffect(() => {
    if (isHome(active)) lastHome = active;
  }, [active]);

  return (
    // Fills the column, so the notices under the shortcuts can count the height left to them.
    <div data-testid="nav-rail" className="flex min-h-0 flex-1 flex-col items-center gap-2 pb-3">
      <nav aria-label={t("sidebar.sections")} data-testid="sidebar-shortcuts">
        <ul className="m-0 flex list-none flex-col items-center gap-2 p-0">
          <li>
            <Named name={homeLabel}>
              <button type="button" data-testid="sidebar-home" aria-label={homeLabel} aria-current={home ? "true" : undefined}
                onClick={goHome} className={cn(RAIL_BUTTON, home && RAIL_BUTTON_ON)}>
                <House aria-hidden strokeWidth={1.75} className={RAIL_GLYPH} />
              </button>
            </Named>
          </li>
          {railed && <li><AssistantRow railed /></li>}
          {SHORTCUTS.map((item) => {
            const { id, labelKey, Icon, also } = item;
            const here = active === id || also.includes(active);
            const label = t(labelKey);
            return (
              <li key={id}>
                <Named name={label}>
                  <button type="button" data-testid={`sidebar-shortcut-${id}`} data-tour={`nav-${item.id}`} onClick={() => setActive(id)}
                    aria-label={label} aria-current={here ? "page" : undefined}
                    className={cn(RAIL_BUTTON, here && RAIL_BUTTON_ON)}>
                    <Icon aria-hidden strokeWidth={1.75} className={RAIL_GLYPH} />
                  </button>
                </Named>
              </li>
            );
          })}
        </ul>
      </nav>
      {/* The work summary's door: always there, badge = fronts not Finished. */}
      <div className="flex flex-col items-center gap-1.5">
        <Divider />
        <ResumeTile />
      </div>
      <RailNotices />
      <FirstOpenNotice />
    </div>
  );
}
