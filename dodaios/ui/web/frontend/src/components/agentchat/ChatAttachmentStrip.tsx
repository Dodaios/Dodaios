import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { FileText, Film, ImageIcon, Loader2, Play, X } from "lucide-react";

import { attachmentMedia, type PendingAttachment } from "@/components/agentchat/useChatAttachments";
import type { ChatAttachment } from "@/lib/agentChatApi";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { MediaPreview, MediaViewerContent } from "./MediaPreview";
import type { UserAttachment } from "./userAttachment";

/** Stored display receipts use the same media viewer as ordinary chat messages. */
export function MessageAttachments({ files }: { files: UserAttachment[] }) {
  if (!files.length) return null;
  return <div data-testid="transcript-attachments" className="mt-2 flex min-w-0 flex-wrap gap-3 not-italic">
    {files.map((file, index) => <div key={`${file.url ?? file.name}-${index}`} className="min-w-0 max-w-full">
      {file.kind === "image" && file.url ? <MediaPreview src={file.url} label={file.name} kind="image" /> :
        <span className="inline-flex max-w-full flex-wrap gap-1 break-all rounded border border-border px-2 py-1 text-xs">
          {file.name} · {file.name.split(".").pop()}
          {file.sizeBytes !== undefined && ` · ${file.sizeBytes} B`}
        </span>}
    </div>)}
  </div>;
}

/**
 * A waiting file's picture. Pressing it opens the picture at full size, or
 * plays the video: the strip draws a 64-pixel cut of the file, too small to
 * check that it is the right screenshot before it is sent.
 */
function AttachmentPicture({
  src,
  name,
  media,
  onBroken,
  mediaClassName,
  fillWidth = false,
}: {
  src: string;
  name: string;
  media: "image" | "video";
  onBroken: () => void;
  mediaClassName: string;
  /** The card look gives the picture a fixed square; the thumbnail look lets it keep its width. */
  fillWidth?: boolean;
}) {
  const t = useT();
  return (
    <Dialog.Root>
      <Dialog.Trigger asChild>
        <button
          type="button"
          aria-label={fill(t("chat_media.expand"), { file: name })}
          data-testid={`chat-attachment-open-${name}`}
          className={cn(
            "relative block h-full shrink-0 cursor-zoom-in focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
            fillWidth && "w-full",
          )}
        >
          {media === "video" ? (
            <>
              <video src={src} muted playsInline preload="metadata" onError={onBroken} className={mediaClassName} />
              <span aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <span className="flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white">
                  <Play className="ml-0.5 h-3 w-3 fill-current" />
                </span>
              </span>
            </>
          ) : (
            <img src={src} alt="" onError={onBroken} className={mediaClassName} />
          )}
        </button>
      </Dialog.Trigger>
      <MediaViewerContent src={src} label={name} kind={media} />
    </Dialog.Root>
  );
}

/**
 * The files waiting to go in with the next message.
 *
 * Each card shows the picture itself — a video's first frame under a play
 * mark — whenever it can be drawn: from the bytes that passed through this
 * window, or from the backend's copy of a file that arrived by path. And it
 * says what was actually LEARNED from the file, not merely that one is
 * attached. That distinction is the whole feature: "screenshot.png" tells the
 * person nothing about whether the model will be able to see it, while
 * "described" and "not described" are the two outcomes they need to tell
 * apart BEFORE pressing Send — and the second happens for real, on any
 * install whose providers cannot see images.
 *
 * A near-twin of the Agentic IDE's terminal strip
 * (components/agentic/PromptAttachments) and deliberately not shared with it:
 * that one is hardcoded English, which is right inside a terminal composer
 * whose every other label is too, and wrong in a chat that speaks the app's
 * language everywhere else.
 */
