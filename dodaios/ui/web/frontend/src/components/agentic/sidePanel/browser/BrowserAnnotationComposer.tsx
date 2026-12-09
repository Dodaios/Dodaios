import { useEffect, useRef, useState } from "react";
import { Check, Trash2, X } from "lucide-react";
import { DictationButton } from "@/components/agentchat/DictationButton";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { useT } from "@/i18n";
import type { BrowserAnnotationDraft } from "@/lib/electronBrowser";
import { shortAnnotationTarget } from "./browserAnnotations";

/**
 * Dodaios-native comment composer card for in-app browser annotations.
 *
 * Replaces any raw Shadow-DOM popup inside the webpage so the input matches
 * Dodaios's own theme and typography and integrates the full `DictationButton`
 * (live waveform + Dodaios STT transcription).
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
      className="shrink-0 border-b border-border/70 bg-muted/25 px-2.5 py-2"
    >
      <div className="overflow-hidden rounded-2xl border border-border bg-card shadow-xs transition-colors focus-within:border-border-strong">
        {/* Compact target header */}
        <div className="flex items-center gap-2 border-b border-border/50 px-3 py-1.5 text-[11px]">
          <span className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-amber-500 px-1 text-[10px] font-bold text-slate-950">
            #{pinNumber}
          </span>
          <span
            className="min-w-0 flex-1 truncate font-mono text-muted-foreground"
            title={draft.element?.selector || targetLabel}
          >
            {targetLabel}
          </span>
          <button
            type="button"
            aria-label={t("ide_side_panel.browser.annotate_cancel")}
            onClick={onCancel}
            className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            <X size={12} aria-hidden />
          </button>
        </div>

        {/* Clean borderless textarea */}
        <textarea
          ref={inputRef}
          data-testid="browser-annotation-input"
          rows={2}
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
          className="block max-h-36 min-h-[56px] w-full resize-none bg-transparent px-3 pt-2.5 pb-1 text-sm leading-5 text-foreground outline-none placeholder:text-muted-foreground/75"
        />

        {/* Bottom bar: Delete (edit) + Dodaios Dictation Mic + Save */}
        <div className="flex items-center justify-between gap-2 px-2.5 pb-2 pt-0.5">
          <div className="flex items-center gap-1">
            {draft.mode === "edit" && onDelete && (
              <button
                type="button"
                data-testid="browser-annotation-delete"
                onClick={onDelete}
                aria-label={t("ide_side_panel.browser.annotate_delete")}
                title={t("ide_side_panel.browser.annotate_delete")}
                className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 size={13} aria-hidden />
                <span>{t("ide_side_panel.browser.annotate_delete")}</span>
              </button>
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
            />
            <button
              type="button"
              data-testid="browser-annotation-save"
              disabled={!canSave}
              onClick={handleSave}
              aria-label={t("ide_side_panel.browser.annotate_save")}
              title={t("ide_side_panel.browser.annotate_save")}
              className="inline-flex h-8 items-center gap-1.5 rounded-full bg-accent px-3 text-xs font-medium text-accent-foreground shadow-2xs transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              <Check size={13} aria-hidden />
              <span>{t("ide_side_panel.browser.annotate_save")}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
