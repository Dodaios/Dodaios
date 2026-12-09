import { useState } from "react";
import { ChevronDown, Globe, MessageSquareText, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  shortAnnotationTarget,
  shortBrowserPageLabel,
  type BrowserAnnotationBundle,
} from "../sidePanel/browser/browserAnnotations";

/**
 * Compact chips for visual browser annotations staged in a coding-agent composer.
 *
 * Each bundle stays on a single clean row by default showing the page URL and
 * comment count; clicking expands the numbered comments (#1, #2, ...) so the
 * user can review or remove individual items before hitting Send.
 */
export function ComposerBrowserAnnotationsStrip({
  bundles,
  onRemoveBundle,
  onRemoveAnnotation,
  className,
}: {
  bundles: readonly BrowserAnnotationBundle[];
  onRemoveBundle: (bundleId: string) => void;
  onRemoveAnnotation: (bundleId: string, annotationId: string) => void;
  className?: string;
}) {
  const t = useT();
  const [expandedIds, setExpandedIds] = useState<ReadonlySet<string>>(() => new Set());
  if (bundles.length === 0) return null;

  const toggle = (id: string) =>
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div
      role="region"
      aria-label={t("ide_side_panel.browser.annotate_strip_label")}
      data-testid="composer-browser-annotations"
      className={cn("flex max-h-44 flex-col gap-1.5 overflow-y-auto scrollbar-jarvis", className)}
    >
      {bundles.map((bundle) => {
        const expanded = expandedIds.has(bundle.id);
        const count = bundle.annotations.length;
        const countLabel =
          count === 1
            ? t("ide_side_panel.browser.annotate_count_one")
            : fill(t("ide_side_panel.browser.annotate_count_many"), { count });
        const pageLabel = shortBrowserPageLabel(bundle.url);

        return (
          <div
            key={bundle.id}
            data-testid="composer-browser-annotation-bundle"
            className="min-w-0 rounded-xl border border-amber-500/35 bg-amber-500/[0.07] px-2.5 py-1.5 text-xs text-foreground"
          >
            <div className="flex min-w-0 items-center gap-2">
              <MessageSquareText aria-hidden className="h-3.5 w-3.5 shrink-0 text-amber-500" />
              <button
                type="button"
                aria-expanded={expanded}
                data-testid="composer-browser-annotation-toggle"
                onClick={() => toggle(bundle.id)}
                className="flex min-w-0 flex-1 items-center gap-1.5 rounded-sm text-left transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-500/20 px-1.5 py-0.5 text-[11px] font-semibold text-amber-600 dark:text-amber-400">
                  {countLabel}
                </span>
                <Globe aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate text-muted-foreground" title={bundle.url}>
                  {pageLabel}
                </span>
                <ChevronDown
                  aria-hidden
                  className={cn(
                    "h-3 w-3 shrink-0 text-muted-foreground transition-transform duration-100",
                    expanded && "rotate-180",
                  )}
                />
              </button>
              <button
                type="button"
                aria-label={t("ide_side_panel.browser.annotate_remove_bundle")}
                title={t("ide_side_panel.browser.annotate_remove_bundle")}
                data-testid="composer-browser-annotation-remove"
                onClick={() => onRemoveBundle(bundle.id)}
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-3 w-3" aria-hidden />
              </button>
            </div>

            {expanded && (
              <ul
                data-testid="composer-browser-annotation-list"
                className="mt-1.5 flex flex-col gap-1 border-t border-amber-500/20 pt-1.5"
              >
                {bundle.annotations.map((ann) => (
                  <li
                    key={ann.id}
                    className="flex items-start gap-2 rounded-lg bg-background/60 px-2 py-1 text-xs"
                  >
                    <span className="mt-0.5 inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-amber-500 px-1 text-[10px] font-bold text-slate-950">
                      {ann.number}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="whitespace-pre-wrap text-foreground [overflow-wrap:anywhere]">
                        {ann.comment}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                        {shortAnnotationTarget(ann)}
                      </p>
                    </div>
                    <button
                      type="button"
                      aria-label={t("ide_side_panel.browser.annotate_delete")}
                      onClick={() => onRemoveAnnotation(bundle.id, ann.id)}
                      className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-secondary hover:text-foreground"
                    >
                      <X className="h-2.5 w-2.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}
