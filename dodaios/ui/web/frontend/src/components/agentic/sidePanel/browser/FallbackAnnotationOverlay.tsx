import { useEffect, useRef, useState } from "react";
import { fill, useT } from "@/i18n";
import type { BrowserAnnotation, BrowserAnnotationRect } from "@/lib/electronBrowser";

interface DraftBox {
  mode: "new" | "edit";
  annotationId?: string;
  rect: BrowserAnnotationRect;
  comment: string;
}

/**
 * Visual annotation overlay for the non-Electron fallback browser stage
 * (`BrowserCanvas` or local `<iframe>`). Supports clicking or dragging a box to
 * place numbered pins (#1, #2, ...) and editing/deleting them in place.
 */
export function FallbackAnnotationOverlay({
  active,
  url,
  annotations,
  highlightedId,
  onChange,
  onAttach,
  onClear,
  onExit,
}: {
  active: boolean;
  url: string;
  annotations: readonly BrowserAnnotation[];
  highlightedId: string | null;
  onChange: (next: BrowserAnnotation[]) => void;
  onAttach?: () => void;
  onClear?: () => void;
  onExit: () => void;
}) {
  const t = useT();
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurrent, setDragCurrent] = useState<{ x: number; y: number } | null>(null);
  const [draft, setDraft] = useState<DraftBox | null>(null);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    if (!active) {
      setDragStart(null);
      setDragCurrent(null);
      setDraft(null);
      setContextMenu(null);
    }
  }, [active]);

  useEffect(() => {
    if (draft) {
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [draft?.mode, draft?.annotationId, draft?.rect.x, draft?.rect.y]);

  useEffect(() => {
    if (!active) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (draft) setDraft(null);
        else onExit();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, draft, onExit]);

  if (!active && annotations.length === 0) return null;

  const localPoint = (clientX: number, clientY: number) => {
    const rect = rootRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: Math.max(0, Math.min(rect.width, clientX - rect.left)),
      y: Math.max(0, Math.min(rect.height, clientY - rect.top)),
    };
  };

  const commitDraft = () => {
    if (!draft) return;
    const comment = draft.comment.trim();
    if (!comment) return;
    const bounds = rootRef.current?.getBoundingClientRect();
    const vp = {
      width: Math.round(bounds?.width ?? 0),
      height: Math.round(bounds?.height ?? 0),
      scrollX: 0,
      scrollY: 0,
      dpr: typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1,
    };
    if (draft.mode === "edit" && draft.annotationId) {
      onChange(
        annotations.map((a) => (a.id === draft.annotationId ? { ...a, comment } : a)),
      );
    } else {
      const id = `ann_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
      const item: BrowserAnnotation = {
        id,
        number: annotations.length + 1,
        kind: "region",
        url,
        comment,
        rect: {
          x: Math.round(draft.rect.x),
          y: Math.round(draft.rect.y),
          width: Math.max(12, Math.round(draft.rect.width)),
          height: Math.max(12, Math.round(draft.rect.height)),
        },
        pageRect: {
          x: Math.round(draft.rect.x),
          y: Math.round(draft.rect.y),
          width: Math.max(12, Math.round(draft.rect.width)),
          height: Math.max(12, Math.round(draft.rect.height)),
        },
        viewport: vp,
        createdAt: Date.now(),
      };
      onChange([...annotations, item]);
    }
    setDraft(null);
  };

  const deleteDraft = () => {
    if (!draft || draft.mode !== "edit" || !draft.annotationId) return;
    onChange(
      annotations
        .filter((a) => a.id !== draft.annotationId)
        .map((a, idx) => ({ ...a, number: idx + 1 })),
    );
    setDraft(null);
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
        const pt = localPoint(e.clientX, e.clientY);
        setContextMenu(pt);
      }}
      onPointerDown={(e) => {
        if (contextMenu) setContextMenu(null);
        if (!active || e.button !== 0 || e.target !== e.currentTarget) return;
        e.preventDefault();
        setDraft(null);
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
        setDraft({ mode: "new", rect, comment: "" });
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
              setDraft({
                mode: "edit",
                annotationId: ann.id,
                rect: ann.rect,
                comment: ann.comment,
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
              setDraft({
                mode: "new",
                rect: { x: Math.max(0, pt.x - 16), y: Math.max(0, pt.y - 16), width: 32, height: 32 },
                comment: "",
              });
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

      {/* Inline comment popover */}
      {draft && (
        <div
          data-testid="fallback-annotation-popover"
          onPointerDown={(e) => e.stopPropagation()}
          onClick={(e) => e.stopPropagation()}
          className="pointer-events-auto absolute z-30 w-72 max-w-[calc(100%-16px)] rounded-xl border border-border bg-card p-2.5 text-xs shadow-xl"
          style={{
            left: Math.max(8, Math.min(draft.rect.x, Math.max(8, (rootRef.current?.clientWidth ?? 320) - 296))),
            top: Math.max(8, Math.min(draft.rect.y + draft.rect.height + 8, Math.max(8, (rootRef.current?.clientHeight ?? 240) - 160))),
          }}
        >
          <textarea
            ref={inputRef}
            data-testid="fallback-annotation-input"
            value={draft.comment}
            onChange={(e) => setDraft({ ...draft, comment: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                commitDraft();
              } else if (e.key === "Escape") {
                e.preventDefault();
                setDraft(null);
              }
            }}
            placeholder={t("ide_side_panel.browser.annotate_placeholder")}
            className="min-h-[60px] w-full resize-none rounded-lg border border-border bg-background p-2 text-xs text-foreground outline-none focus:ring-1 focus:ring-ring"
          />
          <div className="mt-2 flex items-center justify-end gap-1.5">
            {draft.mode === "edit" && (
              <button
                type="button"
                onClick={deleteDraft}
                className="mr-auto rounded-md bg-destructive/10 px-2 py-1 text-destructive hover:bg-destructive/20"
              >
                {t("ide_side_panel.browser.annotate_delete")}
              </button>
            )}
            <button
              type="button"
              onClick={() => setDraft(null)}
              className="rounded-md px-2 py-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              {t("ide_side_panel.browser.annotate_cancel")}
            </button>
            <button
              type="button"
              data-testid="fallback-annotation-save"
              onClick={commitDraft}
              disabled={!draft.comment.trim()}
              className="rounded-md bg-accent px-2.5 py-1 font-medium text-accent-foreground hover:opacity-90 disabled:opacity-40"
            >
              {t("ide_side_panel.browser.annotate_save")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
