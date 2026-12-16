import { ChatThumbnail, prefetchViewerImage } from "@/components/agentchat/ChatThumbnail";
import { useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { FileText, Image as ImageIcon } from "lucide-react";

import { mediaKind, MediaViewerContent, localMediaUrl, type GalleryImage } from "@/components/agentchat/MediaPreview";
import { forgetSentPreview, sentPreviewFor } from "@/components/agentchat/sentPreviews";
import type { UserAttachment } from "@/components/agentchat/reduce";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";

function isSentImage(file: UserAttachment): file is UserAttachment & { url: string } {
  if (!file.url) return false;
  const safe = localMediaUrl(file.url);
  if (!safe) return false;
  const kind = mediaKind(safe);
  return kind === "image" || (file.kind === "image" && kind !== "video" && kind !== "audio");
}

/** A picture sent with a message: a thumbnail that opens in full on a click. */
function SentPicture({
  src,
  name,
  gallery,
  initialIndex,
}: {
  src: string;
  name: string;
  gallery?: readonly GalleryImage[];
  initialIndex?: number;
}) {
  const t = useT();
  const preview = useMemo(() => sentPreviewFor(src), [src]);
  const [fallbackToServer, setFallbackToServer] = useState(false);
  const [broken, setBroken] = useState(false);
  const displaySrc = !fallbackToServer && preview ? preview : src;
  if (broken) {
    return (
      <span
        data-testid="thread-sent-picture-fallback"
        className="inline-flex max-w-[240px] items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-1 text-xs text-muted-foreground"
      >
        <ImageIcon aria-hidden className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{name}</span>
      </span>
    );
  }
  return (
    <Dialog.Root>
      <Dialog.Trigger asChild>
        <button
          type="button"
          aria-label={fill(t("chat_media.expand"), { file: name })}
          data-testid="thread-sent-picture"
          onPointerEnter={() => prefetchViewerImage(displaySrc)}
          onFocus={() => prefetchViewerImage(displaySrc)}
          className="block shrink-0 cursor-zoom-in rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ChatThumbnail
            src={displaySrc}
            alt={name}
            draggable={false}
            loading={preview ? "eager" : "lazy"}
            onError={() => {
              if (displaySrc !== src) {
                forgetSentPreview(displaySrc);
                setFallbackToServer(true);
              } else {
                setBroken(true);
              }
            }}
            className="h-24 max-w-[200px] rounded-lg border border-border object-cover"
          />
        </button>
      </Dialog.Trigger>
      <MediaViewerContent src={displaySrc} label={name} items={gallery} initialIndex={initialIndex} />
    </Dialog.Root>
  );
}

/** The files of one message inside its bubble: pictures as thumbnails, anything else as a chip. */
export function SentFiles({ files, hasBody = true }: { files: readonly UserAttachment[]; hasBody?: boolean }) {
  if (files.length === 0) return null;
  const gallery: GalleryImage[] = [];
  const galleryIndex = new Map<number, number>();
  files.forEach((file, index) => {
    if (isSentImage(file)) {
      galleryIndex.set(index, gallery.length);
      gallery.push({ src: file.url, label: file.name });
    }
  });
  const sharedGallery = gallery.length > 1 ? gallery : undefined;
  return (
    <div data-testid="thread-sent-files" className={cn("flex flex-wrap justify-end gap-2", hasBody && "mb-2")}>
      {files.map((file, index) =>
        isSentImage(file) ? (
          <SentPicture
            key={`${index}:${file.url}`}
            src={file.url}
            name={file.name}
            gallery={sharedGallery}
            initialIndex={galleryIndex.get(index)}
          />
        ) : (
          <span
            key={`${index}:${file.name}`}
            className="inline-flex max-w-[240px] items-center gap-1.5 rounded-md border border-border bg-background/60 px-2 py-1 text-xs text-muted-foreground"
          >
            {file.kind === "image" ? (
              <ImageIcon aria-hidden className="h-3.5 w-3.5 shrink-0" />
            ) : (
              <FileText aria-hidden className="h-3.5 w-3.5 shrink-0" />
            )}
            <span className="truncate">{file.name}</span>
          </span>
        ),
      )}
    </div>
  );
}
