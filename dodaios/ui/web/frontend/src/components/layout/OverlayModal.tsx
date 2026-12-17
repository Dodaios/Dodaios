import * as Dialog from "@radix-ui/react-dialog";
import { Search, X } from "lucide-react";
import { useCallback, useEffect, useRef, type ReactNode } from "react";

import { isTourEvent } from "@/components/onboarding/tourEvents";
import { isComboboxPanelEvent } from "@/components/ui/combobox";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

const NESTED_MODAL_SELECTOR = [
  '[aria-modal="true"]',
  '[role="menu"]',
  '[role="listbox"]',
  "[data-combobox-panel]",
  '[data-testid="rail-notices-panel"]',
  '[data-testid="update-panel"]',
  '[data-testid="hover-card"]',
].join(",");

/**
 * Centered floating overlay modal over a dimmed backdrop, shared by both
 * Settings and Plugins so they open with the exact same proportions, top bar,
 * backdrop scrim, and dismissal behaviour (× button, backdrop click, Escape).
 *
 * Uses a flexbox centering wrapper instead of CSS `transform` on `Dialog.Content`:
 * a transform would turn the dialog into the containing block of any nested
 * `position: fixed` layer (image previews, credential dialogs) and trap them
 * inside the modal box instead of covering the window.
 *
 * Starts at `top-8` below the 32 px desktop window caption so minimize, maximize,
 * drag, and back/forward controls stay unobstructed and live.
 */
