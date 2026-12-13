import { ComposerSpeed } from "./ComposerSpeed";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Eye, EyeOff, MoreHorizontal, RotateCcw, Star } from "lucide-react";

import { Combobox, type ComboboxGroup, type ComboboxOption } from "@/components/ui/combobox";
import { useT } from "@/i18n";
import { applyOrder, moveBeside, reorderShown, useFavoriteModels, useModelOrder, type DropSide } from "@/lib/modelPreferences";
import { orderBy, useProviderOrder } from "@/lib/providerOrder";
import { cn } from "@/lib/utils";
import { modelAccessFamily, preferredModelAccess, useModelAccess, type ModelAccess } from "@/lib/modelAccess";
import { ModelAccessSwitch } from "@/components/providers/ModelAccessSwitch";
import { useAgentRailPreferences } from "./agentRailPreferences";

/**
 * The front page's brain pick: which provider and which model answer.
 *
 * The open panel has two columns. On the left a rail with one mark per
 * offered provider (plus a star for the models a person keeps reaching for);
 * on the right a search box and the models of the provider picked in the
 * rail, each row saying whose model it is under its name. Typing searches
 * every provider at once, so the rail is for browsing and never hides a
 * model from someone who knows its name.
 *
 * Each model has a star, and its row can be dragged to another place. A
 * starred earlier version leaves the "older models" fold. On the front page
 * the rail's star is a tab with the starred models. In the IDE it is a filter:
 * the starred agents and those with a starred model, each showing only its
 * starred models, or all of them when the agent has none starred.
 *
 * It opens on the provider that is answering now, so the current model is
 * one glance away. Stars and order live in this browser only — a convenience,
 * not a setting (`lib/modelPreferences`).
 */

export interface BrainSection {
  id: string;
  family?: string;
  access?: ModelAccess;
  label: string;
  icon: ReactNode;
  /** The provider cannot be selected (connection or thread lock). */
  muted?: boolean;
  /** A CLI's installation status is independent of its login or thread lock. */
  installed?: boolean | null;
  /** Drawn above the provider's models while it is not connected: how to connect it. */
  connect?: ReactNode;
}

// "Use a free local model" — loaded only when the panel offers it.
const LocalModelQuickstart = lazy(() => import("@/components/onboarding/localModel/LocalModelQuickstart"));

/** The provider the one-click local model sets up. */
const LOCAL_SECTION = "ollama";

