/**
 * Global Command Palette (`Cmd/Ctrl+K`), inspired by pingdotgg/t3code (MIT).
 *
 * - Opens/toggles from anywhere via the `command_palette` keybinding (default
 *   `Cmd+K` on macOS, `Ctrl+K` on Windows/Linux, remappable in Settings).
 * - Typing `>` switches to strict command mode (actions only).
 * - Otherwise searches across actions, navigation views, open Agentic IDE
 *   threads/panes, and open projects/workspaces.
 * - Full keyboard navigation (ArrowUp/ArrowDown/Enter/Escape), focus
 *   management, and visual `<kbd>` shortcut badges.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronRight,
  Command as CommandIcon,
  FolderGit2,
  Keyboard,
  MessageSquarePlus,
  Search,
  Settings,
  Terminal,
  type LucideIcon,
} from "lucide-react";
import { create } from "zustand";
import {
  ChatIcon,
  PaneGridIcon,
  VoiceIcon,
  WikiIcon,
} from "@/components/icons/sectionIcons";
import { showCodingGrid } from "@/components/agentic/threads/openCodingThread";
import { useT } from "@/i18n";
import {
  fetchIdeProjects,
  fetchWorkspacePanes,
  type ProjectWorkspace,
  type WorkspacePaneRow,
} from "@/lib/agenticIdeApi";
import { isTextEntryTarget } from "@/lib/shortcutOverlayTrigger";
import { cn } from "@/lib/utils";
import { useEventStore, type SectionId } from "@/store/events";
import { useHomeStore } from "@/store/home";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import {
  effectiveKeybinding,
  eventMatchesKeybinding,
  formatKeybindingCaps,
  isBareKeybinding,
  useKeybindingsStore,
} from "@/store/keybindings";
import { useQuickSwitcher } from "@/store/quickSwitcher";

export interface CommandPaletteStore {
  open: boolean;
  initialQuery: string;
  show: (initialQuery?: string) => void;
  hide: () => void;
  toggle: () => void;
}

export const useCommandPaletteStore = create<CommandPaletteStore>((set) => ({
  open: false,
  initialQuery: "",
  show: (initialQuery = "") => set({ open: true, initialQuery }),
  hide: () => set({ open: false, initialQuery: "" }),
  toggle: () => set((s) => (s.open ? { open: false, initialQuery: "" } : { open: true, initialQuery: "" })),
}));

type PaletteCategory = "actions" | "views" | "threads" | "projects";

interface PaletteItem {
  id: string;
  category: PaletteCategory;
  label: string;
  detail?: string;
  keywords: string;
  icon: LucideIcon;
  shortcut?: string;
  run: () => void;
}

function KbdBadge({ combo }: { combo: string }) {
  const caps = formatKeybindingCaps(combo);
  if (caps.length === 0) return null;
  return (
    <span className="ml-auto inline-flex shrink-0 items-center gap-1" aria-hidden>
      {caps.map((cap, idx) => (
        <kbd
          key={`${cap}-${idx}`}
          className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-border bg-secondary/80 px-1.5 font-sans text-[11px] font-medium text-muted-foreground"
        >
          {cap}
        </kbd>
      ))}
    </span>
  );
}

function matchesQuery(item: PaletteItem, needle: string): boolean {
  if (!needle) return true;
  const haystack = `${item.label} ${item.detail ?? ""} ${item.keywords}`.toLowerCase();
  return needle.split(/\s+/).every((part) => haystack.includes(part));
}

export function GlobalCommandPalette() {
  const t = useT();
  const open = useCommandPaletteStore((s) => s.open);
  const initialQuery = useCommandPaletteStore((s) => s.initialQuery);
  const hide = useCommandPaletteStore((s) => s.hide);
  const toggle = useCommandPaletteStore((s) => s.toggle);

  const overrides = useKeybindingsStore((s) => s.overrides);
  const hydrate = useKeybindingsStore((s) => s.hydrate);
  const loaded = useKeybindingsStore((s) => s.loaded);

  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const setSurface = useHomeStore((s) => s.setSurface);
  const activateWorkspace = useIdeProjectsStore((s) => s.activateWorkspace);
  const setSpotlight = useIdeSidePanelStore((s) => s.setSpotlight);

  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [panes, setPanes] = useState<WorkspacePaneRow[]>([]);
  const [workspaces, setWorkspaces] = useState<ProjectWorkspace[]>([]);

  const inputRef = useRef<HTMLInputElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  // Hydrate persisted overrides once on shell mount.
  useEffect(() => {
    if (!loaded) {
      void hydrate();
    }
  }, [loaded, hydrate]);

  // Global keyboard listener for Cmd/Ctrl+K (or user's custom override).
  const paletteCombo = effectiveKeybinding("command_palette", overrides);
  const newChatCombo = effectiveKeybinding("new_chat", overrides);
  const ideCombo = effectiveKeybinding("open_agentic_ide", overrides);
  const settingsCombo = effectiveKeybinding("open_settings", overrides);

  useEffect(() => {
    if (!paletteCombo) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.repeat) return;
      if (document.querySelector('[data-keybind-recording="true"]')) return;
      if (!eventMatchesKeybinding(event, paletteCombo)) return;
      if (isBareKeybinding(paletteCombo) && isTextEntryTarget(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
      toggle();
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [paletteCombo, toggle]);

  // Sync query, focus management, and lazy IDE data load when palette opens.
  useEffect(() => {
    if (!open) {
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected && typeof prev.focus === "function") {
        prev.focus({ preventScroll: true });
      }
      return;
    }

    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setQuery(initialQuery);
    setActiveIndex(0);
    window.requestAnimationFrame(() => inputRef.current?.focus());

    let alive = true;
    fetchWorkspacePanes()
      .then((res) => {
        if (alive) setPanes((res.panes ?? []).filter((p) => !p.archived));
      })
      .catch(() => {
        if (alive) setPanes([]);
      });
    fetchIdeProjects()
      .then((res) => {
        if (!alive) return;
        const openWorkspaces = (res.projects ?? []).flatMap((project) =>
          (project.workspaces ?? []).filter((ws) => ws.status === "open"),
        );
        setWorkspaces(openWorkspaces.sort((a, b) => b.last_active_at - a.last_active_at));
      })
      .catch(() => {
        if (alive) setWorkspaces([]);
      });

    return () => {
      alive = false;
    };
  }, [open, initialQuery]);

  const close = useCallback(() => {
    hide();
    setQuery("");
  }, [hide]);

  const navigateTo = useCallback(
    (section: SectionId, surface?: "chat" | "voice") => {
      if (surface) setSurface(surface);
      setActiveSection(section);
      close();
    },
    [setSurface, setActiveSection, close],
  );

  const allItems = useMemo<PaletteItem[]>(() => {
    const actions: PaletteItem[] = [
      {
        id: "action:new-chat",
        category: "actions",
        label: t("command_palette.actions.new_chat"),
        keywords: "new chat conversation start message",
        icon: MessageSquarePlus,
        shortcut: newChatCombo,
        run: () => navigateTo("chats", "chat"),
      },
      {
        id: "action:open-ide",
        category: "actions",
        label: t("command_palette.actions.open_ide"),
        keywords: "agentic ide code terminal workspace threads",
        icon: PaneGridIcon,
        shortcut: ideCombo,
        run: () => navigateTo("agentic-ide"),
      },
      {
        id: "action:open-settings",
        category: "actions",
        label: t("command_palette.actions.open_settings"),
        keywords: "settings preferences configuration options",
        icon: Settings,
        shortcut: settingsCombo,
        run: () => navigateTo("settings"),
      },
      {
        id: "action:open-shortcuts",
        category: "actions",
        label: t("command_palette.actions.open_shortcuts"),
        keywords: "keybindings shortcuts hotkeys keyboard remap",
        icon: Keyboard,
        run: () => navigateTo("shortcuts"),
      },
      {
        id: "action:open-quick-switcher",
        category: "actions",
        label: t("command_palette.actions.open_quick_switcher"),
        keywords: "quick switcher spotlight search jump",
        icon: Search,
        run: () => {
          close();
          useQuickSwitcher.getState().show();
        },
      },
    ];

    const views: PaletteItem[] = [
      {
        id: "view:chat",
        category: "views",
        label: t("command_palette.views.chat"),
        keywords: "chat home messages",
        icon: ChatIcon,
        run: () => navigateTo("chats", "chat"),
      },
      {
        id: "view:voice",
        category: "views",
        label: t("command_palette.views.voice"),
        keywords: "voice call talk speak",
        icon: VoiceIcon,
        run: () => navigateTo("chats", "voice"),
      },
      {
        id: "view:agentic-ide",
        category: "views",
        label: t("command_palette.views.agentic_ide"),
        keywords: "agentic ide coding agents terminal panes",
        icon: PaneGridIcon,
        run: () => navigateTo("agentic-ide"),
      },
      {
        id: "view:memory",
        category: "views",
        label: t("command_palette.views.memory"),
        keywords: "memory wiki notes knowledge",
        icon: WikiIcon,
        run: () => navigateTo("memory"),
      },
      {
        id: "view:settings",
        category: "views",
        label: t("command_palette.views.settings"),
        keywords: "settings preferences config",
        icon: Settings,
        run: () => navigateTo("settings"),
      },
    ];

    const threadItems: PaletteItem[] = panes.slice(0, 8).map((pane) => ({
      id: `thread:${pane.workspace_id}:${pane.name}`,
      category: "threads",
      label: pane.recap || pane.last_prompt || pane.display_name || pane.key,
      detail: pane.workspace_name || pane.key,
      keywords: `${pane.key} ${pane.display_name ?? ""} ${pane.workspace_name ?? ""}`,
      icon: Terminal,
      run: () => {
        showCodingGrid();
        activateWorkspace(pane.workspace_id);
        setSpotlight({ workspaceId: pane.workspace_id, pane: pane.name });
        close();
      },
    }));

    const projectItems: PaletteItem[] = workspaces.slice(0, 6).map((ws) => ({
      id: `project:${ws.id}`,
      category: "projects",
      label: ws.name,
      detail: ws.branch || ws.folder,
      keywords: `${ws.name} ${ws.folder} ${ws.branch ?? ""}`,
      icon: FolderGit2,
      run: () => {
        activateWorkspace(ws.id);
        showCodingGrid();
        close();
      },
    }));

    return [...actions, ...views, ...threadItems, ...projectItems];
  }, [
    t,
    newChatCombo,
    ideCombo,
    settingsCombo,
    panes,
    workspaces,
    navigateTo,
    close,
    activateWorkspace,
    setSpotlight,
  ]);

  const trimmed = query.trimStart();
  const commandMode = trimmed.startsWith(">");
  const needle = (commandMode ? trimmed.slice(1) : trimmed).trim().toLowerCase();

  const filtered = useMemo(() => {
    const pool = commandMode ? allItems.filter((item) => item.category === "actions") : allItems;
    return pool.filter((item) => matchesQuery(item, needle));
  }, [allItems, commandMode, needle]);

  const safeIndex = filtered.length === 0 ? 0 : Math.min(activeIndex, filtered.length - 1);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    const el = itemRefs.current[safeIndex];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "nearest" });
    }
  }, [safeIndex]);

  const onDialogKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filtered.length > 0) setActiveIndex((idx) => (idx + 1) % filtered.length);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filtered.length > 0) setActiveIndex((idx) => (idx - 1 + filtered.length) % filtered.length);
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      const target = filtered[safeIndex];
      if (target) target.run();
    }
  };

  if (!open) return null;

  const categories: readonly { id: PaletteCategory; labelKey: string }[] = [
    { id: "actions", labelKey: "command_palette.groups.actions" },
    { id: "threads", labelKey: "command_palette.groups.threads" },
    { id: "projects", labelKey: "command_palette.groups.projects" },
    { id: "views", labelKey: "command_palette.groups.views" },
  ];

  // Group filtered items while preserving a single flat index for keyboard navigation.
  const orderedGroups = categories
    .map((cat) => ({
      ...cat,
      items: filtered.filter((item) => item.category === cat.id),
    }))
    .filter((group) => group.items.length > 0);

  const flatOrder = orderedGroups.flatMap((g) => g.items);
  const activeItem = flatOrder[safeIndex];

  return (
    <div
      className="fixed inset-0 z-[95] flex items-start justify-center bg-scrim/40 pt-[14vh] backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t("command_palette.title")}
        data-testid="global-command-palette"
        onKeyDown={onDialogKeyDown}
        className={cn(
          "flex w-[min(640px,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-border",
          "bg-popover text-popover-foreground shadow-float",
        )}
      >
        <div className="flex items-center gap-2.5 border-b border-border px-4">
          {commandMode ? (
            <ChevronRight className="h-5 w-5 shrink-0 text-accent" aria-hidden />
          ) : (
            <CommandIcon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          )}
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="global-command-palette-list"
            aria-activedescendant={activeItem ? `palette-opt-${activeItem.id}` : undefined}
            data-testid="global-command-palette-input"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("command_palette.placeholder")}
            className="h-12 flex-1 bg-transparent text-base text-foreground outline-none placeholder:text-muted-foreground"
          />
          {commandMode && (
            <span
              data-testid="global-command-palette-mode-badge"
              className="rounded-md bg-accent/15 px-2 py-0.5 text-xs font-medium text-accent"
            >
              {t("command_palette.command_mode_badge")}
            </span>
          )}
        </div>

        <div
          id="global-command-palette-list"
          role="listbox"
          className="max-h-[min(26rem,58dvh)] overflow-y-auto p-2 scrollbar-jarvis"
        >
          {flatOrder.length === 0 ? (
            <p
              data-testid="global-command-palette-empty"
              className="px-3 py-8 text-center text-sm text-muted-foreground"
            >
              {t("command_palette.empty")}
            </p>
          ) : (
            orderedGroups.map((group) => (
              <div key={group.id} className="mb-1.5 last:mb-0">
                <p className="px-2.5 pb-1 pt-2 text-xs font-medium text-muted-foreground">
                  {t(group.labelKey)}
                </p>
                {group.items.map((item) => {
                  const idx = flatOrder.indexOf(item);
                  const isActive = idx === safeIndex;
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.id}
                      id={`palette-opt-${item.id}`}
                      ref={(node) => {
                        itemRefs.current[idx] = node;
                      }}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      data-testid={`palette-item-${item.id}`}
                      data-active={isActive ? "true" : "false"}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => item.run()}
                      className={cn(
                        "flex h-10 w-full items-center gap-3 rounded-lg px-2.5 text-left text-sm transition-colors",
                        isActive
                          ? "bg-accent text-accent-foreground"
                          : "text-foreground hover:bg-secondary",
                      )}
                    >
                      <span
                        className={cn(
                          "grid h-6 w-6 shrink-0 place-items-center rounded-md",
                          isActive
                            ? "bg-white/20 text-accent-foreground"
                            : "bg-secondary text-muted-foreground",
                        )}
                      >
                        <Icon className="h-3.5 w-3.5" aria-hidden />
                      </span>
                      <span className="min-w-0 truncate font-medium">{item.label}</span>
                      {item.detail && (
                        <span
                          className={cn(
                            "truncate text-xs",
                            isActive ? "text-accent-foreground/80" : "text-muted-foreground",
                          )}
                        >
                          {item.detail}
                        </span>
                      )}
                      {item.shortcut && <KbdBadge combo={item.shortcut} />}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-2 text-xs text-muted-foreground">
          <span>{t("command_palette.hint_prefix")}</span>
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <kbd className="rounded border border-border px-1 font-sans">↑↓</kbd>
              {t("command_palette.hint_navigate")}
            </span>
            <span className="inline-flex items-center gap-1">
              <kbd className="rounded border border-border px-1 font-sans">↵</kbd>
              {t("command_palette.hint_select")}
            </span>
            <span className="inline-flex items-center gap-1">
              <kbd className="rounded border border-border px-1 font-sans">Esc</kbd>
              {t("command_palette.hint_close")}
            </span>
          </div>
        </footer>
      </div>
    </div>
  );
}