export function OverlayModal({
  title,
  headerActions,
  onClose,
  children,
  testId,
  closeTestId,
  dataAttributes,
  initialFocusSelector,
  openerSelector,
  fallbackFocusSelector,
  shouldBlockEscape,
  className,
}: {
  title: string;
  headerActions?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  testId: string;
  closeTestId?: string;
  /** Extra `data-*` attributes forwarded onto the dialog content element. */
  dataAttributes?: Record<string, string>;
  /** Optional selector inside the dialog to receive initial focus on open. */
  initialFocusSelector?: string;
  /** Prefer the actual trigger if focus moved while a lazy dialog loaded. */
  openerSelector?: string;
  /** Fallback element selector to focus on close if the opener is gone. */
  fallbackFocusSelector?: string;
  /** Return true when a nested control inside the modal owns Escape. */
  shouldBlockEscape?: (event: KeyboardEvent, container: HTMLDivElement | null) => boolean;
  className?: string;
}) {
  const t = useT();
  const contentRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<Element | null>(document.activeElement);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const hasNestedOverlay = useCallback(() => {
    const node = contentRef.current;
    if (!node) return false;
    // Check inside the modal AND document-level portals opened by inner views
    // (excluding our own Dialog.Content which also has role="dialog").
    if (node.querySelector('[aria-modal="true"]')) return true;
    const modals = document.querySelectorAll('[aria-modal="true"]');
    for (const modal of modals) {
      if (modal !== node && !modal.contains(node)) return true;
    }
    return false;
  }, []);

  const nestedOwnsEvent = useCallback(
    (event: Event) =>
      isComboboxPanelEvent(event) ||
      (event.target instanceof Element &&
        event.target.closest('[data-testid="window-caption"]') != null) ||
      hasNestedOverlay() ||
      isTourEvent(event),
    [hasNestedOverlay],
  );

  // Also listen for Escape on `document` in capture phase? No — Radix already
  // handles Escape on `Dialog.Content` AND `document` when focus is inside.
  // Keep focus restoration deterministic even if closed programmatically.
  useEffect(() => {
    const node = contentRef.current;
    if (!node || !initialFocusSelector) return;
    const target = node.querySelector<HTMLElement>(initialFocusSelector);
    target?.focus({ preventScroll: true });
  }, [initialFocusSelector]);

  const restoreFocus = useCallback(() => {
    const previous = (openerSelector ? document.querySelector<HTMLElement>(openerSelector) : null)
      ?? openerRef.current;
    const target =
      previous instanceof HTMLElement && previous.isConnected && previous !== document.body
        ? previous
        : (fallbackFocusSelector
            ? document.querySelector<HTMLElement>(fallbackFocusSelector)
            : null) ?? document.querySelector<HTMLElement>("main");
    if (!target) return;
    const needsTabIndex = target.tagName === "MAIN" && !target.hasAttribute("tabindex");
    if (needsTabIndex) target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
    if (needsTabIndex) target.removeAttribute("tabindex");
  }, [openerSelector, fallbackFocusSelector]);

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) onCloseRef.current();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay
          data-testid={`${testId}-backdrop`}
          className="fixed inset-x-0 bottom-0 top-8 z-40 bg-scrim/45 backdrop-blur-[2px] animate-in fade-in-0 duration-150 dark:bg-scrim/65"
        />
        <div
          data-testid={`${testId}-shell`}
          className="pointer-events-none fixed inset-x-0 bottom-0 top-8 z-40 flex items-center justify-center p-3 sm:p-6"
        >
          <Dialog.Content
            ref={contentRef}
            data-testid={testId}
            aria-describedby={undefined}
            {...dataAttributes}
            onOpenAutoFocus={(event) => {
              // Avoid auto-focusing the search input with a loud focus ring on
              // open unless the caller explicitly asked for a target.
              event.preventDefault();
              if (initialFocusSelector) {
                const target = contentRef.current?.querySelector<HTMLElement>(initialFocusSelector);
                if (target) {
                  target.focus({ preventScroll: true });
                  return;
                }
              }
              contentRef.current?.focus({ preventScroll: true });
            }}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              restoreFocus();
            }}
            onPointerDownOutside={(event) => {
              if (nestedOwnsEvent(event)) event.preventDefault();
            }}
            onFocusOutside={(event) => {
              if (nestedOwnsEvent(event)) event.preventDefault();
            }}
            onInteractOutside={(event) => {
              if (nestedOwnsEvent(event)) event.preventDefault();
            }}
            onEscapeKeyDown={(event) => {
              if (hasNestedOverlay()) {
                event.preventDefault();
                return;
              }
              const activeEl = document.activeElement;
              if (activeEl?.closest("[data-escape-local]")) {
                event.preventDefault();
                return;
              }
              const blockers = document.querySelectorAll(NESTED_MODAL_SELECTOR);
              for (const blocker of blockers) {
                if (blocker !== contentRef.current && !blocker.contains(contentRef.current)) {
                  event.preventDefault();
                  return;
                }
              }
              if (shouldBlockEscape?.(event, contentRef.current)) {
                event.preventDefault();
              }
            }}
            className={cn(
              "pointer-events-auto relative flex h-[min(700px,calc(100vh-76px))] w-[min(940px,calc(100vw-32px))] flex-col overflow-hidden rounded-2xl border border-border-strong/80 bg-background text-foreground shadow-float outline-none animate-in fade-in-0 duration-150 sm:w-[min(940px,calc(100vw-48px))]",
              className,
            )}
          >
            <header
              data-testid={`${testId}-header`}
              className="flex h-12 shrink-0 select-none items-center justify-between border-b border-border/80 bg-card/60 px-5"
            >
              <Dialog.Title className="mr-auto text-[15px] font-semibold tracking-[-0.01em] text-foreground-strong">
                {title}
              </Dialog.Title>
              {headerActions}
              <button
                type="button"
                data-testid={closeTestId ?? `${testId}-close`}
                onClick={() => onCloseRef.current()}
                aria-label={t("common.close")}
                title={t("common.close")}
                className="grid h-7 w-7 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-4 w-4" aria-hidden />
              </button>
            </header>
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{children}</div>
          </Dialog.Content>
        </div>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/**
 * Compact left-rail search input shared by the Settings and Plugins modals so
 * both navigation columns use the exact same geometry, focus treatment, and
 * Escape-clears-before-closing behaviour.
 */
export function ModalRailSearch({
  value,
  onChange,
  placeholder,
  clearLabel,
  testId,
  role,
  escapeLocal = false,
  inputClassName,
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder: string;
  clearLabel: string;
  testId: string;
  role?: "searchbox";
  escapeLocal?: boolean;
  inputClassName?: string;
}) {
  return (
    <div className="relative">
      <Search
        className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
      <input
        type="text"
        role={role}
        data-testid={testId}
        data-escape-local={escapeLocal && value ? "" : undefined}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape" && value) {
            if (escapeLocal) event.stopPropagation();
            onChange("");
          }
        }}
        placeholder={placeholder}
        aria-label={placeholder}
        className={cn(
          "h-8 w-full rounded-lg border border-border/70 bg-secondary/75 pl-8 text-[13px] text-foreground placeholder:text-muted-foreground/75 transition-colors focus:border-border-strong focus:bg-secondary focus:outline-none",
          value ? "pr-7" : "pr-2.5",
          inputClassName,
        )}
      />
      {value && (
        <button
          type="button"
          onClick={() => onChange("")}
          aria-label={clearLabel}
          className="absolute right-1 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}
