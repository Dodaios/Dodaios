import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ImgHTMLAttributes } from "react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { forgetSentPreview, sentPreviewFor } from "./sentPreviews";

// Only rewrite the immutable raster URLs issued by the chat archive. Composer
// blobs, local drafts, animated formats and other endpoints keep their source.
const archive = /^\/api\/outputs\/chat-media-[a-f0-9]{24}\/files\/tasks\/chat\/artifacts\/files\/media\.(?:png|jpe?g|webp)\/download\?disposition=inline$/;

const recovered = /^\/api\/outputs\/\d{8}T\d{6}__generated-image__[a-f0-9]{16}\/files\/tasks\/chat\/artifacts\/files\/generated-image\.png\/download\?disposition=inline$/;

const THUMBNAIL_SIDE = 512;
const MAX_TRACKED_IMAGES = 64;
const MAX_PREFETCHED_IMAGES = 32;

function thumbnailUrl(src: string): string {
  return archive.test(src) || recovered.test(src) ? src + "&preview=chat" : src;
}

export interface PictureSize {
  width: number;
  height: number;
}

function rememberSize(map: Map<string, PictureSize>, key: string, size: PictureSize): void {
  if (size.width <= 0 || size.height <= 0) return;
  if (map.has(key)) map.delete(key);
  map.set(key, size);
  while (map.size > MAX_TRACKED_IMAGES) {
    const oldest = map.keys().next().value;
    if (oldest === undefined) break;
    map.delete(oldest);
  }
}

// Only a previously painted thumbnail may stand in while zooming. Opening
// an ordinary full-size picture must never trigger a second request.
const paintedSizes = new Map<string, PictureSize | null>();
// Natural dimensions of full-resolution images already decoded in this session,
// so reopening or hovering before clicking paints at final size on frame 0.
const loadedSizes = new Map<string, PictureSize>();
const prefetched = new Set<string>();

function rememberPainted(key: string, size: PictureSize | null): void {
  if (paintedSizes.has(key)) paintedSizes.delete(key);
  paintedSizes.set(key, size);
  while (paintedSizes.size > MAX_TRACKED_IMAGES) {
    const oldest = paintedSizes.keys().next().value;
    if (oldest === undefined) break;
    paintedSizes.delete(oldest);
  }
}

/** Warm the browser cache for a full-size picture on hover/focus or gallery navigation. */
export function prefetchViewerImage(src: string): void {
  if (!src || typeof Image === "undefined") return;
  const target = sentPreviewFor(src) ?? src;
  if (/^(?:blob|data):/i.test(target)) return;
  if (loadedSizes.has(target) || prefetched.has(target)) return;
  prefetched.add(target);
  while (prefetched.size > MAX_PREFETCHED_IMAGES) {
    const oldest = prefetched.values().next().value;
    if (oldest === undefined) break;
    prefetched.delete(oldest);
  }
  const img = new Image();
  img.decoding = "async";
  img.onload = () => {
    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
      rememberSize(loadedSizes, target, { width: img.naturalWidth, height: img.naturalHeight });
    }
  };
  img.onerror = () => {
    prefetched.delete(target);
  };
  img.src = target;
}

/** Test helper: clear module-level image dimension and prefetch caches. */
export function resetImageCaches(): void {
  paintedSizes.clear();
  loadedSizes.clear();
  prefetched.clear();
}

