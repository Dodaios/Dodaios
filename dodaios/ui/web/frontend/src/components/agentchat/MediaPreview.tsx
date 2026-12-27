import type { EditTarget } from "./imageEdits";
import { ChatThumbnail, prefetchViewerImage, ViewerPicture } from "./ChatThumbnail";
import { createContext, lazy, Suspense, useContext, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, ChevronLeft, ChevronRight, Download, Image as ImageIcon, Maximize2, X } from "lucide-react";
import * as Dialog from "@radix-ui/react-dialog";

import { useCapabilities } from "@/hooks/useCapabilities";
import { fill, useT } from "@/i18n";
import { saveAppUrlOrDownload } from "@/lib/clipboard";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";

/** `page` is a self-contained HTML file an answer shows: drawn in the visual frame, never loaded as a page of the app. */
export type MediaKind = "image" | "video" | "audio" | "page";

export interface GalleryImage {
  src: string;
  label: string;
}

// The visual frame loads with the first page an answer shows.
const PagePreview = lazy(() => import("@/components/outputs/PagePreview").then(module => ({ default: module.PagePreview })));

/** Where the chat keeps the files an answer showed (`dodaios/agent_chat/media.py`). */
const CHAT_MEDIA_PREFIX = "/api/outputs/chat-media-";

/** The route that streams a media file a chat link names on this computer (`agent_chat_routes/files.py`). */
export const LOCAL_MEDIA_PATH = "/api/agent-chat/local-media";

/**
 * How a transcript draws its pictures: the picture itself, or only its name
 * and a download link. The Dodaios chat lists the pictures in answers as
 * files; the pictures the person sent are drawn in every transcript.
 */
export type PictureDisplay = "shown" | "files";

/** The picture display of the transcript a message sits in; pictures are shown unless a transcript lists them. */
export const PictureDisplayContext = createContext<PictureDisplay>("shown");

/**
 * Spatial treatment for pictures inside a transcript.
 * `"compact"` (coding threads in the Agentic IDE) caps standalone previews,
 * moves download/expand controls into a hover overlay, and groups consecutive
 * pictures into horizontal thumbnail strips.
 */
export type PictureLayout = "default" | "compact";

export const PictureLayoutContext = createContext<PictureLayout>("default");

/** Ordered drawable pictures belonging to the current answer or stretch, for gallery navigation in the lightbox. */
export const MediaGalleryContext = createContext<readonly GalleryImage[]>([]);

const EXTENSIONS: Record<string, MediaKind> = {
  png: "image", jpg: "image", jpeg: "image", gif: "image", webp: "image", avif: "image", svg: "image", bmp: "image",
  ico: "image", tif: "image", tiff: "image", heic: "image", heif: "image",
  mp4: "video", webm: "video", mov: "video", m4v: "video", ogv: "video",
  avi: "video", mkv: "video", mpeg: "video", mpg: "video", wmv: "video",
  mp3: "audio", wav: "audio", ogg: "audio", m4a: "audio", flac: "audio", aac: "audio",
};

/** True when `src` is a same-origin `blob:` URL created by this window. */
function isLocalBlobUrl(src: string): boolean {
  if (!/^blob:/i.test(src)) return false;
  const inner = src.slice(5);
  if (!inner || /^blob:/i.test(inner)) return false;
  return !/^[a-z][a-z0-9+.-]*:/i.test(inner) || !isRemoteMedia(inner);
}

