import { ChatThumbnail, prefetchViewerImage } from "./ChatThumbnail";
import { useContext, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Maximize2 } from "lucide-react";
import * as Dialog from "@radix-ui/react-dialog";

import { fill, useT } from "@/i18n";
import {
  isMeaningfulLabel,
  MediaDownloadLink,
  MediaGalleryContext,
  MediaOverlayDownload,
  MediaViewerContent,
  PictureDisplayContext,
  type GalleryImage,
} from "./MediaPreview";
import { computeVisibleStripCount, DEFAULT_STRIP_TILES, stripTileWidth } from "./mediaStrips";

/** Fallback tile cap when no container width can be measured. */
export const MAX_STRIP_TILES = DEFAULT_STRIP_TILES;

/**
 * Single-row horizontal thumbnail strip for consecutive app-served images in
 * compact transcripts (coding threads). Fits as many tiles as cleanly fill the
 * available row width without wrapping, preserves native aspect ratio inside
 * uniform 104 px tall tiles, reveals download/expand controls on hover, and
 * collapses true overflow into a compact `+N` tile opening the gallery lightbox.
 */
export function MediaImageStrip({
  items,
  maxVisible,
}: {
  items: readonly GalleryImage[];
  maxVisible?: number;
}) {
  const t = useT();
  const display = useContext(PictureDisplayContext);
  const contextGallery = useContext(MediaGalleryContext);
  const stripRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(0);
  const [tileWidths, setTileWidths] = useState<Record<string, number>>({});
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [failed, setFailed] = useState<ReadonlySet<string>>(() => new Set());
  const [revisions, setRevisions] = useState<Record<string, number>>({});

  useLayoutEffect(() => {
    const node = stripRef.current;
    if (!node) return;
    const measure = () => {
      const next = Math.floor(node.clientWidth);
      setContainerWidth((prev) => (prev === next ? prev : next));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [items.length, display]);

  const measuredWidths = useMemo(
    () => items.map((item) => tileWidths[item.src] ?? stripTileWidth()),
    [items, tileWidths],
  );

  if (items.length === 0) return null;

  if (display === "files") {
    return (
      <div className="my-2 flex flex-col gap-1" data-testid="chat-media-strip" data-display="files">
        {items.map((item, index) => (
          <span key={`${index}:${item.src}`} className="block min-w-0 max-w-full" data-testid="chat-media" data-kind="image" data-display="files">
            <MediaDownloadLink href={item.src} label={item.label} />
          </span>
        ))}
      </div>
    );
  }

  const gallery = contextGallery.length > items.length ? contextGallery : items;
  const dynamicCount = computeVisibleStripCount(containerWidth, measuredWidths, maxVisible ?? MAX_STRIP_TILES);
  const visibleCount = maxVisible !== undefined ? Math.min(dynamicCount, maxVisible) : dynamicCount;
  const visible = items.slice(0, visibleCount);
  const more = items.length - visible.length;
  const fallback = t("chat_media.image_fallback");
  const unavailable = t("chat_media.unavailable");

  const openAt = (stripIndex: number) => {
    const target = items[stripIndex];
    if (!target) return;
    if (gallery === items) {
      setOpenIndex(stripIndex);
      return;
    }
    const found = gallery.findIndex((entry) => entry.src === target.src);
    setOpenIndex(found >= 0 ? found : 0);
  };

  const activeItem = openIndex !== null ? (gallery[openIndex] ?? items[0]) : items[0];

  return (
    <Dialog.Root open={openIndex !== null} onOpenChange={(open) => { if (!open) setOpenIndex(null); }}>
      <div
        ref={stripRef}
        className="not-prose my-2 flex flex-nowrap items-stretch gap-2 overflow-hidden"
        data-testid="chat-media-strip"
      >
        {visible.map((item, index) => {
          const isFailed = failed.has(item.src);
          const revision = revisions[item.src] ?? 0;
          const showCaption = isMeaningfulLabel(item.label, fallback);
          return (
            <span
              key={`${index}:${item.src}`}
              data-testid="chat-media"
              data-kind="image"
              data-layout="strip"
              className="group relative flex h-[104px] min-w-[80px] max-w-[192px] shrink-0 items-center justify-center overflow-hidden rounded-xl border border-border/70 bg-muted/25"
            >
              {isFailed ? (
                <span
                  role="status"
                  title={`${item.label}: ${unavailable}`}
                  className="flex h-full w-28 flex-col items-center justify-center gap-1 px-2 text-center text-xs text-muted-foreground"
                >
                  <AlertCircle aria-hidden className="h-4 w-4 shrink-0" />
                  <span className="sr-only">{unavailable}</span>
                  <span className="w-full truncate">{item.label}</span>
                  <button
                    type="button"
                    onClick={() => {
                      setFailed((prev) => {
                        const next = new Set(prev);
                        next.delete(item.src);
                        return next;
                      });
                      setRevisions((prev) => ({ ...prev, [item.src]: (prev[item.src] ?? 0) + 1 }));
                    }}
                    className="shrink-0 rounded px-1.5 py-0.5 text-foreground underline focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {t("chat_media.retry")}
                  </button>
                </span>
              ) : (
                <>
                  <button
                    type="button"
                    aria-label={fill(t("chat_media.expand"), { file: item.label })}
                    onClick={() => openAt(index)}
                    onPointerEnter={() => prefetchViewerImage(item.src)}
                    onFocus={() => prefetchViewerImage(item.src)}
                    className="flex h-full w-full cursor-zoom-in items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                  >
                    <ChatThumbnail
                      key={revision}
                      src={item.src}
                      alt={item.label}
                      loading="lazy"
                      decoding="async"
                      onLoad={(event) => {
                        const width = stripTileWidth(event.currentTarget.naturalWidth, event.currentTarget.naturalHeight);
                        setTileWidths((prev) => (prev[item.src] === width ? prev : { ...prev, [item.src]: width }));
                      }}
                      onError={() => {
                        setFailed((prev) => new Set(prev).add(item.src));
                      }}
                      className="m-0 h-full w-auto max-w-full object-contain"
                    />
                  </button>
                  <span className="pointer-events-none absolute right-1.5 top-1.5 flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100">
                    <MediaOverlayDownload href={item.src} label={item.label} />
                    <span className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/70 bg-background/90 text-foreground shadow-sm">
                      <Maximize2 aria-hidden className="h-3 w-3" />
                    </span>
                  </span>
                  {showCaption ? (
                    <span className="pointer-events-none absolute bottom-1.5 left-1.5 max-w-[calc(100%-0.75rem)] truncate rounded-md bg-background/85 px-1.5 py-0.5 text-[11px] font-medium text-foreground backdrop-blur-sm opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                      {item.label}
                    </span>
                  ) : null}
                </>
              )}
            </span>
          );
        })}
        {more > 0 ? (
          <button
            type="button"
            data-testid="chat-media-strip-more"
            aria-label={fill(t("chat_media.more_images"), { count: more })}
            onClick={() => openAt(visible.length)}
            className="flex h-[104px] w-14 shrink-0 items-center justify-center rounded-xl border border-border/70 bg-muted/40 text-sm font-semibold tabular-nums text-foreground transition-colors hover:bg-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            +{more}
          </button>
        ) : null}
      </div>
      <MediaViewerContent
        src={activeItem.src}
        label={activeItem.label}
        items={gallery.length > 1 ? gallery : undefined}
        initialIndex={openIndex ?? 0}
      />
    </Dialog.Root>
  );
}