/** Keep the original URL in the viewer, downloads and event log. */
export function ChatThumbnail({
  src, alt, onError, onLoad, ...props
}: ImgHTMLAttributes<HTMLImageElement> & { src: string; alt: string }) {
  const sentPreview = sentPreviewFor(src);
  const [failedSentPreview, setFailedSentPreview] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const useSent = Boolean(sentPreview && failedSentPreview !== sentPreview);
  const display = useSent ? sentPreview! : unavailable === src ? src : thumbnailUrl(src);
  return (
    <img
      loading={useSent ? "eager" : "lazy"}
      decoding={useSent ? "sync" : "async"}
      {...props}
      src={display}
      alt={alt}
      onLoad={(event) => {
        const { naturalWidth, naturalHeight } = event.currentTarget;
        const size = naturalWidth > 0 && naturalHeight > 0
          ? { width: naturalWidth, height: naturalHeight }
          : null;
        if (useSent) {
          if (size) {
            rememberSize(loadedSizes, display, size);
            rememberSize(loadedSizes, src, size);
          }
        } else if (display !== src) {
          rememberPainted(display, size);
        }
        onLoad?.(event);
      }}
      onError={(event) => {
        if (useSent && sentPreview) {
          forgetSentPreview(sentPreview);
          setFailedSentPreview(sentPreview);
        } else if (display !== src) {
          setUnavailable(src);
        } else {
          onError?.(event);
        }
      }}
    />
  );
}

/**
 * How large the viewer draws a picture inside a box of free space: `fit`
 * shows it whole, `zoom` is the size a click switches to. A very long or very
 * wide picture would shrink to an unreadable strip when it must fit whole, so
 * it opens zoomed: it fills the free width (or height) and scrolls. Pictures
 * are never drawn larger than their own pixels.
 */
export function pictureScale(natural: PictureSize, box: PictureSize): { fit: number; zoom: number; startZoomed: boolean } {
  const fit = Math.min(box.width / natural.width, box.height / natural.height, 1);
  const tall = natural.height / natural.width > box.height / box.width;
  const fill = Math.min(tall ? box.width / natural.width : box.height / natural.height, 1);
  const startZoomed = fill >= fit * 2;
  return { fit, zoom: startZoomed ? fill : 1, startZoomed };
}

function tilePlaceholderSize(tile: PictureSize, box: PictureSize): CSSProperties {
  if (tile.width <= 0 || tile.height <= 0) {
    return { maxWidth: box.width, maxHeight: box.height };
  }
  const downscaled = Math.max(tile.width, tile.height) >= THUMBNAIL_SIDE;
  const ratio = Math.min(box.width / tile.width, box.height / tile.height, downscaled ? Infinity : 1);
  return {
    width: Math.max(1, Math.round(tile.width * ratio)),
    height: Math.max(1, Math.round(tile.height * ratio)),
    maxWidth: "none",
    maxHeight: "none",
  };
}

function viewportSize(): PictureSize {
  return { width: window.innerWidth, height: window.innerHeight };
}

/**
 * The picture of an open viewer. `area` is the share of the window it may
 * take. Reuses in-memory sent previews immediately, paints cached dimensions
 * on frame 0, keeps a scaled cached tile visible until the original has loaded,
 * and reserves a clean stage instead of collapsing to 0x0 on cold loads.
 */
