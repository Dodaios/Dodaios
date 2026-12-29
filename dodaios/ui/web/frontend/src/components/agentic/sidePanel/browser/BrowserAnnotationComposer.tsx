import { useEffect, useRef, useState } from "react";
import { ArrowUp, Trash2, X } from "lucide-react";
import { DictationButton } from "@/components/agentchat/DictationButton";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { useT } from "@/i18n";
import type {
  BrowserAnnotationDraft,
  BrowserAnnotationRect,
  BrowserAnnotationViewport,
} from "@/lib/electronBrowser";
import { shortAnnotationTarget } from "./browserAnnotations";

const POPOVER_W = 280;
const POPOVER_H = 128;
const MARGIN = 10;
const GAP = 10;

/**
 * Map a rect measured in the webpage's CSS viewport into the host browser
 * stage's CSS pixel coordinates so host/tab zoom never shifts the popover off
 * the highlighted element or region.
 */
export function scaleRectToContainer(
  rect: BrowserAnnotationRect,
  viewport: BrowserAnnotationViewport | undefined,
  containerWidth: number,
  containerHeight: number,
): BrowserAnnotationRect {
  const scaleX =
    viewport && viewport.width > 0 && containerWidth > 0
      ? containerWidth / viewport.width
      : 1;
  const scaleY =
    viewport && viewport.height > 0 && containerHeight > 0
      ? containerHeight / viewport.height
      : 1;
  return {
    x: rect.x * scaleX,
    y: rect.y * scaleY,
    width: rect.width * scaleX,
    height: rect.height * scaleY,
  };
}

/**
 * Place the floating composer beside the marked region (right side first,
 * flipping to the left side when near the right edge, and falling back to
 * below/above only when a very wide selection leaves no room on either side).
 * Always clamped strictly inside `[MARGIN, container - size - MARGIN]` so it
 * never disappears off any corner or edge.
 */
export function computeFloatingPosition(
  anchor: BrowserAnnotationRect,
  containerWidth: number,
  containerHeight: number,
): { left: number; top: number } {
  const w = Math.max(containerWidth, POPOVER_W + MARGIN * 2);
  const h = Math.max(containerHeight, POPOVER_H + MARGIN * 2);
  const maxLeft = Math.max(MARGIN, w - POPOVER_W - MARGIN);
  const maxTop = Math.max(MARGIN, h - POPOVER_H - MARGIN);

  const rightX = anchor.x + anchor.width + GAP;
  const leftX = anchor.x - POPOVER_W - GAP;

  // Prefer right side, then flip to left side.
  if (rightX + POPOVER_W <= w - MARGIN) {
    return {
      left: Math.max(MARGIN, rightX),
      top: Math.max(MARGIN, Math.min(anchor.y, maxTop)),
    };
  }
  if (leftX >= MARGIN) {
    return {
      left: Math.min(leftX, maxLeft),
      top: Math.max(MARGIN, Math.min(anchor.y, maxTop)),
    };
  }

  // Wide selection where neither side fits: place below or flip above.
  const belowY = anchor.y + anchor.height + GAP;
  const aboveY = anchor.y - POPOVER_H - GAP;
  const top =
    belowY + POPOVER_H <= h - MARGIN
      ? Math.max(MARGIN, belowY)
      : aboveY >= MARGIN
        ? Math.min(aboveY, maxTop)
        : Math.max(MARGIN, Math.min(anchor.y, maxTop));
  const left = Math.max(MARGIN, Math.min(anchor.x, maxLeft));
  return { left, top };
}

/**
 * Compact, floating Dodaios-native comment composer anchored right next to the
 * annotated element or region inside the browser stage — zero layout shift.
 *
 * Uses Dodaios's own calm card tokens, a compact borderless textarea, the real
 * `DictationButton` microphone (live waveform + STT), and a circular submit
 * button that automatically attaches the comment to the active prompt composer.
 */
