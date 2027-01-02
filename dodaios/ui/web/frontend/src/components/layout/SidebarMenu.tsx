import type { RefObject } from "react";
import { ArrowRightLeft, FolderPlus } from "lucide-react";
import { showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { startTeamChat } from "@/components/agentic/threads/startCodingChat";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "@/components/agentic/threads/ThreadPopover";
import { LiveVoiceIcon, TeamThreadIcon } from "@/components/agentic/threads/ThreadStartIcons";
import { useT } from "@/i18n";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useQuickSwitcher } from "@/store/quickSwitcher";
import { useQuickSwitchSettings } from "@/store/quickSwitchSettings";

/**
 * What the sidebar's title opens: the things one starts now and then, kept
 * out of the list so that only a new chat and the assistant lead it.
 */
export default function SidebarMenu({ anchor, onClose }: { anchor: RefObject<HTMLElement | null>; onClose: () => void }) {
  const t = useT();
  const quickSwitch = useQuickSwitchSettings((state) => state.enabled);
  const run = (action: () => void) => () => { onClose(); action(); };
  // Both are answered by the coding view itself, so it comes on screen first.
  const inCoding = (action: () => void) => run(() => { showCodingThreads(); action(); });

  return <ThreadPopover anchor={anchor} open onClose={onClose} label={t("sidebar.menu_aria")} width={236}>
    <div role="menu" data-testid="sidebar-menu">
      <ThreadMenuItem icon={<TeamThreadIcon className="h-4 w-4" />} label={t("team_threads.new")} onSelect={run(startTeamChat)} />
      <ThreadMenuItem icon={<LiveVoiceIcon className="h-4 w-4" />} label="Dodaios Live"
        onSelect={inCoding(() => useIdeProjectsStore.getState().toggleVoice())} />
      <ThreadMenuSeparator />
      <ThreadMenuItem icon={<FolderPlus className="h-4 w-4" strokeWidth={1.5} />} label={t("ide_projects.connect_title")}
        onSelect={inCoding(() => useIdeProjectsStore.getState().connectProject())} />
      {quickSwitch && <ThreadMenuItem icon={<ArrowRightLeft className="h-4 w-4" strokeWidth={1.5} />}
        label={t("settings_view.quick_switch.title")} onSelect={run(() => useQuickSwitcher.getState().show())} />}
    </div>
  </ThreadPopover>;
}
