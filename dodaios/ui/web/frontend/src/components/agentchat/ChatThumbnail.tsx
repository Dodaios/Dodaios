import { useState, type ImgHTMLAttributes } from "react";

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

/** Keep a cached tile visible until the original has loaded in the viewer. */
export function ViewerPicture({ src, alt, className }: { src: string; alt: string; className: string }) {
  const [complete, setComplete] = useState(false);
  const preview = thumbnailUrl(src);
  const showTile = !complete && preview !== src && painted.has(preview);
  return (
    <span className="relative block min-w-0">
      <img
        src={src}
        alt={alt}
        decoding="async"
        onLoad={() => setComplete(true)}
        className={className}
        style={showTile ? { position: "absolute", inset: 0, opacity: 0 } : undefined}
      />
      {showTile && (
        <img src={preview} alt="" aria-hidden className={className} onError={() => setComplete(true)} />
      )}
    </span>
  );
}
