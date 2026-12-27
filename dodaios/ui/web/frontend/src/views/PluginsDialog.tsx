import { useCallback, useEffect, useRef, useState } from "react";
import { useT } from "@/i18n";
import { PLUGIN_FOCUS_EVENT, takePluginFocus } from "@/lib/customConnector";
import { useNavSidebarStore } from "@/store/navSidebar";
import { OverlayModal } from "@/components/layout/OverlayModal";
import { PluginsView } from "@/views/PluginsView";
import { SkillsView } from "@/views/SkillsView";
import { McpsView } from "@/views/McpsView";
import { ExtensionsSidebar } from "@/views/plugins/ExtensionsSidebar";
import { useNavState } from "@/store/viewHistory";

/** The Extensions modal (Plugins, MCPs & Skills) floating over the dimmed app. */
export type PluginArea = "plugins" | "mcps" | "skills";

export function PluginsDialog({
  onClose,
  area = "plugins",
  onAreaChange,
  standalone = false,
}: {
  onClose: () => void;
  area?: PluginArea;
  standalone?: boolean;
  onAreaChange?: (area: PluginArea) => void;
}) {
  const t = useT();
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const extensionsCollapsed = useNavSidebarStore((state) => state.extensionsCollapsed);
  const [ownArea, setOwnArea] = useState<PluginArea>(area);
  const current = onAreaChange ? area : ownArea;
  // The open plugin page lives here, not in the plugin view: the sidebar's
  // installed list opens it from any area.
  const [pluginId, setPluginId] = useNavState<string | null>("plugins", "plugins-open", () => takePluginFocus());
  // Bumped when "Plugins" is chosen in the sidebar, so the directory returns
  // to its home page instead of staying wherever it was left.
  const [directoryVisit, setDirectoryVisit] = useState(0);
  const showArea = (next: PluginArea) => {
    setOwnArea(next);
    onAreaChange?.(next);
  };
  const handleClose = useCallback(() => {
    onCloseRef.current();
  }, []);

  // A focus request arriving while the modal is already open (e.g. from a
  // rail notice or connect fallback) opens that plugin immediately.
  useEffect(() => {
    const onFocus = () => {
      const focus = takePluginFocus();
      if (!focus) return;
      setPluginId(focus);
      setOwnArea("plugins");
      onAreaChange?.("plugins");
    };
    window.addEventListener(PLUGIN_FOCUS_EVENT, onFocus);
    return () => window.removeEventListener(PLUGIN_FOCUS_EVENT, onFocus);
  }, [onAreaChange]);

  useEffect(() => {
    if (standalone) return;
    return () => {
      if (useNavSidebarStore.getState().extensionsCollapsed) {
        useNavSidebarStore.getState().setExtensionsCollapsed(false);
      }
    };
  }, [standalone]);

  const showSidebar = standalone || !extensionsCollapsed;
  const frame = (
    <div className="flex min-h-0 flex-1 flex-col bg-background md:flex-row">
      {showSidebar && (
        <ExtensionsSidebar
          inModal={!standalone}
          area={current}
          selectedPluginId={current === "plugins" ? pluginId : null}
          onArea={(next) => {
            setPluginId(null);
            if (next === "plugins") setDirectoryVisit((visit) => visit + 1);
            showArea(next);
          }}
          onOpenPlugin={(id) => {
            setPluginId(id);
            showArea("plugins");
          }}
        />
      )}
      <div data-plugin-pane className="relative flex min-h-0 min-w-0 flex-1 flex-col bg-background">
        {current === "plugins" && (
          <PluginsView key={directoryVisit} selectedId={pluginId} onSelect={setPluginId} />
        )}
        {current === "skills" && (
          <div className="min-h-0 flex-1 overflow-hidden">
            <SkillsView />
          </div>
        )}
        {current === "mcps" && (
          <div className="min-h-0 flex-1 overflow-hidden">
            <McpsView />
          </div>
        )}
      </div>
    </div>
  );

  if (standalone) {
    return (
      <div
        data-testid="plugin-catalog-window"
        className="flex h-full min-h-0 flex-col bg-background text-foreground"
      >
        {frame}
      </div>
    );
  }

  return (
    <OverlayModal
      title={t("plugins_view.frame_title")}
      onClose={handleClose}
      testId="plugin-catalog-dialog"
      closeTestId="plugin-catalog-close"
      dataAttributes={{ "data-hides-native-browser": "" }}
      initialFocusSelector='[data-plugin-pane] input[type="search"]'
      fallbackFocusSelector='[data-testid="sidebar-shortcut-plugins"]'
    >
      {frame}
    </OverlayModal>
  );
}
