import { useEffect, useRef, useState } from "react";
import { ArrowUp, Trash2, X } from "lucide-react";
import { DictationButton } from "@/components/agentchat/DictationButton";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { useT } from "@/i18n";
import type { BrowserAnnotationDraft } from "@/lib/electronBrowser";
import { shortAnnotationTarget } from "./browserAnnotations";

/**
 * Minimal, Dodaios-native comment composer for in-app browser annotations.
 *
 * Matches Dodaios's own `ThreadComposer` surface and controls: neutral card,
 * quiet index + element breadcrumb, borderless auto-sizing textarea, built-in
 * Dodaios `DictationButton` (live waveform + STT), and a circular submit button.
 * Saving automatically attaches the comment to the active prompt composer.
 */
export function BrowserAnnotationComposer({
  draft,
  nextNumber,
  onSave,
  onDelete,
  onCancel,
}: {
  draft: BrowserAnnotationDraft;
  nextNumber: number;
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
    box.style.height = `${Math.min(box.scrollHeight, 132)}px`;
  }, [text]);

  const commit = () => {
    const trimmed = textRef.current.trim();
    if (!trimmed) {
      inputRef.current?.focus();
      return;
    }
    onSave(trimmed);
  };

  const dictation = useComposerDictation(setText, commit);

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

  return (
    <div
      data-testid="browser-annotation-composer"
      className="shrink-0 border-b border-border/60 bg-background px-2.5 py-2"
    >
      <div className="overflow-hidden rounded-2xl border border-border/80 bg-card shadow-[0_2px_10px_-4px_rgb(var(--scrim-rgb)/0.22)] transition-colors focus-within:border-foreground/25">
        {/* Subtle top metadata row */}
        <div className="flex items-center gap-2 px-3 pt-2 pb-0.5 text-[11px]">
          <span className="inline-flex h-[18px] min-w-[18px] shrink-0 items-center justify-center rounded-full bg-foreground px-1 text-[10px] font-semibold tabular-nums text-background">
            {pinNumber}
          </span>
          <span
            className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground"
            title={draft.element?.selector || targetLabel}
          >
            {targetLabel}
          </span>
          <button
            type="button"
            aria-label={t("ide_side_panel.browser.annotate_cancel")}
            onClick={onCancel}
            className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground/80 transition-colors hover:bg-secondary hover:text-foreground"
          >
            <X size={12} aria-hidden />
          </button>
        </div>

        {/* Clean borderless textarea */}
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
          className="block max-h-[132px] min-h-[40px] w-full resize-none bg-transparent px-3 py-1.5 text-[13px] leading-5 text-foreground outline-none placeholder:text-muted-foreground/60"
        />

        {/* Bottom controls: optional delete on left, Dictation Mic + circular Save on right */}
        <div className="flex items-center justify-between gap-2 px-2.5 pb-2 pt-0.5">
          <div className="flex items-center gap-1">
            {draft.mode === "edit" && onDelete ? (
              <button
                type="button"
                data-testid="browser-annotation-delete"
                onClick={onDelete}
                aria-label={t("ide_side_panel.browser.annotate_delete")}
                title={t("ide_side_panel.browser.annotate_delete")}
                className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 size={12} aria-hidden />
                <span>{t("ide_side_panel.browser.annotate_delete")}</span>
              </button>
            ) : (
              <span className="px-1 text-[11px] text-muted-foreground/55 select-none">
                Enter ↵
              </span>
            )}
          </div>
          <div className="flex items-center gap-1.5">
            <DictationButton
              dictating={dictation.dictating}
              transcribing={dictation.finishing}
              sendQueued={dictation.sendQueued}
              onToggle={dictation.toggle}
              disabled={dictation.micHeld}
              startLabel={t("chats_view.dictation_start")}
              stopLabel={t("chats_view.dictation_stop")}
              shape="round"
              idleClassName="h-7 w-7 text-foreground/75 hover:bg-secondary hover:text-foreground"
            />
            <button
              type="button"
              data-testid="browser-annotation-save"
              disabled={!canSave}
              onClick={handleSave}
              aria-label={t("ide_side_panel.browser.annotate_save")}
              title={t("ide_side_panel.browser.annotate_save")}
              className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-foreground text-background transition-all hover:opacity-90 disabled:opacity-30"
            >
              <ArrowUp size={14} aria-hidden />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
