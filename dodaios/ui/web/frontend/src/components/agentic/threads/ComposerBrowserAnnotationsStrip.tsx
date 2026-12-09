import { useState } from "react";
import { ChevronDown, Globe, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  shortAnnotationTarget,
  shortBrowserPageLabel,
  type BrowserAnnotationBundle,
} from "../sidePanel/browser/browserAnnotations";

/**
 * Refined, neutral card for visual browser annotations staged in a coding-agent
 * composer. Matches Dodaios's own `ComposerQuoteStrip` and `ThreadComposer`
 * aesthetic: calm neutral surfaces, hairline dividers, monochrome numbered
 * indices, and immediate visibility of every comment with per-item removal.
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
  const [collapsedIds, setCollapsedIds] = useState<ReadonlySet<string>>(() => new Set());
  if (bundles.length === 0) return null;

  const toggle = (id: string) =>
    setCollapsedIds((prev) => {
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
      className={cn("flex flex-col gap-1.5", className)}
    >
      {bundles.map((bundle) => {
        const expanded = !collapsedIds.has(bundle.id);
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
            className="min-w-0 overflow-hidden rounded-xl border border-border/75 bg-secondary/45 text-xs text-foreground"
          >
            {/* Compact neutral header */}
            <div className="flex min-w-0 items-center gap-2 px-2.5 py-1.5">
              <button
                type="button"
                aria-expanded={expanded}
                data-testid="composer-browser-annotation-toggle"
                onClick={() => toggle(bundle.id)}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-sm text-left transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Globe aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="min-w-0 truncate font-medium text-foreground" title={bundle.url}>
                  {pageLabel}
                </span>
                <span className="shrink-0 rounded-md border border-border/60 bg-background/80 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-muted-foreground">
                  {countLabel}
                </span>
                <ChevronDown
                  aria-hidden
                  className={cn(
                    "ml-auto h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform duration-150",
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

            {/* Clean hairline list of numbered comments */}
            {expanded && (
              <ul
                data-testid="composer-browser-annotation-list"
                className="max-h-36 divide-y divide-border/50 overflow-y-auto border-t border-border/60 bg-background/40 scrollbar-jarvis"
              >
                {bundle.annotations.map((ann) => (
                  <li
                    key={ann.id}
                    className="group flex items-start gap-2 px-2.5 py-1.5 text-xs transition-colors hover:bg-secondary/40"
                  >
                    <span className="mt-0.5 inline-flex h-[17px] min-w-[17px] shrink-0 items-center justify-center rounded-full bg-foreground px-1 text-[10px] font-semibold tabular-nums text-background">
                      {ann.number}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="whitespace-pre-wrap leading-4 text-foreground [overflow-wrap:anywhere]">
                        {ann.comment}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground/75">
                        {shortAnnotationTarget(ann)}
                      </p>
                    </div>
                    <button
                      type="button"
                      aria-label={t("ide_side_panel.browser.annotate_delete")}
                      onClick={() => onRemoveAnnotation(bundle.id, ann.id)}
                      className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground/60 opacity-70 transition-opacity hover:bg-secondary hover:text-foreground group-hover:opacity-100"
                    >
                      <X className="h-3 w-3" aria-hidden />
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
