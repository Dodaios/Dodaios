import { useEffect, useState, type CSSProperties, type ImgHTMLAttributes } from "react";

import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

// Only rewrite the immutable raster URLs issued by the chat archive. Composer
// blobs, local drafts, animated formats and other endpoints keep their source.
const archive = /^\/api\/outputs\/chat-media-[a-f0-9]{24}\/files\/tasks\/chat\/artifacts\/files\/media\.(?:png|jpe?g|webp)\/download\?disposition=inline$/;

const recovered = /^\/api\/outputs\/\d{8}T\d{6}__generated-image__[a-f0-9]{16}\/files\/tasks\/chat\/artifacts\/files\/generated-image\.png\/download\?disposition=inline$/;

function thumbnailUrl(src: string): string {
  return archive.test(src) || recovered.test(src) ? src + "&preview=chat" : src;
}

// Only a previously painted thumbnail may stand in while zooming. Opening
// an ordinary full-size picture must never trigger a second request.
const painted = new Set<string>();

/** Keep the original URL in the viewer, downloads and event log. */
export function ChatThumbnail({
  src, alt, onError, onLoad, ...props
}: ImgHTMLAttributes<HTMLImageElement> & { src: string; alt: string }) {
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const display = unavailable === src ? src : thumbnailUrl(src);
  return (
    <img
      loading="lazy"
      decoding="async"
      {...props}
      src={display}
      alt={alt}
      onLoad={(event) => {
        if (display !== src) {
          painted.add(display);
          if (painted.size > 64) {
            const oldest = painted.values().next().value;
            if (oldest) painted.delete(oldest);
          }
        }
        onLoad?.(event);
      }}
      onError={(event) => {
        if (display !== src) setUnavailable(src);
        else onError?.(event);
      }}
    />
  );
}

export interface PictureSize {
  width: number;
  height: number;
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

function viewportSize(): PictureSize {
  return { width: window.innerWidth, height: window.innerHeight };
}

/**
 * The picture of an open viewer. `area` is the share of the window it may
 * take. Keeps a cached tile visible until the original has loaded; a click
 * switches between the whole picture and a readable, scrollable size.
 */
export function ViewerPicture({ src, alt, className, area }: { src: string; alt: string; className: string; area: PictureSize }) {
  const t = useT();
  const [complete, setComplete] = useState(false);
  const [natural, setNatural] = useState<PictureSize | null>(null);
  const [zoomed, setZoomed] = useState<boolean | null>(null);
  const [viewport, setViewport] = useState(viewportSize);
  useEffect(() => {
    const onResize = () => setViewport(viewportSize());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const box = {
    width: Math.max(1, Math.floor(viewport.width * area.width)),
    height: Math.max(1, Math.floor(viewport.height * area.height)),
  };
  const scale = natural ? pictureScale(natural, box) : null;
  const canZoom = scale !== null && scale.zoom > scale.fit * 1.1;
  const isZoomed = canZoom && (zoomed ?? scale.startZoomed);
  const factor = scale ? (isZoomed ? scale.zoom : scale.fit) : null;
  const size: CSSProperties = natural && factor
    ? { width: Math.round(natural.width * factor), height: Math.round(natural.height * factor), maxWidth: "none", maxHeight: "none" }
    : { maxWidth: box.width, maxHeight: box.height };
  const preview = thumbnailUrl(src);
  const showTile = !complete && preview !== src && painted.has(preview);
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
        className={cn(
          "relative block rounded-lg p-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default",
          canZoom && (isZoomed ? "cursor-zoom-out" : "cursor-zoom-in"),
        )}
      >
        <img
          src={src}
          alt={alt}
          decoding="async"
          onLoad={(event) => {
            const { naturalWidth, naturalHeight } = event.currentTarget;
            if (naturalWidth > 0 && naturalHeight > 0) setNatural({ width: naturalWidth, height: naturalHeight });
            setComplete(true);
          }}
          className={className}
          style={showTile ? { ...size, position: "absolute", inset: 0, opacity: 0 } : size}
        />
        {showTile && (
          <img src={preview} alt="" aria-hidden className={className} style={size} onError={() => setComplete(true)} />
        )}
      </button>
    </div>
  );
}
