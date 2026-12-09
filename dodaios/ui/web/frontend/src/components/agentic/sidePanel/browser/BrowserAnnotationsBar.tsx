import { Check, Loader2, MessageSquarePlus, Paperclip, Trash2, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { BrowserAnnotation } from "@/lib/electronBrowser";
import { shortAnnotationTarget } from "./browserAnnotations";

/**
 * Compact bar rendered below the in-app browser toolbar whenever annotation
 * mode is active or at least one numbered comment (#1, #2, ...) is staged.
 */
export function BrowserAnnotationsBar({
  annotateMode,
  annotations,
  attaching,
  justAttached,
  onFocus,
  onRemove,
  onClear,
  onAttach,
  onToggleMode,
}: {
  annotateMode: boolean;
  annotations: readonly BrowserAnnotation[];
  attaching: boolean;
  justAttached: boolean;
  onFocus: (id: string) => void;
  onRemove: (id: string) => void;
  onClear: () => void;
  onAttach: () => void;
  onToggleMode: () => void;
}) {
  const t = useT();
  if (!annotateMode && annotations.length === 0 && !justAttached) return null;

  const count = annotations.length;
  const attachLabel =
    count === 1
      ? t("ide_side_panel.browser.annotate_attach_one")
      : fill(t("ide_side_panel.browser.annotate_attach_many"), { count });

  return (
    <div
      data-testid="browser-annotations-bar"
      className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-amber-500/30 bg-amber-500/[0.08] px-2.5 py-1.5 text-xs"
    >
      {count === 0 ? (
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {justAttached ? (
            <>
              <Check size={13} className="shrink-0 text-emerald-500" aria-hidden />
              <span className="truncate text-foreground">
                {t("ide_side_panel.browser.annotate_attached_notice")}
              </span>
            </>
          ) : (
            <>
              <MessageSquarePlus size={13} className="shrink-0 text-amber-500" aria-hidden />
              <span className="truncate text-muted-foreground">
                {t("ide_side_panel.browser.annotate_hint")}
              </span>
            </>
          )}
        </div>
      ) : (
        <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto [scrollbar-width:none]">
          {annotations.map((ann) => (
            <div
              key={ann.id}
              data-testid="browser-annotation-pill"
              className="group flex max-w-[190px] shrink-0 items-center gap-1 rounded-full border border-amber-500/35 bg-background/85 py-0.5 pl-1 pr-1 text-[11px] text-foreground shadow-2xs"
            >
              <button
                type="button"
                onClick={() => onFocus(ann.id)}
                title={`#${ann.number} ${shortAnnotationTarget(ann)} — ${ann.comment}`}
                className="flex min-w-0 items-center gap-1 text-left hover:text-amber-600 dark:hover:text-amber-400"
              >
                <span className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-amber-500 px-1 text-[10px] font-bold text-slate-950">
                  {ann.number}
                </span>
                <span className="min-w-0 truncate">{ann.comment}</span>
              </button>
              <button
                type="button"
                aria-label={t("ide_side_panel.browser.annotate_delete")}
                onClick={() => onRemove(ann.id)}
                className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-secondary hover:text-foreground"
              >
                <X size={10} aria-hidden />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex shrink-0 items-center gap-1">
        {count > 0 && (
          <>
            <button
              type="button"
              data-testid="browser-annotations-clear"
              onClick={onClear}
              disabled={attaching}
              aria-label={t("ide_side_panel.browser.annotate_clear")}
              title={t("ide_side_panel.browser.annotate_clear")}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-40"
            >
              <Trash2 size={12} aria-hidden />
            </button>
            <button
              type="button"
              data-testid="browser-annotations-attach"
              onClick={onAttach}
              disabled={attaching}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent px-2.5 py-1 text-[11px] font-medium text-accent-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {attaching ? (
                <Loader2 size={12} className="animate-spin" aria-hidden />
              ) : (
                <Paperclip size={12} aria-hidden />
              )}
              <span>{attachLabel}</span>
            </button>
          </>
        )}
        {annotateMode && (
          <button
            type="button"
            data-testid="browser-annotations-done"
            onClick={onToggleMode}
            className="rounded-md px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            {t("ide_side_panel.browser.annotate_done")}
          </button>
        )}
      </div>
    </div>
  );
}