export function ViewerPicture({ src, alt, className, area }: { src: string; alt: string; className: string; area: PictureSize }) {
  const t = useT();
  const sentPreview = sentPreviewFor(src);
  const [failedSentPreview, setFailedSentPreview] = useState<string | null>(null);
  const useSent = Boolean(sentPreview && failedSentPreview !== sentPreview);
  const effectiveSrc = useSent ? sentPreview! : src;
  const cachedNatural = loadedSizes.get(effectiveSrc) ?? loadedSizes.get(src) ?? null;

  const [complete, setComplete] = useState(() => cachedNatural !== null);
  const [natural, setNatural] = useState<PictureSize | null>(() => cachedNatural);
  const [zoomed, setZoomed] = useState<boolean | null>(null);
  const [viewport, setViewport] = useState(viewportSize);
  const imgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    const onResize = () => setViewport(viewportSize());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useLayoutEffect(() => {
    const node = imgRef.current;
    if (!node) return;
    node.setAttribute("fetchpriority", "high");
    if (!node.complete || node.naturalWidth <= 0 || node.naturalHeight <= 0) return;
    const measured = { width: node.naturalWidth, height: node.naturalHeight };
    rememberSize(loadedSizes, effectiveSrc, measured);
    if (effectiveSrc !== src) rememberSize(loadedSizes, src, measured);
    setNatural((prev) => (prev && prev.width === measured.width && prev.height === measured.height ? prev : measured));
    setComplete(true);
  }, [effectiveSrc, src]);

  const box = {
    width: Math.max(1, Math.floor(viewport.width * area.width)),
    height: Math.max(1, Math.floor(viewport.height * area.height)),
  };
  const scale = natural ? pictureScale(natural, box) : null;
  const canZoom = scale !== null && scale.zoom > scale.fit * 1.1;
  const isZoomed = canZoom && (zoomed ?? scale.startZoomed);
  const factor = scale ? (isZoomed ? scale.zoom : scale.fit) : null;
  const preview = !useSent ? thumbnailUrl(src) : effectiveSrc;
  const hasTile = preview !== effectiveSrc && paintedSizes.has(preview);
  const tileSize = hasTile ? (paintedSizes.get(preview) ?? null) : null;
  const showTile = !complete && hasTile;
  const showSkeleton = !complete && !showTile;

  const size: CSSProperties = natural && factor
    ? { width: Math.round(natural.width * factor), height: Math.round(natural.height * factor), maxWidth: "none", maxHeight: "none" }
    : showTile && tileSize
      ? tilePlaceholderSize(tileSize, box)
      : { maxWidth: box.width, maxHeight: box.height };

  const skeletonStyle: CSSProperties | undefined = showSkeleton
    ? { width: Math.min(box.width, 560), height: Math.min(box.height, 360) }
    : undefined;

  return (
    <div
      data-testid="chat-media-viewer-stage"
      data-zoomed={isZoomed || undefined}
      className="min-w-0 overflow-auto overscroll-contain rounded-lg"
      style={{ maxWidth: box.width, maxHeight: box.height }}
    >
      <button
        type="button"
        disabled={!canZoom}
        aria-label={canZoom ? t(isZoomed ? "chat_media.zoom_fit" : "chat_media.zoom_in") : undefined}
        aria-pressed={canZoom ? isZoomed : undefined}
        title={canZoom ? t(isZoomed ? "chat_media.zoom_fit" : "chat_media.zoom_in") : undefined}
        onClick={() => setZoomed(!isZoomed)}
        style={skeletonStyle}
        className={cn(
          "relative block rounded-lg p-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default",
          showSkeleton && "animate-pulse bg-muted/40",
          canZoom && (isZoomed ? "cursor-zoom-out" : "cursor-zoom-in"),
        )}
      >
        <img
          ref={imgRef}
          src={effectiveSrc}
          alt={alt}
          loading="eager"
          decoding="sync"
          onLoad={(event) => {
            const { naturalWidth, naturalHeight } = event.currentTarget;
            if (naturalWidth > 0 && naturalHeight > 0) {
              const measured = { width: naturalWidth, height: naturalHeight };
              rememberSize(loadedSizes, effectiveSrc, measured);
              if (effectiveSrc !== src) rememberSize(loadedSizes, src, measured);
              setNatural(measured);
            }
            setComplete(true);
          }}
          onError={() => {
            if (useSent && sentPreview) {
              forgetSentPreview(sentPreview);
              setFailedSentPreview(sentPreview);
              setNatural(null);
              setComplete(false);
            } else {
              setComplete(true);
            }
          }}
          className={className}
          style={showTile || showSkeleton ? { ...size, position: "absolute", inset: 0, opacity: 0 } : size}
        />
        {showTile && (
          <img
            src={preview}
            alt=""
            aria-hidden
            loading="eager"
            decoding="sync"
            className={className}
            style={size}
            onError={() => setComplete(true)}
          />
        )}
      </button>
    </div>
  );
}
