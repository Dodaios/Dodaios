import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { useT } from "@/i18n";
import { PLUGIN_FOCUS_EVENT, takePluginFocus } from "@/lib/customConnector";
import { useNavSidebarStore } from "@/store/navSidebar";
import { PluginsView } from "@/views/PluginsView";
import { SkillsView } from "@/views/SkillsView";
import { McpsView } from "@/views/McpsView";
import { ExtensionsSidebar } from "@/views/plugins/ExtensionsSidebar";

/** The Extensions surface (Plugins, MCPs & Skills) rendered beside the 52 px icon rail. */
export type PluginArea = "plugins" | "mcps" | "skills";

const ESCAPE_BLOCKER_SELECTOR = [
  '[aria-modal="true"]',
  '[role="menu"]',
  '[role="listbox"]',
  "[data-combobox-panel]",
  '[data-testid="rail-notices-panel"]',
  '[data-testid="update-panel"]',
  '[data-testid="hover-card"]',
].join(",");

export function PluginsDialog({ onClose, area = "plugins", onAreaChange, standalone = false }: {
  onClose: () => void;
  area?: PluginArea;
  standalone?: boolean;
  onAreaChange?: (area: PluginArea) => void;
}) {
  const t = useT();
  const content = useRef<HTMLDivElement>(null);
  const opener = useRef(document.activeElement);
  const restoreFocusOnUnmount = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const extensionsCollapsed = useNavSidebarStore((state) => state.extensionsCollapsed);
  const [ownArea, setOwnArea] = useState<PluginArea>(area);
  const current = onAreaChange ? area : ownArea;
  // The open plugin page lives here, not in the plugin view: the sidebar's
  // installed list opens it from any area.
  const [pluginId, setPluginId] = useState<string | null>(() => takePluginFocus());
  // Bumped when "Plugins" is chosen in the sidebar, so the directory returns
  // to its home page instead of staying wherever it was left.
  const [directoryVisit, setDirectoryVisit] = useState(0);
  const showArea = (next: PluginArea) => {
    setOwnArea(next);
    onAreaChange?.(next);
  };
  const handleClose = useCallback(() => {
    restoreFocusOnUnmount.current = true;
    onCloseRef.current();
  }, []);

  // A focus request arriving while the surface is already open (e.g. from a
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

  // Typing should search at once when opening the surface. An area without a
  // search field keeps focus on the container itself, so no sidebar entry is
  // ringed as if it had been chosen. On unmount after an explicit close,
  // restore focus to whatever was active before opening (once the background
  // view is visible again).
  useEffect(() => {
    if (standalone) return;
    const search = content.current?.querySelector<HTMLInputElement>('[data-plugin-pane] input[type="search"]');
    (search ?? content.current)?.focus({ preventScroll: true });
    return () => {
      if (useNavSidebarStore.getState().extensionsCollapsed) {
        useNavSidebarStore.getState().setExtensionsCollapsed(false);
      }
      if (!restoreFocusOnUnmount.current) return;
      const previous = opener.current;
      const target =
        previous instanceof HTMLElement && previous.isConnected && previous !== document.body
          ? previous
          : document.querySelector<HTMLElement>('[data-testid="sidebar-shortcut-plugins"]') ??
            document.querySelector<HTMLElement>("main");
      if (!target) return;
      const needsTabIndex = target.tagName === "MAIN" && !target.hasAttribute("tabindex");
      if (needsTabIndex) target.setAttribute("tabindex", "-1");
      target.focus({ preventScroll: true });
      if (needsTabIndex) target.removeAttribute("tabindex");
    };
  }, [standalone]);

  // Escape belongs to whatever is open inside first (credential dialog, menu,
  // combobox, rail panel, or a search field with text). With nothing else open,
  // Escape returns to the previous section.
  useEffect(() => {
    if (standalone) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (document.querySelector(ESCAPE_BLOCKER_SELECTOR)) return;
      if (document.activeElement?.closest("[data-escape-local]")) return;
      handleClose();
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [standalone, handleClose]);

  const showSidebar = standalone || !extensionsCollapsed;
  const frame = (
    <div className="flex min-h-0 flex-1 flex-col md:flex-row">
      {showSidebar && (
        <ExtensionsSidebar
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
        {!standalone && (
          <div className="absolute right-3 top-2.5 z-10 flex items-center gap-1">
            <button
              type="button"
              onClick={handleClose}
              aria-label={t("common.close")}
              className="grid h-8 w-8 place-items-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <X className="h-4 w-4" aria-hidden />
            </button>
          </div>
        )}
        {current === "plugins" && <PluginsView key={directoryVisit} selectedId={pluginId} onSelect={setPluginId} />}
        {current === "skills" && <div className="min-h-0 flex-1 overflow-hidden pt-10"><SkillsView /></div>}
        {current === "mcps" && <div className="min-h-0 flex-1 overflow-hidden pt-10"><McpsView /></div>}
      </div>
    </div>
  );
  if (standalone) {
    return (
      <div data-testid="plugin-catalog-window" className="flex h-full min-h-0 flex-col bg-background text-foreground">
        {frame}
      </div>
    );
  }
  return (
    <div
      ref={content}
      tabIndex={-1}
      role="region"
      aria-label={t("plugins_view.title")}
      data-testid="plugin-catalog-dialog"
      data-hides-native-browser=""
      // Fills the stage beside the 52 px app icon rail so navigation, notices,
      // marketplace and profile stay visible and interactive at all times.
      className="absolute inset-0 flex flex-col overflow-hidden bg-background text-foreground outline-none [&_[aria-modal=true]]:overflow-y-auto"
    >
      {frame}
    </div>
  );
}