export function ChatAttachmentStrip({
  attachments,
  pending = [],
  analyzing,
  onRemove,
  onRemovePending,
  previews = {},
  look = "card",
}: {
  attachments: ChatAttachment[];
  /** Optimistic previews shown immediately while dropped/pasted files upload and analyse. */
  pending?: PendingAttachment[];
  analyzing: number;
  onRemove: (name: string) => void;
  /** Cancel an in-flight pending attachment before the upload settles. */
  onRemovePending?: (id: string) => void;
  /** A picture per image or video attachment, keyed by its name. */
  previews?: Record<string, string>;
  /**
   * "thumbnail" shows the picture alone, with no name and no read receipt.
   * For composers whose agent opens the file itself (the thread view hands
   * a coding CLI the path), where whether the backend could describe the
   * file says nothing about whether the agent will see it.
   */
  look?: "card" | "thumbnail";
}) {
  const t = useT();
  // A picture that failed to load (an older backend, a file swept since)
  // falls back to the file's icon instead of an empty frame.
  const [broken, setBroken] = useState<Record<string, boolean>>({});
  if (attachments.length === 0 && pending.length === 0 && analyzing === 0) return null;
  if (look === "thumbnail") {
    return (
      <div data-testid="chat-attachments" className="flex max-h-40 shrink-0 flex-wrap items-center gap-2 overflow-y-auto scrollbar-jarvis">
        {attachments.map((item) => {
          const media = attachmentMedia(item);
          const preview = media && !broken[item.name] ? previews[item.name] : undefined;
          const Icon = media === "video" ? Film : item.kind === "image" ? ImageIcon : FileText;
          const markBroken = () => setBroken((prev) => ({ ...prev, [item.name]: true }));
          return (
            <span
              key={item.name}
              data-testid={`chat-attachment-${item.name}`}
              data-media={preview ? media : undefined}
              title={item.name}
              className={cn(
                "group/attachment relative flex h-16 shrink-0 items-center overflow-hidden rounded-xl border border-border bg-secondary",
                preview ? "max-w-[10rem]" : "max-w-[14rem] gap-2 px-3 text-muted-foreground",
              )}
            >
              {preview && media ? (
                <AttachmentPicture
                  src={preview}
                  name={item.name}
                  media={media}
                  onBroken={markBroken}
                  mediaClassName={cn("h-full w-auto max-w-[10rem] object-cover", media === "image" && "min-w-[4rem]")}
                />
              ) : (
                <>
                  <Icon className="h-4 w-4 shrink-0" aria-hidden />
                  <span className="truncate pr-3 text-xs font-medium text-foreground">{item.name}</span>
                </>
              )}
              <button
                type="button"
                aria-label={fill(t("agent_chat.attach_remove"), { file: item.name })}
                data-testid={`chat-attachment-remove-${item.name}`}
                onClick={() => onRemove(item.name)}
                className="absolute right-1 top-1 inline-flex h-5 w-5 items-center justify-center rounded-full bg-black/55 text-white opacity-0 transition-opacity hover:bg-black/75 focus-visible:opacity-100 focus-visible:ring-1 focus-visible:ring-ring group-hover/attachment:opacity-100 [@media(hover:none)]:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          );
        })}
        {pending.map((item) => {
          const preview = item.media && !broken[item.id] ? item.previewUrl : undefined;
          const markBroken = () => setBroken((prev) => ({ ...prev, [item.id]: true }));
          return (
            <span
              key={item.id}
              data-testid={`chat-attachment-pending-${item.name}`}
              data-pending="true"
              data-media={preview ? item.media ?? undefined : undefined}
              aria-busy="true"
              title={`${item.name} — ${t("agent_chat.attach_working")}`}
              className={cn(
                "group/attachment relative flex h-16 shrink-0 items-center overflow-hidden rounded-xl border border-border bg-secondary",
                preview ? "max-w-[10rem]" : "max-w-[14rem] gap-2 px-3 text-muted-foreground",
              )}
            >
              {preview && item.media ? (
                <>
                  {item.media === "video" ? (
                    <video
                      src={preview}
                      muted
                      playsInline
                      preload="metadata"
                      onError={markBroken}
                      className="h-full w-auto max-w-[10rem] object-cover opacity-85"
                    />
                  ) : (
                    <img
                      src={preview}
                      alt=""
                      onError={markBroken}
                      className="h-full min-w-[4rem] w-auto max-w-[10rem] object-cover opacity-85"
                    />
                  )}
                  <span
                    aria-hidden
                    className="pointer-events-none absolute bottom-1 right-1 flex h-5 w-5 items-center justify-center rounded-full bg-black/60 text-white"
                  >
                    <Loader2 className="h-3 w-3 animate-spin" />
                  </span>
                </>
              ) : (
                <>
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
                  <span className="truncate pr-3 text-xs font-medium text-foreground">{item.name}</span>
                </>
              )}
              {onRemovePending && (
                <button
                  type="button"
                  aria-label={fill(t("agent_chat.attach_remove"), { file: item.name })}
                  data-testid={`chat-attachment-pending-remove-${item.name}`}
                  onClick={() => onRemovePending(item.id)}
                  className="absolute right-1 top-1 inline-flex h-5 w-5 items-center justify-center rounded-full bg-black/55 text-white opacity-0 transition-opacity hover:bg-black/75 focus-visible:opacity-100 focus-visible:ring-1 focus-visible:ring-ring group-hover/attachment:opacity-100 [@media(hover:none)]:opacity-100"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </span>
          );
        })}
        {analyzing > 0 && pending.length === 0 && (
          <span
            data-testid="chat-attachment-working"
            aria-label={t("agent_chat.attach_working")}
            title={t("agent_chat.attach_working")}
            className="flex h-16 w-16 items-center justify-center rounded-xl border border-dashed border-border text-muted-foreground"
          >
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
          </span>
        )}
      </div>
    );
  }
  return (
    <div
      data-testid="chat-attachments"
      className="flex max-h-40 shrink-0 flex-wrap items-center gap-2 overflow-y-auto px-1 scrollbar-jarvis"
    >
      {attachments.map((item) => {
        const read = item.described_by !== "none" && item.detail.length > 0;
        const media = attachmentMedia(item);
        const preview = media && !broken[item.name] ? previews[item.name] : undefined;
        const Icon = media === "video" ? Film : item.kind === "image" ? ImageIcon : FileText;
        const markBroken = () => setBroken((prev) => ({ ...prev, [item.name]: true }));
        return (
          <span
            key={item.name}
            data-testid={`chat-attachment-${item.name}`}
            data-media={preview ? media : undefined}
            title={
              read
                ? `${item.detail.slice(0, 400)}${item.detail.length > 400 ? "…" : ""}`
                : item.note || item.name
            }
            className={cn(
              "group/attachment relative flex max-w-[16rem] items-center gap-2.5 rounded-xl border border-border bg-background/40 py-1 pl-1 pr-2",
              preview ? "h-16" : "h-12",
            )}
          >
            <span
              className={cn(
                "relative flex shrink-0 items-center justify-center overflow-hidden rounded-lg bg-secondary text-muted-foreground",
                preview ? "h-14 w-14" : "h-10 w-10",
              )}
            >
              {preview && media ? (
                <AttachmentPicture
                  src={preview}
                  name={item.name}
                  media={media}
                  onBroken={markBroken}
                  mediaClassName="h-full w-full object-cover"
                  fillWidth
                />
              ) : (
                <Icon className="h-4 w-4" aria-hidden />
              )}
            </span>
            <span className="flex min-w-0 flex-col pr-4">
              <span className="truncate text-xs font-medium text-foreground">{item.name}</span>
              <span
                className={cn(
                  "flex items-center gap-1 truncate text-micro",
                  read ? "text-muted-foreground" : "text-warning",
                )}
              >
                <span
                  aria-hidden
                  className={cn("h-1.5 w-1.5 shrink-0 rounded-full", read ? "bg-success" : "bg-warning")}
                />
                {read
                  ? item.described_by === "vision"
                    ? t("agent_chat.attach_described")
                    : t("agent_chat.attach_text_read")
                  : t("agent_chat.attach_not_described")}
              </span>
            </span>
            <button
              type="button"
              aria-label={fill(t("agent_chat.attach_remove"), { file: item.name })}
              data-testid={`chat-attachment-remove-${item.name}`}
              onClick={() => onRemove(item.name)}
              className="absolute right-1 top-1 inline-flex h-5 w-5 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-1 focus-visible:ring-ring"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        );
      })}
      {pending.map((item) => {
        const preview = item.media && !broken[item.id] ? item.previewUrl : undefined;
        const Icon = item.media === "video" ? Film : item.kind === "image" ? ImageIcon : FileText;
        const markBroken = () => setBroken((prev) => ({ ...prev, [item.id]: true }));
        return (
          <span
            key={item.id}
            data-testid={`chat-attachment-pending-${item.name}`}
            data-pending="true"
            data-media={preview ? item.media ?? undefined : undefined}
            aria-busy="true"
            title={`${item.name} — ${t("agent_chat.attach_working")}`}
            className={cn(
              "group/attachment relative flex max-w-[16rem] items-center gap-2.5 rounded-xl border border-border bg-background/40 py-1 pl-1 pr-2",
              preview ? "h-16" : "h-12",
            )}
          >
            <span
              className={cn(
                "relative flex shrink-0 items-center justify-center overflow-hidden rounded-lg bg-secondary text-muted-foreground",
                preview ? "h-14 w-14" : "h-10 w-10",
              )}
            >
              {preview && item.media ? (
                item.media === "video" ? (
                  <video
                    src={preview}
                    muted
                    playsInline
                    preload="metadata"
                    onError={markBroken}
                    className="h-full w-full object-cover opacity-85"
                  />
                ) : (
                  <img
                    src={preview}
                    alt=""
                    onError={markBroken}
                    className="h-full w-full object-cover opacity-85"
                  />
                )
              ) : (
                <Icon className="h-4 w-4" aria-hidden />
              )}
            </span>
            <span className="flex min-w-0 flex-col pr-4">
              <span className="truncate text-xs font-medium text-foreground">{item.name}</span>
              <span className="flex items-center gap-1 truncate text-micro text-muted-foreground">
                <Loader2 className="h-3 w-3 shrink-0 animate-spin" aria-hidden />
                {t("agent_chat.attach_working")}
              </span>
            </span>
            {onRemovePending && (
              <button
                type="button"
                aria-label={fill(t("agent_chat.attach_remove"), { file: item.name })}
                data-testid={`chat-attachment-pending-remove-${item.name}`}
                onClick={() => onRemovePending(item.id)}
                className="absolute right-1 top-1 inline-flex h-5 w-5 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </span>
        );
      })}
      {analyzing > 0 && pending.length === 0 && (
        <span
          data-testid="chat-attachment-working"
          className="flex h-12 items-center gap-2 rounded-xl border border-dashed border-border px-3 text-xs text-muted-foreground"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
          {t("agent_chat.attach_working")}
        </span>
      )}
    </div>
  );
}
