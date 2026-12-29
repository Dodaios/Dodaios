import { useEffect, useRef, useState } from "react";
import { fill, useT } from "@/i18n";
import type {
  BrowserAnnotation,
  BrowserAnnotationDraft,
  BrowserAnnotationRect,
} from "@/lib/electronBrowser";

/**
 * Visual annotation overlay for the fallback browser stage or snapshot fallback.
 * Draws saved numbered pins (#1, #2, ...), live drag selection boxes, and a
 * right-click context menu. Comment input is handled by Dodaios's native
 * `BrowserAnnotationComposer` (with Dodaios dictation microphone).
 */
export function FallbackAnnotationOverlay({
  active,
  url,
  annotations,
  activeDraft,
  highlightedId,
  onSelectDraft,
  onAttach,
  onClear,
  onExit,
}: {
  active: boolean;
  url: string;
  annotations: readonly BrowserAnnotation[];
  activeDraft: BrowserAnnotationDraft | null;
  highlightedId: string | null;
  onSelectDraft: (draft: BrowserAnnotationDraft | null) => void;
  onAttach?: () => void;
  onClear?: () => void;
  onExit: () => void;
}) {
  const t = useT();
  const rootRef = useRef<HTMLDivElement>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurrent, setDragCurrent] = useState<{ x: number; y: number } | null>(null);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    if (!active) {
      setDragStart(null);
      setDragCurrent(null);
      setContextMenu(null);
    }
  }, [active]);

  useEffect(() => {
    if (!active) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (contextMenu) setContextMenu(null);
        else if (activeDraft) onSelectDraft(null);
        else onExit();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, activeDraft, contextMenu, onSelectDraft, onExit]);

  if (!active && annotations.length === 0) return null;

  const localPoint = (clientX: number, clientY: number) => {
    const rect = rootRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: Math.max(0, Math.min(rect.width, clientX - rect.left)),
      y: Math.max(0, Math.min(rect.height, clientY - rect.top)),
    };
  };

  const makeViewport = () => {
    const bounds = rootRef.current?.getBoundingClientRect();
    return {
      width: Math.round(bounds?.width ?? 0),
      height: Math.round(bounds?.height ?? 0),
      scrollX: 0,
      scrollY: 0,
      dpr: typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1,
    };
  };

  const openNewDraft = (rect: BrowserAnnotationRect) => {
    const rounded = {
      x: Math.round(rect.x),
      y: Math.round(rect.y),
      width: Math.max(12, Math.round(rect.width)),
      height: Math.max(12, Math.round(rect.height)),
    };
    onSelectDraft({
      mode: "new",
      kind: "region",
      url,
      rect: rounded,
      pageRect: rounded,
      viewport: makeViewport(),
    });
  };

  const liveDragRect =
    dragStart && dragCurrent
      ? {
          x: Math.min(dragStart.x, dragCurrent.x),
          y: Math.min(dragStart.y, dragCurrent.y),
          width: Math.max(1, Math.abs(dragCurrent.x - dragStart.x)),
          height: Math.max(1, Math.abs(dragCurrent.y - dragStart.y)),
        }
      : null;

  return (
    <div
      ref={rootRef}
      data-testid="fallback-annotation-overlay"
      className={`absolute inset-0 z-20 ${active ? "pointer-events-auto cursor-crosshair" : "pointer-events-none"}`}
      onContextMenu={(e) => {
        if (!active) return;
        e.preventDefault();
        e.stopPropagation();
        setContextMenu(localPoint(e.clientX, e.clientY));
      }}
      onPointerDown={(e) => {
        if (contextMenu) setContextMenu(null);
        if (!active || e.button !== 0 || e.target !== e.currentTarget) return;
        e.preventDefault();
        onSelectDraft(null);
        const pt = localPoint(e.clientX, e.clientY);
        setDragStart(pt);
        setDragCurrent(pt);
      }}
      onPointerMove={(e) => {
        if (!dragStart) return;
        setDragCurrent(localPoint(e.clientX, e.clientY));
      }}
      onPointerUp={(e) => {
        if (!dragStart) return;
        const end = localPoint(e.clientX, e.clientY);
        const dx = Math.abs(end.x - dragStart.x);
        const dy = Math.abs(end.y - dragStart.y);
        const rect: BrowserAnnotationRect =
          dx >= 10 || dy >= 10
            ? {
                x: Math.min(dragStart.x, end.x),
                y: Math.min(dragStart.y, end.y),
                width: dx,
                height: dy,
              }
            : { x: Math.max(0, end.x - 16), y: Math.max(0, end.y - 16), width: 32, height: 32 };
        setDragStart(null);
        setDragCurrent(null);
        openNewDraft(rect);
      }}
    >
      {/* Saved pins */}
      {annotations.map((ann) => (
        <div key={ann.id} className="pointer-events-none">
          <div
            className={`absolute rounded border-2 border-amber-500 bg-amber-500/10 ${
              highlightedId === ann.id ? "ring-4 ring-amber-500/40" : ""
            }`}
            style={{
              left: ann.rect.x,
              top: ann.rect.y,
              width: Math.max(12, ann.rect.width),
              height: Math.max(12, ann.rect.height),
            }}
          />
          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              onSelectDraft({
                mode: "edit",
                annotationId: ann.id,
                number: ann.number,
                kind: ann.kind,
                url: ann.url,
                pageTitle: ann.pageTitle,
                comment: ann.comment,
                rect: ann.rect,
                pageRect: ann.pageRect,
                viewport: ann.viewport,
                element: ann.element,
                regionElements: ann.regionElements,
              });
            }}
            title={`#${ann.number}: ${ann.comment}`}
            className="pointer-events-auto absolute flex h-6 min-w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-amber-500 px-1 text-xs font-bold text-slate-950 shadow-md"
            style={{ left: Math.max(14, ann.rect.x), top: Math.max(14, ann.rect.y) }}
          >
            {ann.number}
          </button>
        </div>
      ))}

      {/* Active draft selection box */}
      {activeDraft && (
        <div
          className="pointer-events-none absolute rounded border-2 border-dashed border-amber-500 bg-amber-500/15"
          style={{
            left: activeDraft.rect.x,
            top: activeDraft.rect.y,
            width: Math.max(12, activeDraft.rect.width),
            height: Math.max(12, activeDraft.rect.height),
          }}
        />
      )}

      {/* Live drag box */}
      {liveDragRect && (
        <div
          className="pointer-events-none absolute rounded border-2 border-dashed border-amber-500 bg-amber-500/15"
          style={{
            left: liveDragRect.x,
            top: liveDragRect.y,
            width: liveDragRect.width,
            height: liveDragRect.height,
          }}
        />
      )}

      {/* Right-click context menu */}
      {contextMenu && (
        <div
          data-testid="fallback-annotation-context-menu"
          role="menu"
          onPointerDown={(e) => e.stopPropagation()}
          onClick={(e) => e.stopPropagation()}
          className="pointer-events-auto absolute z-40 min-w-[190px] rounded-lg border border-border bg-card p-1 text-xs text-foreground shadow-xl"
          style={{
            left: Math.max(8, Math.min(contextMenu.x, Math.max(8, (rootRef.current?.clientWidth ?? 320) - 200))),
            top: Math.max(8, Math.min(contextMenu.y, Math.max(8, (rootRef.current?.clientHeight ?? 240) - 140))),
          }}
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              const pt = contextMenu;
              setContextMenu(null);
              openNewDraft({ x: Math.max(0, pt.x - 16), y: Math.max(0, pt.y - 16), width: 32, height: 32 });
            }}
            className="flex w-full items-center rounded-md px-2.5 py-1.5 text-left hover:bg-secondary"
          >
            {t("ide_side_panel.browser.annotate")}
          </button>
          {annotations.length > 0 && onAttach && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setContextMenu(null);
                onAttach();
              }}
              className="flex w-full items-center rounded-md px-2.5 py-1.5 text-left font-medium text-accent hover:bg-secondary"
            >
              {annotations.length === 1
                ? t("ide_side_panel.browser.annotate_attach_one")
                : fill(t("ide_side_panel.browser.annotate_attach_many"), { count: annotations.length })}
            </button>
          )}
          {annotations.length > 0 && onClear && (
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setContextMenu(null);
                onClear();
              }}
              className="flex w-full items-center rounded-md px-2.5 py-1.5 text-left text-destructive hover:bg-secondary"
            >
              {t("ide_side_panel.browser.annotate_clear")}
            </button>
          )}
          <div className="my-1 border-t border-border/60" />
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setContextMenu(null);
              onExit();
            }}
            className="flex w-full items-center rounded-md px-2.5 py-1.5 text-left text-muted-foreground hover:bg-secondary hover:text-foreground"
          >
            {t("ide_side_panel.browser.annotate_done")}
          </button>
        </div>
      )}
    </div>
  );
}