const FAVORITES = "favorites";
const EMPTY_STRINGS: readonly string[] = [];
export function ComposerBrainPicker({
  value,
  groups,
  sections,
  currentSection,
  onChange,
  ariaLabel,
  fallbackLabel,
  searchPlaceholder,
  triggerPrefix,
  disabled,
  title,
  className,
  chevron = true,
  testId = "composer-model",
  onLocalModelReady,
  onBrowse,
  onOpen,
  agentRail = false,
}: {
  value: string;
  /** One group per provider, its id equal to that provider's section id. */
  groups: ComboboxGroup[];
  sections: BrainSection[];
  /** The section the panel opens on — the provider answering now. */
  currentSection: string;
  onChange: (value: string) => void;
  ariaLabel: string;
  fallbackLabel: string;
  searchPlaceholder: string;
  triggerPrefix?: ReactNode;
  disabled?: boolean;
  title?: string;
  className?: string;
  chevron?: boolean;
  /** Lands on the trigger; the panel gets `${testId}-panel`. */
  testId?: string;
  /**
   * Offers "Use a free local model" while the local provider is browsed or
   * nothing is connected yet; called with the model once it answers.
   */
  onLocalModelReady?: (model: string) => void;
  /**
   * Called with a provider's id when its page is shown, so a provider that
   * lists its models live (Ollama, OpenRouter) can fetch them. Without it a
   * browsed provider that is not the current one shows no models.
   */
  onBrowse?: (sectionId: string) => void;
  /** Called each time the panel opens, so the lists can be read again. */
  onOpen?: () => void;
  /** The IDE's rail filters and manages whole agents. */
  agentRail?: boolean;
}) {
  const t = useT();
  const [favorites, toggleFavorite, saveFavorites] = useFavoriteModels();
  const { order: modelOrder, save: saveModelOrder, reset: resetModelOrder } = useModelOrder();
  const [section, setSectionState] = useState(currentSection);
  const prefFavoritesOnly = useAgentRailPreferences((s) => (agentRail ? s.favoritesOnly : false));
  const prefFavorites = useAgentRailPreferences((s) => (agentRail ? s.favorites : EMPTY_STRINGS));
  const prefHidden = useAgentRailPreferences((s) => (agentRail ? s.hidden : EMPTY_STRINGS));
  const [showHidden, setShowHidden] = useState(false);
  const [actions, setActions] = useState<{ family: string; anchor: HTMLButtonElement; top: number } | null>(null);
  const actionsRef = useRef<HTMLDivElement>(null);
  const setSection = useCallback(
    (next: string) => {
      setSectionState(next);
      if (next !== FAVORITES) onBrowse?.(next);
    },
    [onBrowse],
  );
  const [access, rememberAccess] = useModelAccess();
  const [providerOrder, moveProvider] = useProviderOrder();
  const families = useMemo(() => {
    const byFamily = new Map<string, BrainSection[]>();
    for (const entry of orderBy(sections, (s) => s.id, providerOrder)) {
      const family = modelAccessFamily(entry.family || entry.id);
      byFamily.set(family, [...(byFamily.get(family) ?? []), entry]);
    }
    return [...byFamily].map(([family, entries]) => {
      const options = entries.map((entry) => ({ ...entry, kind: entry.access ?? "api" as const, disabled: entry.muted }));
      const selected = preferredModelAccess(options, access[family])!;
      // Prefer the API row's company name over a subscription product's name.
      const brand = entries.find((entry) => entry.access === "api") ?? entries[0];
      const cli = entries.filter((entry) => typeof entry.installed === "boolean");
      const uninstalled = cli.length > 0 && cli.every((entry) => entry.installed === false);
      return { family, entries, options, selected, brand, uninstalled };
    });
  }, [sections, providerOrder, access]);
  const favoritesOnly = agentRail && prefFavoritesOnly && !showHidden;
  const hasHidden = agentRail && families.some(({ family }) => prefHidden.includes(family));
  // The providers with at least one starred model.
  const withStars = useMemo(() => new Set(groups
    .filter((group) => [...group.options, ...(group.more?.options ?? [])].some(({ value: model }) => favorites.includes(model)))
    .map((group) => group.id)), [groups, favorites]);
  const railFamilies = useMemo(() => {
    if (!agentRail) return families;
    return families.filter(({ family, entries }) => showHidden
      ? prefHidden.includes(family)
      : !prefHidden.includes(family)
        && (!favoritesOnly || prefFavorites.includes(family) || entries.some(({ id }) => withStars.has(id))))
      .sort((a, b) => Number(a.uninstalled) - Number(b.uninstalled));
  }, [agentRail, families, showHidden, favoritesOnly, prefHidden, prefFavorites, withStars]);
  const activeFamily = railFamilies.find((entry) => entry.entries.some((s) => s.id === section)) ?? railFamilies[0];
  const activeSection = activeFamily?.selected.id;
  const activeConnect = activeFamily?.selected.connect;
  // The one-click local model: on the local provider's own page, or anywhere
  // while nothing at all is connected (every row greyed).
  const offerLocal =
    Boolean(onLocalModelReady) &&
    (activeFamily?.entries.some((entry) => entry.id === LOCAL_SECTION) || sections.every((entry) => entry.muted));

  // Every row carries its star and stands where the person put it; a starred
  // earlier version stands with the current models.
  const starred = useMemo<ComboboxGroup[]>(() => {
    const withStar = (option: ComboboxOption): ComboboxOption => {
      const on = favorites.includes(option.value);
      const label = on ? t("agent_chat.favorite_remove") : t("agent_chat.favorite_add");
      return {
        ...option,
        trailing: (
          <button
            type="button"
            aria-label={label}
            aria-pressed={on}
            title={label}
            data-testid="composer-model-star"
            onClick={(event) => {
              event.stopPropagation();
              toggleFavorite(option.value);
            }}
            className={cn(
              "-my-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md transition-colors hover:bg-sheen/[0.08]",
              on ? "text-warning" : "text-faint-foreground hover:text-foreground",
            )}
          >
            <Star className={cn("h-3.5 w-3.5", on && "fill-current")} aria-hidden />
          </button>
        ),
      };
    };
    return groups.map((group) => {
      const older = group.more?.options ?? [];
      const lineup = [...group.options, ...older.filter((option) => favorites.includes(option.value))];
      const folded = older.filter((option) => !favorites.includes(option.value));
      const byValue = new Map(lineup.map((option) => [option.value, option]));
      return {
        ...group,
        options: applyOrder([...byValue.keys()], modelOrder[group.id]).map((model) => withStar(byValue.get(model)!)),
        more: group.more && folded.length ? { ...group.more, options: folded.map(withStar) } : undefined,
      };
    });
  }, [groups, favorites, toggleFavorite, modelOrder, t]);

  const railGroups = useMemo(() => {
    const ids = new Set(railFamilies.flatMap(({ entries }) => entries.map(({ id }) => id)));
    // A starred agent without a starred model shows all of them.
    const whole = new Set(railFamilies.filter(({ family }) => prefFavorites.includes(family))
      .flatMap(({ entries }) => entries.map(({ id }) => id)).filter((id) => !withStars.has(id)));
    return starred.filter(({ id }) => ids.has(id)).map((group) => favoritesOnly && !whole.has(group.id)
      ? { ...group, options: group.options.filter((option) => favorites.includes(option.value)), more: undefined }
      : group);
  }, [railFamilies, starred, favoritesOnly, withStars, favorites, prefFavorites]);

  const browseGroups = useMemo<ComboboxGroup[]>(() => {
    if (!agentRail && section === FAVORITES) {
      const all = starred.flatMap((group) => [...group.options, ...(group.more?.options ?? [])]);
      const options = favorites
        .map((fav) => all.find((option) => option.value === fav))
        .filter((option): option is NonNullable<typeof option> => Boolean(option));
      return options.length ? [{ id: FAVORITES, options }] : [];
    }
    const own = railGroups.find((group) => group.id === activeSection) ?? railGroups[0];
    if (!own) return [];
    // The connect row above says why these rows are off; a search result still says it itself.
    const plain = (option: ComboboxOption): ComboboxOption => (activeConnect ? { ...option, hint: undefined } : option);
    // The rail already names the provider, so its group needs no heading.
    return [{
      ...own,
      label: undefined,
      options: own.options.map(plain),
      more: own.more && { ...own.more, options: own.more.options.map(plain) },
    }];
  }, [agentRail, section, activeSection, activeConnect, starred, railGroups, favorites]);

  function reorder(groupId: string, model: string, target: string, side: DropSide) {
    const valuesOf = (list: ComboboxGroup[]) => list.find((group) => group.id === groupId)?.options.map((option) => option.value) ?? [];
    const shown = moveBeside(valuesOf(browseGroups), model, target, side);
    if (groupId === FAVORITES) saveFavorites(reorderShown(favorites, shown));
    else saveModelOrder(groupId, reorderShown(valuesOf(starred), shown));
  }

  const onOpenChange = useCallback(
    (open: boolean) => {
      if (open) {
        setSection(sections.some((s) => s.id === currentSection) ? currentSection : (sections[0]?.id ?? ""));
        onOpen?.();
      } else { setShowHidden(false); setActions(null); }
    },
    [sections, currentSection, setSection, onOpen],
  );

  useEffect(() => {
    if (!actions) return;
    actionsRef.current?.querySelector("button")?.focus({ preventScroll: true });
    const dismiss = (event: PointerEvent) => {
      if (!actionsRef.current?.contains(event.target as Node)) setActions(null);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [actions]);

  function openActions(family: string, anchor: HTMLButtonElement) {
    const panel = anchor.closest("[data-combobox-panel]");
    const bounds = panel?.getBoundingClientRect();
    const top = bounds ? Math.max(4, Math.min(anchor.getBoundingClientRect().top - bounds.top, bounds.height - 150)) : 4;
    setActions({ family, anchor, top });
  }

  function finishActions(anchor: HTMLButtonElement, restoreAnchor: boolean) {
    if (restoreAnchor && anchor.isConnected) anchor.focus({ preventScroll: true });
    else anchor.closest("[data-combobox-panel]")?.querySelector("input")?.focus({ preventScroll: true });
    setActions(null);
  }

  const actionFamily = railFamilies.find(({ family }) => family === actions?.family);
  const actionRow = "flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-xs text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";
  const rail = (
    <>
    <div
      role="toolbar"
      aria-orientation="vertical"
      aria-label={t("agent_chat.pick_provider")}
      data-testid="composer-model-rail"
      className="scrollbar-jarvis flex w-12 shrink-0 flex-col gap-1 overflow-y-auto border-r border-border bg-sheen/[0.03] p-1.5"
    >
      <RailButton
        active={agentRail ? favoritesOnly : section === FAVORITES}
        label={t(agentRail ? "ide_threads.favorite_agents" : "agent_chat.favorites")}
        onSelect={() => {
          if (!agentRail) setSection(FAVORITES);
          else {
            setShowHidden(false);
            if (!showHidden || !prefFavoritesOnly) useAgentRailPreferences.getState().toggleFilter();
          }
        }}
        testId="composer-model-rail-favorites"
      >
        <Star className={cn("h-4 w-4", (!agentRail || favoritesOnly) && "fill-current")} aria-hidden />
      </RailButton>
      <span className="mx-1 my-0.5 border-b border-border" aria-hidden />
      {railFamilies.map(({ family, entries, brand: s, uninstalled }, index) => (
        <RailButton
          key={family}
          reorder={favoritesOnly || showHidden ? undefined : {
            id: s.id,
            onMove: (dragged, target) => moveProvider(railFamilies.map((o) => o.brand.id), dragged, target),
            onStep: (step) => {
              const target = railFamilies[index + step];
              if (target) moveProvider(railFamilies.map((o) => o.brand.id), s.id, target.brand.id);
            },
          }}
          active={section !== FAVORITES && activeFamily?.family === family}
          label={agentRail && uninstalled ? `${s.label} · ${t("agent_chat.provider_not_installed")}` : s.label}
          muted={agentRail && entries.some((entry) => entry.installed != null) ? uninstalled : entries.every((entry) => entry.muted)}
          onActions={agentRail ? (anchor) => openActions(family, anchor) : undefined}
          onSelect={() => setSection(s.id)}
          testId={`composer-model-rail-${s.id}`}
        >
          <span className={cn("inline-flex scale-[1.3]", agentRail && uninstalled && "grayscale")}>{s.icon}</span>
          {agentRail && !favoritesOnly && !showHidden && prefFavorites.includes(family) &&
            <Star className="absolute right-0 top-0 h-2.5 w-2.5 fill-current text-warning" aria-hidden />}
        </RailButton>
      ))}
      {agentRail && activeFamily && <RailButton active={Boolean(actions)} label={t("ide_threads.agent_picker_actions")}
        onSelect={(anchor) => openActions(activeFamily.family, anchor)} testId="composer-model-rail-actions">
        <MoreHorizontal className="h-4 w-4" aria-hidden />
      </RailButton>}
      {hasHidden && <RailButton active={showHidden} label={t("ide_threads.hidden_agents")}
        onSelect={() => setShowHidden(!showHidden)} testId="composer-model-rail-hidden">
        <Eye className="h-4 w-4" aria-hidden />
      </RailButton>}
    </div>
    {actions && actionFamily && <div ref={actionsRef} role="group" aria-label={actionFamily.brand.label}
      className="absolute left-[3.25rem] z-[1] max-h-[calc(100%-8px)] max-w-[calc(100%-3.5rem)] overflow-y-auto rounded-md border border-border-strong bg-popover p-1 shadow-float"
      style={{ top: actions.top }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setActions(null);
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation();
        finishActions(actions.anchor, true);
      }}>
      <p className="px-2 py-1 text-xs text-muted-foreground">{actionFamily.brand.label}</p>
      {!showHidden && <button type="button" className={actionRow} onClick={() => {
        const wasFavorite = prefFavorites.includes(actions.family);
        finishActions(actions.anchor, !favoritesOnly || !wasFavorite);
        useAgentRailPreferences.getState().toggleFavorite(actions.family);
      }}>
        <Star className="h-3.5 w-3.5 shrink-0" aria-hidden />
        {t(prefFavorites.includes(actions.family) ? "agent_chat.favorite_remove" : "agent_chat.favorite_add")}
      </button>}
      <button type="button" className={actionRow} onClick={() => {
        finishActions(actions.anchor, false);
        if (showHidden && railFamilies.length === 1) setShowHidden(false);
        useAgentRailPreferences.getState().toggleHidden(actions.family);
      }}>
        {showHidden ? <Eye className="h-3.5 w-3.5 shrink-0" aria-hidden /> : <EyeOff className="h-3.5 w-3.5 shrink-0" aria-hidden />}
        {t(showHidden ? "ide_threads.restore_agent" : "ide_threads.hide_agent")}
      </button>
      {actionFamily.entries.some(({ id }) => modelOrder[id]) && <button type="button" className={actionRow} onClick={() => {
        finishActions(actions.anchor, true);
        resetModelOrder(actionFamily.entries.map(({ id }) => id));
      }}>
        <RotateCcw className="h-3.5 w-3.5 shrink-0" aria-hidden />
        {t("agent_chat.model_order_reset")}
      </button>}
    </div>}
    </>
  );

  return (
    <>
    <span className={cn("inline-flex min-w-0 items-center", className)} title={title}>
      <Combobox
        value={value}
        groups={starred}
        browseGroups={browseGroups}
        searchGroups={agentRail ? railGroups : undefined}
        tabWithinPanel={agentRail}
        browseHeader={section !== FAVORITES && activeFamily ? <>
          <ModelAccessSwitch
            options={activeFamily.options} value={activeFamily.selected.kind}
            onChange={(kind) => rememberAccess(activeFamily.family, kind)} />
          {activeConnect}
          {offerLocal && (
            <Suspense fallback={null}>
              <LocalModelQuickstart compact className="m-2" onReady={(plan) => onLocalModelReady?.(plan.model)} />
            </Suspense>
          )}
        </> : undefined}
        aside={rail}
        onReorder={reorder}
        reorderLabel={t("agent_chat.model_reorder")}
        onOpenChange={onOpenChange}
        onChange={(next) => {
          const chosen = sections.find((entry) => groups.some((group) => group.id === entry.id
            && [...group.options, ...(group.more?.options ?? [])].some((option) => option.value === next)));
          if (chosen?.access) rememberAccess(chosen.family || chosen.id, chosen.access);
          onChange(next);
        }}
        ariaLabel={ariaLabel}
        fallbackLabel={fallbackLabel}
        searchPlaceholder={searchPlaceholder}
        emptyLabel={
          favoritesOnly && railFamilies.length === 0
            ? t("ide_threads.favorite_agents_empty")
            : section === FAVORITES && favorites.length === 0
            ? t("agent_chat.favorites_empty")
            : t("agent_chat.no_models")
        }
        disabled={disabled}
        testId={testId}
        triggerHint={false}
        triggerIcon={false}
        triggerPrefix={triggerPrefix}
        chevron={chevron}
        panelMinWidth={360}
        className={COMPOSER_CONTROL_CLASS}
      />
    </span>
    {!agentRail && <ComposerSpeed />}
    </>
  );
}

/** The drag payload a rail mark carries: the provider id it stands for. */
const RAIL_DRAG = "application/x-jarvis-provider";

export interface RailReorder {
  id: string;
  /** Drop `dragged` onto this mark's place. */
  onMove: (dragged: string, target: string) => void;
  /** Alt+Arrow: one place up (-1) or down (+1). */
  onStep: (step: -1 | 1) => void;
}

export function RailButton({
  active,
  label,
  muted = false,
  onSelect,
  testId,
  reorder,
  onActions,
  children,
}: {
  active: boolean;
  label: string;
  muted?: boolean;
  onSelect: (anchor: HTMLButtonElement) => void;
  testId: string;
  /** Lets the mark be dragged (or Alt+Arrowed) to another place on the rail. */
  reorder?: RailReorder;
  onActions?: (anchor: HTMLButtonElement) => void;
  children: ReactNode;
}) {
  const [dropTarget, setDropTarget] = useState(false);
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={active}
      title={label}
      data-testid={testId}
      onContextMenu={onActions && ((event) => {
        event.preventDefault();
        onActions(event.currentTarget);
      })}
      draggable={Boolean(reorder)}
      onDragStart={(event) => {
        if (!reorder) return;
        event.dataTransfer.setData(RAIL_DRAG, reorder.id);
        event.dataTransfer.effectAllowed = "move";
      }}
      onDragOver={(event) => {
        if (!reorder || !event.dataTransfer.types.includes(RAIL_DRAG)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        setDropTarget(true);
      }}
      onDragLeave={() => setDropTarget(false)}
      onDrop={(event) => {
        setDropTarget(false);
        const dragged = event.dataTransfer.getData(RAIL_DRAG);
        if (!reorder || !dragged) return;
        event.preventDefault();
        reorder.onMove(dragged, reorder.id);
      }}
      onKeyDown={(event) => {
        if (onActions && (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10"))) {
          event.preventDefault();
          event.stopPropagation();
          onActions(event.currentTarget);
          return;
        }
        if (!reorder || !event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
        event.preventDefault();
        event.stopPropagation();
        reorder.onStep(event.key === "ArrowUp" ? -1 : 1);
      }}
      onClick={(event) => {
        onSelect(event.currentTarget);
        // Back to the search box, so typing right after a rail click searches.
        event.currentTarget
          .closest("[data-combobox-panel]")
          ?.querySelector<HTMLInputElement>("input")
          ?.focus({ preventScroll: true });
      }}
      className={cn(
        "relative flex aspect-square w-full shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sheen/[0.08] hover:text-foreground",
        active && "bg-sheen/[0.06] text-foreground",
        muted && "opacity-50",
        dropTarget && "ring-1 ring-border-strong",
      )}
    >
      {active && (
        <span
          aria-hidden
          className="absolute -right-1.5 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-l-full bg-accent"
        />
      )}
      {children}
    </button>
  );
}

/**
 * The look every pick on the composer's bottom row shares: a borderless,
 * medium-weight word with a quiet chevron that lifts on hover.
 */
export const COMPOSER_CONTROL_CLASS =
  "h-8 w-auto max-w-[240px] gap-1.5 rounded-lg border-transparent bg-transparent px-2 py-0 text-sm font-medium text-foreground/80 shadow-none hover:border-transparent hover:bg-secondary hover:text-foreground focus-visible:ring-1 aria-expanded:bg-secondary aria-expanded:text-foreground aria-expanded:ring-0 [&>svg:last-child]:h-3.5 [&>svg:last-child]:w-3.5";