export function BrowserAnnotationComposer({
  draft,
  nextNumber,
  containerWidth,
  containerHeight,
  onSave,
  onDelete,
  onCancel,
}: {
  draft: BrowserAnnotationDraft;
  nextNumber: number;
  containerWidth: number;
  containerHeight: number;
  onSave: (comment: string) => void;
  onDelete?: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  const [text, setText] = useState(draft.comment ?? "");
  const textRef = useRef(text);
  textRef.current = text;
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setText(draft.comment ?? "");
    const timer = window.setTimeout(() => {
      const box = inputRef.current;
      if (!box) return;
      box.focus();
      if (draft.mode === "edit") box.select();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [draft.mode, draft.annotationId, draft.rect.x, draft.rect.y, draft.rect.width, draft.rect.height]);

  useEffect(() => {
    const box = inputRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 96)}px`;
  }, [text]);

  const commit = () => {
    const trimmed = textRef.current.trim();
    if (!trimmed) {
      inputRef.current?.focus();
      return;
    }
    onSave(trimmed);
  };

  const dictation = useComposerDictation(setText, commit, { ref: inputRef, value: text });

  const handleSave = () => {
    if (dictation.awaitingText) {
      dictation.stopAndSend();
      return;
    }
    commit();
  };

  const pinNumber = draft.mode === "edit" && draft.number ? draft.number : nextNumber;
  const targetLabel = shortAnnotationTarget({
    id: draft.annotationId ?? "draft",
    number: pinNumber,
    kind: draft.kind,
    url: draft.url,
    comment: "",
    rect: draft.rect,
    pageRect: draft.pageRect,
    viewport: draft.viewport,
    element: draft.element,
    createdAt: 0,
  });
  const canSave = text.trim().length > 0 || dictation.awaitingText;
  const scaledAnchor = scaleRectToContainer(
    draft.rect,
    draft.viewport,
    containerWidth,
    containerHeight,
  );
  const pos = computeFloatingPosition(scaledAnchor, containerWidth, containerHeight);

  return (
    <div
      data-testid="browser-annotation-composer"
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => e.stopPropagation()}
      style={{ left: pos.left, top: pos.top }}
      className="pointer-events-auto absolute z-30 w-[280px] max-w-[calc(100%-16px)]"
    >
      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-[0_14px_34px_-8px_rgb(var(--scrim-rgb)/0.55)] transition-colors focus-within:border-foreground/30">
        {/* Compact target header */}
        <div className="flex items-center gap-1.5 px-2.5 pt-2 pb-0.5 text-[11px]">
          <span className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-foreground px-1 text-[10px] font-semibold tabular-nums text-background">
            {pinNumber}
          </span>
          <span
            className="min-w-0 flex-1 truncate font-mono text-[10px] text-muted-foreground"
            title={draft.element?.selector || targetLabel}
          >
            {targetLabel}
          </span>
          <button
            type="button"
            aria-label={t("ide_side_panel.browser.annotate_cancel")}
            onClick={onCancel}
            className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-muted-foreground/80 transition-colors hover:bg-secondary hover:text-foreground"
          >
            <X size={11} aria-hidden />
          </button>
        </div>

        {/* Compact borderless textarea */}
        <textarea
          ref={inputRef}
          data-testid="browser-annotation-input"
          rows={1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              handleSave();
            } else if (e.key === "Escape") {
              e.preventDefault();
              onCancel();
            }
          }}
          placeholder={t("ide_side_panel.browser.annotate_placeholder")}
          className="block max-h-[96px] min-h-[34px] w-full resize-none bg-transparent px-2.5 py-1 text-xs leading-5 text-foreground outline-none placeholder:text-muted-foreground/60"
        />

        {/* Compact bottom bar: Delete / Enter hint + Dodaios Dictation Mic + circular Save */}
        <div className="flex items-center justify-between gap-1.5 px-2 pb-1.5 pt-0.5">
          <div className="flex items-center">
            {draft.mode === "edit" && onDelete ? (
              <button
                type="button"
                data-testid="browser-annotation-delete"
                onClick={onDelete}
                aria-label={t("ide_side_panel.browser.annotate_delete")}
                title={t("ide_side_panel.browser.annotate_delete")}
                className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-[11px] text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 size={11} aria-hidden />
                <span>{t("ide_side_panel.browser.annotate_delete")}</span>
              </button>
            ) : (
              <span className="px-1 text-[10px] text-muted-foreground/55 select-none">
                Enter ↵
              </span>
            )}
          </div>
          <div className="flex items-center gap-1">
            <DictationButton
              dictating={dictation.dictating}
              transcribing={dictation.finishing}
              sendQueued={dictation.sendQueued}
              onToggle={dictation.toggle}
              disabled={dictation.micHeld}
              startLabel={t("chats_view.dictation_start")}
              stopLabel={t("chats_view.dictation_stop")}
              shape="round"
              idleClassName="h-6 w-6 text-foreground/75 hover:bg-secondary hover:text-foreground"
            />
            <button
              type="button"
              data-testid="browser-annotation-save"
              disabled={!canSave}
              onClick={handleSave}
              aria-label={t("ide_side_panel.browser.annotate_save")}
              title={t("ide_side_panel.browser.annotate_save")}
              className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-foreground text-background transition-all hover:opacity-90 disabled:opacity-30"
            >
              <ArrowUp size={13} aria-hidden />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
