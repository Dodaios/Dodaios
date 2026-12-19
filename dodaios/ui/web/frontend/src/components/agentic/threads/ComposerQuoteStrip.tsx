import { useState } from "react";
import { ChevronDown, CornerDownRight, X } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { quotePreview, type ComposerQuote } from "./threadQuotes";

/**
 * Compact chips for quoted passages staged in a composer.
 *
 * Each quote stays on a single clipped line by default so even a long
 * reasoning trace or code snippet never crowds the prompt box. Clicking a
 * truncated quote opens a bounded preview in place; the full passage always
 * travels with the message on send.
 */
export function ComposerQuoteStrip({
  quotes,
  onRemove,
  className,
}: {
  quotes: readonly ComposerQuote[];
  onRemove: (id: string) => void;
  className?: string;
}) {
  const t = useT();
  const [expandedIds, setExpandedIds] = useState<ReadonlySet<string>>(() => new Set());
  if (quotes.length === 0) return null;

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
      aria-label={t("ide_threads.selection.quoted_label")}
      data-testid="composer-quotes"
      className={cn("flex max-h-36 flex-col gap-1.5 overflow-y-auto scrollbar-jarvis", className)}
    >
      {quotes.map((quote) => {
        const info = quotePreview(quote.text);
        const expanded = info.expandable && expandedIds.has(quote.id);
        const tooltip = quote.text.length > 600 ? `${quote.text.slice(0, 600)}…` : quote.text;
        return (
          <div
            key={quote.id}
            data-testid="composer-quote"
            className="min-w-0 rounded-xl border border-border/80 bg-secondary/60 px-2.5 py-1.5 text-xs text-foreground-secondary"
          >
            <div className="flex min-w-0 items-center gap-2">
              <CornerDownRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              {info.expandable ? (
                <button
                  type="button"
                  aria-expanded={expanded}
                  aria-label={t(expanded ? "ide_threads.selection.hide_quote" : "ide_threads.selection.show_quote")}
                  title={tooltip}
                  data-testid="composer-quote-toggle"
                  onClick={() => toggle(quote.id)}
                  className="flex min-w-0 flex-1 items-center gap-1.5 rounded-sm text-left text-foreground-secondary transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="min-w-0 flex-1 truncate">{info.preview}</span>
                  <ChevronDown
                    aria-hidden
                    className={cn("h-3 w-3 shrink-0 text-muted-foreground transition-transform duration-100", expanded && "rotate-180")}
                  />
                </button>
              ) : (
                <span className="min-w-0 flex-1 truncate" title={tooltip}>{info.preview}</span>
              )}
              <button
                type="button"
                aria-label={t("ide_threads.selection.remove_quote")}
                title={t("ide_threads.selection.remove_quote")}
                data-testid="composer-quote-remove"
                onClick={() => onRemove(quote.id)}
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-3 w-3" aria-hidden />
              </button>
            </div>
            {expanded && (
              <div
                data-testid="composer-quote-full"
                className="mt-1.5 max-h-32 overflow-y-auto whitespace-pre-wrap border-t border-border/60 pt-1.5 text-xs leading-5 text-foreground-secondary [overflow-wrap:anywhere] scrollbar-jarvis"
              >
                {quote.text}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * Leading quoted passages inside a sent user bubble, drawn quietly above the
 * typed message so long quotes stay compact until expanded.
 */
export function SentQuoteBlocks({ quotes }: { quotes: readonly string[] }) {
  const t = useT();
  const [expandedIndexes, setExpandedIndexes] = useState<ReadonlySet<number>>(() => new Set());
  if (quotes.length === 0) return null;

  const toggle = (index: number) =>
    setExpandedIndexes((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });

  return (
    <div className="mb-2 flex flex-col gap-1.5" data-testid="sent-quotes">
      {quotes.map((quote, index) => {
        const info = quotePreview(quote, 22, 160);
        const long = info.truncated || info.lineCount > 3;
        const expanded = long && expandedIndexes.has(index);
        return (
          <div
            key={index}
            data-testid="sent-quote"
            className="min-w-0 border-l-2 border-border-strong/80 pl-2.5 text-xs leading-5 text-muted-foreground"
          >
            {long ? (
              <button
                type="button"
                aria-expanded={expanded}
                aria-label={t(expanded ? "ide_threads.selection.hide_quote" : "ide_threads.selection.show_quote")}
                onClick={() => {
                  if (window.getSelection()?.toString()) return;
                  toggle(index);
                }}
                className="block w-full min-w-0 select-text rounded-sm text-left transition-colors hover:text-foreground-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {expanded ? (
                  <span className="block whitespace-pre-wrap [overflow-wrap:anywhere]">{quote}</span>
                ) : (
                  <span className="flex items-start gap-1">
                    <span className="min-w-0 flex-1 truncate">{info.preview}</span>
                    <ChevronDown aria-hidden className="mt-1 h-3 w-3 shrink-0 text-muted-foreground" />
                  </span>
                )}
              </button>
            ) : (
              <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{quote}</div>
            )}
          </div>
        );
      })}
    </div>
  );
}
