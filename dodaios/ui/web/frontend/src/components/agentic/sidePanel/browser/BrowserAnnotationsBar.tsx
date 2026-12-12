import { Check, Loader2, MessageSquarePlus, Trash2, X } from "lucide-react";
import { useT } from "@/i18n";
import type { BrowserAnnotation } from "@/lib/electronBrowser";
import { shortAnnotationTarget } from "./browserAnnotations";

/**
 * Quiet, neutral strip below the in-app browser toolbar showing active
 * numbered comments (#1, #2, ...) that are automatically synced to the
 * Dodaios prompt composer.
 */
export function BrowserAnnotationsBar({
  annotateMode,
  annotations,
  attaching,
  onFocus,
  onRemove,
  onClear,
  onToggleMode,
}: {
  annotateMode: boolean;
  annotations: readonly BrowserAnnotation[];
  attaching: boolean;
  justAttached?: boolean;
  onFocus: (id: string) => void;
  onRemove: (id: string) => void;
  onClear: () => void;
  onAttach?: () => void;
  onToggleMode: () => void;
}) {
  const t = useT();
  if (!annotateMode && annotations.length === 0) return null;

  const count = annotations.length;

  return (
    <div
      data-testid="browser-annotations-bar"
      className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-border/60 bg-muted/25 px-2.5 py-1.5 text-xs"
    >
      {count === 0 ? (
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <MessageSquarePlus size={13} className="shrink-0 text-muted-foreground" aria-hidden />
          <span className="truncate text-muted-foreground">
            {t("ide_side_panel.browser.annotate_hint")}
          </span>
        </div>
      ) : (
        <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto [scrollbar-width:none]">
          {annotations.map((ann) => (
            <div
              key={ann.id}
              data-testid="browser-annotation-pill"
              className="group flex max-w-[190px] shrink-0 items-center gap-1.5 rounded-full border border-border/80 bg-background py-0.5 pl-1 pr-1.5 text-[11px] text-foreground transition-colors hover:border-foreground/25"
            >
              <button
                type="button"
                onClick={() => onFocus(ann.id)}
                title={`#${ann.number} ${shortAnnotationTarget(ann)} — ${ann.comment}`}
                className="flex min-w-0 items-center gap-1.5 text-left"
              >
                <span className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-foreground px-1 text-[10px] font-semibold tabular-nums text-background">
                  {ann.number}
                </span>
                <span className="min-w-0 truncate">{ann.comment}</span>
              </button>
              <button
                type="button"
                aria-label={t("ide_side_panel.browser.annotate_delete")}
                onClick={() => onRemove(ann.id)}
                className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:bg-secondary hover:text-foreground"
              >
                <X size={10} aria-hidden />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex shrink-0 items-center gap-1.5">
        {count > 0 && (
          <>
            <span
              data-testid="browser-annotations-live-badge"
              className="inline-flex items-center gap-1 rounded-full border border-border/60 bg-background px-2 py-0.5 text-[11px] text-muted-foreground"
            >
              {attaching ? (
                <Loader2 size={10} className="animate-spin text-muted-foreground" aria-hidden />
              ) : (
                <Check size={10} className="text-emerald-500" aria-hidden />
              )}
              <span>{t("ide_side_panel.browser.annotate_strip_label")}</span>
            </span>
            <button
              type="button"
              data-testid="browser-annotations-clear"
              onClick={onClear}
              disabled={attaching}
              aria-label={t("ide_side_panel.browser.annotate_clear")}
              title={t("ide_side_panel.browser.annotate_clear")}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-40"
            >
              <Trash2 size={12} aria-hidden />
            </button>
          </>
        )}
        {annotateMode && (
          <button
            type="button"
            data-testid="browser-annotations-done"
            onClick={onToggleMode}
            className="rounded-md px-2 py-1 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            {t("ide_side_panel.browser.annotate_done")}
          </button>
        )}
      </div>
    </div>
  );
}