export function safeMediaUrl(raw: string): string | null {
  if (/^data:image\/(?:png|jpeg|gif|webp|avif);base64,[a-zA-Z0-9+/=]+$/.test(raw) && raw.length <= 32 * 1024 * 1024) return raw;
  if (isLocalBlobUrl(raw)) return raw;
  try {
    const url = new URL(raw, "http://chat.local");
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    // Unarchived native paths must never turn into accidental app requests.
    if (!raw.startsWith("/") && !/^https?:\/\//i.test(raw)) return null;
    return raw;
  } catch { return null; }
}

/**
 * Whether an address lies outside the app. Drawing a picture, a video or a
 * sound from there makes this window ask a host the text chose, and the
 * address itself can carry what the text wants to tell that host. So such an
 * address is never loaded by drawing a message: it stays a link the reader
 * opens. What the app serves itself and `data:` pictures are not remote.
 *
 * Decided on the address as the browser resolves it: `//host/x` and `/\host/x`
 * begin like a path of the app and still lead to another host.
 */
export function isRemoteMedia(url: string): boolean {
  if (/^data:/i.test(url)) return false;
  if (/^blob:/i.test(url)) return !isLocalBlobUrl(url);
  try {
    return new URL(url, window.location.href).origin !== window.location.origin;
  } catch {
    return true; // An address nobody can read is not one of the app's.
  }
}

/**
 * Whether a local path names a file the local-media route serves: a picture,
 * video or sound, never SVG (it can carry script). The extension list is
 * `MEDIA_TYPES` in `dodaios/agent_chat/media.py`.
 */
export function localMediaKind(path: string): "image" | "video" | "audio" | null {
  const extension = path.split(".").pop()?.toLowerCase() ?? "";
  if (extension === "svg") return null;
  const kind = EXTENSIONS[extension];
  return kind === "image" || kind === "video" || kind === "audio" ? kind : null;
}

/** The local-media URL for a chat link's file target, resolved inside `cwd` (the chat's folder) when given. */
export function localMediaFileUrl(path: string, cwd = ""): string {
  const query = new URLSearchParams({ path });
  if (cwd) query.set("cwd", cwd);
  return `${LOCAL_MEDIA_PATH}?${query.toString()}`;
}

export function isSvgMedia(src: string): boolean {
  if (/^data:image\/svg\+xml/i.test(src)) return true;
  const url = new URL(src, "http://chat.local");
  return /\.svg(?:\/(?:download|raw|view))?$/i.test(url.pathname)
    || new URLSearchParams(url.hash.slice(1)).get("jarvis-media") === "image/svg+xml";
}

export function VisualPreviewButton({ label, onOpen }: { label: string; onOpen: () => void }) {
  const t = useT();
  return (
    <button type="button" data-testid="visual-preview" onClick={onOpen}
      className="my-2 inline-flex max-w-full items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm hover:bg-secondary">
      <ImageIcon className="h-4 w-4 shrink-0" aria-hidden />
      <span className="truncate">{label}</span>
      <span className="text-muted-foreground">{t("code_editor.preview")}</span>
    </button>
  );
}

export function mediaKind(raw: string): MediaKind | null {
  if (!safeMediaUrl(raw)) return null;
  if (raw.startsWith("data:image/")) return "image";
  const url = new URL(raw, "http://chat.local");
  const hint = new URLSearchParams(url.hash.slice(1)).get("jarvis-media")?.split("/")[0];
  if (hint === "image" || hint === "video" || hint === "audio") return hint;
  let path: string;
  try { path = decodeURIComponent(url.pathname); } catch { return null; }
  path = path.replace(/\/(download|raw|view)$/, "");
  const extension = path.split(".").pop()?.toLowerCase() ?? "";
  // Only a page the chat stored itself is drawn; a web address ending in .html stays a link.
  if ((extension === "html" || extension === "htm") && raw.startsWith(CHAT_MEDIA_PREFIX)) return "page";
  return EXTENSIONS[extension] ?? null;
}

/**
 * Value for `<a download>`: let `/api/outputs/` provide its real filename via
 * `Content-Disposition`, derive an extension for `data:` URLs, and reuse clean
 * filenames (like `shot.png`) without turning prose alt text into a filename.
 */
function downloadAttr(href: string, label: string): true | string {
  if (href.startsWith("/api/outputs/")) return true;
  const dataMatch = /^data:(?:image|video)\/([a-z0-9+.-]+);/i.exec(href);
  if (dataMatch) {
    const subtype = dataMatch[1].toLowerCase().replace(/[^a-z0-9]/g, "");
    const ext = subtype === "jpeg" ? "jpg" : subtype;
    return `media.${ext || "bin"}`;
  }
  const clean = label.trim();
  if (clean && !/[\\/:*?"<>|]/.test(clean) && /\.[a-z0-9]{1,5}$/i.test(clean)) return clean;
  return true;
}

/** Whether `src` is a same-origin, `data:`, or local `blob:` URL safe for direct download. */
export function localMediaUrl(src: string): string | null {
  const safe = safeMediaUrl(src);
  if (!safe || isRemoteMedia(safe)) return null;
  try {
    const url = new URL(safe, window.location.href);
    if (url.protocol === "data:" || url.protocol === "blob:") return url.href;
    // Keep a same-origin path relative to the app. A normalized double slash
    // would become an authority when put back into an href or src attribute.
    if (url.origin !== window.location.origin || !/^\/(?!\/)/.test(url.pathname)) return null;
    return url.pathname + url.search + url.hash;
  } catch {
    return null;
  }
}

function isDownloadableUrl(src: string): boolean {
  return localMediaUrl(src) !== null;
}

/** True when a caption carries information beyond the generic fallback word ("image"). */
export function isMeaningfulLabel(label: string, fallback: string): boolean {
  const trimmed = label.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  return lower !== fallback.toLowerCase() && lower !== "image";
}

// The share of the window a picture may take: a gallery keeps room for its
// arrows and thumbnails.
const GALLERY_AREA = { width: 0.78, height: 0.72 };
const SINGLE_AREA = { width: 0.9, height: 0.8 };

function resolveGalleryIndex(items: readonly GalleryImage[] | undefined, src: string): number {
  if (!items || items.length === 0) return 0;
  const found = items.findIndex((item) => item.src === src);
  return found >= 0 ? found : 0;
}

const ImageEditor = lazy(() => import("./ImageEditor"));
export const ImageEditContext = createContext<EditTarget | null>(null);

function ViewerBody({
  src,
  label,
  kind,
  items,
  initialIndex,
}: {
  src: string;
  label: string;
  kind: "image" | "video";
  items?: readonly GalleryImage[];
  initialIndex?: number;
}) {
  const t = useT();
  const target = useContext(ImageEditContext);
  const gallery = useMemo(() => {
    if (kind !== "image" || !items) return null;
    const local = items.flatMap((item, position) => {
      const url = localMediaUrl(item.src);
      return url ? [{ ...item, src: url, position }] : [];
    });
    return local.length > 1 ? local : null;
  }, [items, kind]);
  const selected = gallery?.findIndex(item => item.position === initialIndex) ?? -1;
  const start = selected >= 0
    ? selected
    : resolveGalleryIndex(gallery ?? undefined, localMediaUrl(src) ?? "");
  const [index, setIndex] = useState(start);

  useEffect(() => {
    setIndex(start);
  }, [start, src]);

  useEffect(() => {
    if (!gallery) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLTextAreaElement) return;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        setIndex((current) => Math.max(0, current - 1));
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        setIndex((current) => Math.min(gallery.length - 1, current + 1));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [gallery]);

  useEffect(() => {
    if (!gallery) return;
    if (index > 0) prefetchViewerImage(gallery[index - 1].src);
    if (index < gallery.length - 1) prefetchViewerImage(gallery[index + 1].src);
  }, [gallery, index]);

  const active = gallery ? (gallery[index] ?? { src, label }) : { src, label };
  const visibleSrc = localMediaUrl(active.src);
  if (!visibleSrc) return <Dialog.Title>{t("chat_media.unavailable")}</Dialog.Title>;

  return (
    <>
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Dialog.Title className="min-w-0 truncate text-sm font-medium">{active.label}</Dialog.Title>
          {gallery ? (
            <span
              data-testid="chat-media-gallery-count"
              className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-xs tabular-nums text-muted-foreground"
            >
              {fill(t("chat_media.gallery_position"), { current: index + 1, total: gallery.length })}
            </span>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <a
              href={visibleSrc}
              download={downloadAttr(visibleSrc, active.label)}
              aria-label={`${t("chat_media.download")} · ${active.label}`}
              title={t("chat_media.download")}
              data-testid="chat-media-viewer-download"
              className="not-prose inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground no-underline transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <Download aria-hidden className="h-4 w-4" />
          </a>
          <Dialog.Close
            aria-label={t("common.close")}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X aria-hidden className="h-4 w-4" />
          </Dialog.Close>
        </div>
      </div>

      {kind === "video" ? (
        <video src={visibleSrc} aria-label={active.label} controls autoPlay playsInline className="mx-auto max-h-[80vh] max-w-full rounded bg-muted" />
      ) : (
        <div className="relative flex items-center justify-center gap-2">
          {gallery ? (
            <button
              type="button"
              aria-label={t("chat_media.previous")}
              disabled={index <= 0}
              onClick={() => setIndex((current) => Math.max(0, current - 1))}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border bg-background/90 text-foreground shadow-sm transition-colors hover:bg-secondary disabled:pointer-events-none disabled:opacity-30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <ChevronLeft aria-hidden className="h-4 w-4" />
            </button>
          ) : null}
          {target ? <Suspense fallback={<span>{t("common.loading")}</span>}>
            <ImageEditor key={JSON.stringify([target.sessionId, visibleSrc])} target={target} src={visibleSrc} label={active.label} />
          </Suspense> : <ViewerPicture
            key={visibleSrc}
            src={visibleSrc}
            alt={active.label}
            className="block rounded-lg object-contain"
            area={gallery ? GALLERY_AREA : SINGLE_AREA}
          />}
          {gallery ? (
            <button
              type="button"
              aria-label={t("chat_media.next")}
              disabled={index >= gallery.length - 1}
              onClick={() => setIndex((current) => Math.min(gallery.length - 1, current + 1))}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border bg-background/90 text-foreground shadow-sm transition-colors hover:bg-secondary disabled:pointer-events-none disabled:opacity-30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <ChevronRight aria-hidden className="h-4 w-4" />
            </button>
          ) : null}
        </div>
      )}

      {gallery ? (
        <div
          data-testid="chat-media-gallery-thumbs"
          className="flex max-w-full items-center justify-center gap-1.5 overflow-x-auto pt-1"
        >
          {gallery.map((item, itemIndex) => (
            <button
              key={`${itemIndex}:${item.src}`}
              type="button"
              aria-label={item.label}
              aria-current={itemIndex === index ? "true" : undefined}
              onClick={() => setIndex(itemIndex)}
              onPointerEnter={() => prefetchViewerImage(item.src)}
              onFocus={() => prefetchViewerImage(item.src)}
              className={cn(
                "flex h-11 w-14 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted/30 p-0.5 transition-opacity focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                itemIndex === index ? "border-accent opacity-100 ring-2 ring-accent/35" : "border-border/60 opacity-65 hover:opacity-100",
              )}
            >
              <ChatThumbnail src={item.src} alt="" loading="eager" decoding="sync" className="h-full w-full object-contain" />
            </button>
          ))}
        </div>
      ) : null}
    </>
  );
}

/**
 * The enlarged picture, or the playing video, of an open dialog. One viewer
 * for a picture in a message and for a file still waiting in a composer.
 * Only local, downloadable media may be loaded by this viewer.
 */
export function MediaViewerContent({
  src,
  label,
  kind = "image",
  items,
  initialIndex,
}: {
  src: string;
  label: string;
  kind?: "image" | "video";
  items?: readonly GalleryImage[];
  initialIndex?: number;
}) {
  return (
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-background/85 backdrop-blur-sm" />
      <Dialog.Content
        aria-describedby={undefined}
        data-testid="chat-media-viewer"
        className="fixed left-1/2 top-1/2 z-50 flex max-h-[95vh] w-max max-w-[95vw] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-auto rounded-xl border border-border bg-background p-4 text-foreground shadow-xl"
      >
        <ViewerBody src={src} label={label} kind={kind} items={items} initialIndex={initialIndex} />
      </Dialog.Content>
    </Dialog.Portal>
  );
}

/** Compact icon-only download button overlaid on a picture corner on hover. */
export function MediaOverlayDownload({ href, label }: { href: string; label: string }) {
  const t = useT();
  const downloadable = isDownloadableUrl(href);
  const action = t(downloadable ? "chat_media.download" : "chat_media.open_file");
  return (
    <a
      href={href}
      download={downloadable ? downloadAttr(href, label) : undefined}
      aria-label={`${action} · ${label}`}
      title={action}
      data-testid="chat-media-download"
      onClick={(event) => {
        event.stopPropagation();
        if (!downloadable) {
          event.preventDefault();
          void openExternalUrl(absoluteAddress(href));
        }
      }}
      className="not-prose pointer-events-auto inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/70 bg-background/90 text-foreground no-underline shadow-sm transition-colors hover:bg-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <Download aria-hidden className="h-3.5 w-3.5" />
    </a>
  );
}

/** Top-right hover/focus overlay carrying the download icon and expand cue. */
function ImageHoverOverlay({ href, label, bare }: { href: string; label: string; bare: boolean }) {
  return (
    <span
      data-testid="chat-media-actions"
      className="not-prose pointer-events-none absolute right-1.5 top-1.5 flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100"
    >
      {!bare ? <MediaOverlayDownload href={href} label={label} /> : null}
      <span className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/70 bg-background/90 text-foreground shadow-sm">
        <Maximize2 aria-hidden className="h-3 w-3" />
      </span>
    </span>
  );
}

/**
 * An inline link to an archived app-served image (for example in legacy threads
 * persisted before plain image links stopped being rewritten). Stays inline so
 * prose never breaks across lines, and opens the full lightbox on click.
 */
export function InlineImageLink({ src, label }: { src: string; label: string }) {
  const [open, setOpen] = useState(false);
  const safe = safeMediaUrl(src);
  if (!safe) return <span>{label}</span>;
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <a
        href={safe}
        data-testid="chat-inline-image-link"
        className="not-prose group inline cursor-pointer rounded-sm font-medium text-accent no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          setOpen(true);
        }}
      >
        <ImageIcon aria-hidden className="mr-[0.25em] inline-block h-[1em] w-[1em] shrink-0 align-[-0.15em] text-muted-foreground" />
        <span className="underline decoration-transparent decoration-1 underline-offset-[0.2em] transition-colors group-hover:decoration-current motion-reduce:transition-none">
          {label}
        </span>
      </a>
      <MediaViewerContent src={safe} label={label} />
    </Dialog.Root>
  );
}

/**
 * Image, video, or audio that a chat message can show without the markdown parser.
 * `bare` draws only the picture itself (no margin, no download line): a
 * thread's screenshot under its line. In a transcript that lists its pictures
 * as files, an image is its download link alone. `thumb` draws the picture
 * as a small fixed tile, cropped to fill it, the way a sent picture stands
 * above the person's message; a click opens it in full.
 *
 * Only what the app serves itself (and a `data:` picture) is drawn. A remote
 * address is the same link in every transcript, whatever its kind, and opens
 * in the browser on a click (`isRemoteMedia`).
 */
export function MediaPreview({
  src,
  label,
  kind,
  bare = false,
  thumb = false,
  eager = false,
  gallery,
  thumbClassName,
}: {
  src: string;
  label: string;
  kind: MediaKind;
  bare?: boolean;
  thumb?: boolean;
  /** Prioritize immediate paint (e.g. user-attached prompt images) over lazy offscreen deferral. */
  eager?: boolean;
  gallery?: readonly GalleryImage[];
  /** Optional class override for thumbnail tiles (e.g. smaller subtle chat screenshots). */
  thumbClassName?: string;
}) {
  const t = useT();
  const native = useCapabilities().data?.native_file_actions === true;
  const display = useContext(PictureDisplayContext);
  const layout = useContext(PictureLayoutContext);
  const contextGallery = useContext(MediaGalleryContext);
  const [preview, setPreview] = useState<string | null>(null);
  const [failedSource, setFailedSource] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [revision, setRevision] = useState(0);
  const safe = safeMediaUrl(src);
  const failed = !safe || failedSource === src;
  const unavailable = t("chat_media.unavailable");
  const playerRef = useRef<HTMLMediaElement | null>(null);
  useEffect(() => {
    const player = playerRef.current;
    return () => {
      if (!player) return;
      if (!player.paused) player.pause();
      if (player.networkState !== player.NETWORK_EMPTY) {
        player.removeAttribute("src");
        player.load();
      }
    };
  }, [safe, kind, failed, revision]);
  const remote = safe !== null && isRemoteMedia(safe);
  if (safe && (remote || ((kind === "image" || kind === "page") && display === "files"))) {
    return (
      <span className="block min-w-0 max-w-full" data-testid="chat-media" data-kind={kind} data-display="files" data-remote={remote || undefined}>
        <MediaDownloadLink href={safe} label={label} />
      </span>
    );
  }
  if (safe && preview !== safe && (kind === "page" || (kind === "image" && isSvgMedia(safe)))) {
    return <VisualPreviewButton label={label} onOpen={() => setPreview(safe)} />;
  }
  // The page's figure brings its own margins, caption and download.
  if (kind === "page" && safe) {
    return (
      <span className="block min-w-0 max-w-full" data-testid="chat-media" data-kind="page">
        <Suspense fallback={null}><PagePreview src={safe} label={label} /></Suspense>
      </span>
    );
  }
  const activeGallery = gallery && gallery.length > 0 ? gallery : contextGallery;
  const compactImage = layout === "compact" && kind === "image" && !thumb;
  const showCaption = compactImage && !bare && isMeaningfulLabel(label, t("chat_media.image_fallback"));

  if (compactImage && !failed && safe) {
    return (
      <Dialog.Root open={expanded} onOpenChange={setExpanded}>
        <span
          className={cn("block min-w-0 max-w-full", !bare && "my-2")}
          data-testid="chat-media"
          data-kind="image"
          data-layout="compact"
        >
          <span className="group relative inline-flex max-w-full overflow-hidden rounded-xl border border-border/70 bg-muted/25">
            <Dialog.Trigger asChild>
              <button
                type="button"
                aria-label={fill(t("chat_media.expand"), { file: label })}
                onPointerEnter={() => prefetchViewerImage(safe)}
                onFocus={() => prefetchViewerImage(safe)}
                className="block max-w-full cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChatThumbnail
                  key={revision}
                  src={safe}
                  alt={label}
                  loading={eager ? "eager" : "lazy"}
                  decoding={eager ? "sync" : "async"}
                  onError={() => { setFailedSource(src); setExpanded(false); }}
                  className={cn(
                    "m-0 block object-contain",
                    bare ? "max-h-48 max-w-[min(100%,320px)]" : "max-h-[200px] max-w-[min(100%,320px)]",
                  )}
                />
              </button>
            </Dialog.Trigger>
            <ImageHoverOverlay href={safe} label={label} bare={bare} />
            {showCaption ? (
              <span className="pointer-events-none absolute bottom-1.5 left-1.5 max-w-[calc(100%-0.75rem)] truncate rounded-md bg-background/85 px-1.5 py-0.5 text-[11px] font-medium text-foreground backdrop-blur-sm opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                {label}
              </span>
            ) : null}
          </span>
          <MediaViewerContent src={safe} label={label} items={activeGallery.length > 1 ? activeGallery : undefined} />
        </span>
      </Dialog.Root>
    );
  }

  return (
    <Dialog.Root open={expanded} onOpenChange={setExpanded}>
      <span className={cn("block min-w-0 max-w-full", !bare && "my-3")} data-testid="chat-media" data-kind={kind}>
        {failed ? thumb ? (
          <span
            role="status"
            title={`${label}: ${unavailable}`}
            // A picture that will not load keeps its tile, so the row stays a row.
            className={cn(
              "flex h-32 w-44 max-w-full flex-col items-center justify-center gap-1.5 rounded-lg border border-border/60 bg-muted/30 px-2 text-center text-xs text-muted-foreground",
              thumbClassName,
            )}
          >
            <AlertCircle aria-hidden className="h-4 w-4 shrink-0" />
            <span className="sr-only">{unavailable}</span>
            <span className="w-full truncate">{label}</span>
            {safe ? <button type="button" onClick={() => { setFailedSource(null); setRevision(value => value + 1); }} className="shrink-0 rounded px-2 py-0.5 text-foreground underline focus-visible:ring-2 focus-visible:ring-ring">{t("chat_media.retry")}</button> : null}
          </span>
        ) : (
          <span role="status" className="flex items-center gap-2 py-3 text-sm text-muted-foreground">
            <AlertCircle aria-hidden className="h-4 w-4 shrink-0" />{unavailable}
            {safe ? <button type="button" onClick={() => { setFailedSource(null); setRevision(value => value + 1); }} className="shrink-0 rounded px-2 py-1 text-foreground underline focus-visible:ring-2 focus-visible:ring-ring">{t("chat_media.retry")}</button> : null}
          </span>
        ) : kind === "image" ? thumb ? (
          <Dialog.Trigger asChild>
            <button
              type="button"
              aria-label={fill(t("chat_media.expand"), { file: label })}
              onPointerEnter={() => prefetchViewerImage(safe!)}
              onFocus={() => prefetchViewerImage(safe!)}
              // A thumbnail is a fixed tile, so the row never moves while the
              // picture loads, however wide or tall the picture is.
              className={cn(
                "group relative block h-32 w-44 max-w-full cursor-zoom-in overflow-hidden rounded-lg border border-border/60 bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                thumbClassName,
              )}
            >
              <ChatThumbnail
                key={revision}
                src={safe!}
                alt={label}
                loading={eager ? "eager" : "lazy"}
                onError={() => { setFailedSource(src); setExpanded(false); }}
                className="m-0 h-full w-full max-w-full object-cover"
              />
              <Maximize2 aria-hidden className="absolute bottom-1.5 right-1.5 h-5 w-5 rounded bg-background/90 p-1 text-foreground opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100" />
            </button>
          </Dialog.Trigger>
        ) : (
          <span className="group relative inline-block max-w-full align-top">
            <Dialog.Trigger asChild>
              <button
                type="button"
                aria-label={fill(t("chat_media.expand"), { file: label })}
                className="block max-w-full cursor-zoom-in rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <img
                  key={revision}
                  src={safe!}
                  alt={label}
                  loading={eager ? "eager" : "lazy"}
                  decoding={eager ? "sync" : "async"}
                  onError={() => { setFailedSource(src); setExpanded(false); }}
                  className={cn("m-0 block max-w-full rounded-lg object-contain", bare ? "max-h-[440px] border border-border/70" : "max-h-[520px]")}
                />
              </button>
            </Dialog.Trigger>
            <ImageHoverOverlay href={safe!} label={label} bare={bare} />
          </span>
        ) : kind === "video" ? (
          <video
            ref={node => { playerRef.current = node; }}
            key={`${revision}:${safe}`}
            src={safe!}
            aria-label={label}
            controls
            controlsList={native ? "nodownload" : undefined}
            playsInline
            preload="metadata"
            onError={() => { setFailedSource(src); setExpanded(false); }}
            className="max-h-[520px] w-full rounded-lg bg-muted"
          />
        ) : (
          <audio
            ref={node => { playerRef.current = node; }}
            key={`${revision}:${safe}`}
            src={safe!}
            aria-label={label}
            controls
            controlsList={native ? "nodownload" : undefined}
            preload="metadata"
            onError={() => { setFailedSource(src); setExpanded(false); }}
            className="w-full"
          />
        )}
        {bare || (kind === "image" && !failed && safe) ? null : safe ? <MediaDownloadLink href={safe} label={label} /> : <span className="text-xs text-muted-foreground">{label}</span>}
        {kind === "image" && safe ? <MediaViewerContent src={safe} label={label} items={activeGallery.length > 1 ? activeGallery : undefined} /> : null}
      </span>
    </Dialog.Root>
  );
}

/**
 * A picture in a Markdown text, drawn by the rule of a chat message
 * (`MediaPreview`): what the app serves itself is shown, a remote address
 * stays a link. For every Markdown renderer besides the chat's own that draws
 * text the person did not write (a trace, the profile, a memory, a document
 * an agent made): the plain `<img>` it would draw otherwise loads whatever
 * address the text names.
 */
export function MarkdownPicture({ src, alt }: { src?: string; alt?: string }) {
  const t = useT();
  const address = src ?? "";
  return <MediaPreview src={address} label={alt || t("chat_media.image_fallback")} kind={mediaKind(address) ?? "image"} />;
}

/** The `components` of a Markdown renderer that draws its pictures by that rule. */
export const MARKDOWN_PICTURES = { img: MarkdownPicture };

/** The address as the browser resolves it; as written when it cannot be read. */
function absoluteAddress(href: string): string {
  try { return new URL(href, window.location.href).href; } catch { return href; }
}

/**
 * A picture's or file's link under it: a file the chat stored downloads, any other address opens outside the app.
 * A remote address shows where it leads when the pointer rests on it: the link's words are the answer's own.
 */
export function MediaDownloadLink({ href, label }: { href: string; label: string }) {
  const t = useT();
  const native = useCapabilities().data?.native_file_actions === true;
  const pushToast = useEventStore(s => s.pushToast);
  // A file the app itself serves — an archived answer file or a local media
  // link — downloads; any other address opens outside the app.
  const downloadable = href.startsWith("/api/outputs/") || href.startsWith(LOCAL_MEDIA_PATH);
  return <a href={href} download={downloadable ? true : undefined}
    title={isRemoteMedia(href) ? absoluteAddress(href) : undefined}
    onClick={event => {
      if (!downloadable) {
        event.preventDefault();
        void openExternalUrl(absoluteAddress(href));
        return;
      }
      if (native) {
        event.preventDefault();
        void saveAppUrlOrDownload({ url: href, filename: label, native: true, strict: true })
          .then(saved => {
            if (saved) {
              pushToast("success", `${t("session_detail.saved_to_downloads")} ${saved.savedPath}`, {
                filePath: saved.savedPath,
                filename: saved.filename,
              });
            }
          })
          .catch(() => {
            pushToast("error", t("common.error"));
          });
      }
    }} className="mt-1 inline-flex items-center gap-1.5 text-xs text-muted-foreground underline underline-offset-2">
    <Download aria-hidden className="h-3 w-3" />{t(downloadable ? "chat_media.download" : "chat_media.open_file")} · {label}
  </a>;
}
