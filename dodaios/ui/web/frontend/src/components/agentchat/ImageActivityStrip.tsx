import { ChatThumbnail } from "./ChatThumbnail";
import * as Dialog from "@radix-ui/react-dialog";
import { Download, Eye, ImagePlus, LoaderCircle, Maximize2, RefreshCw } from "lucide-react";
import { useMemo, useState } from "react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { MediaViewerContent } from "./MediaPreview";
import { imageActivity, type InspectionPlacement, type Tile } from "./imageActivity";
import type { TurnItem } from "./reduce";

function ActivityPicture({ tile, index }: { tile: Tile; index: number }) {
  const t = useT();
  const [failed, setFailed] = useState("");
  const [attempt, setAttempt] = useState(0);
  const { src, mode, live, draft } = tile;
  const title = t(draft ? "chat_media.draft" : mode === "inspect" ? "chat_media.inspected" : "chat_media.created");
  const label = title + " " + (index + 1);
  const Icon = mode === "inspect" ? Eye : ImagePlus;
  return <div className={cn("group relative h-16 w-20 shrink-0 overflow-hidden rounded-lg border bg-muted/30",
    live ? "border-primary/60" : "border-border/70")} data-live={live} data-draft={draft}>
    {failed === src ? <button type="button" title={t("chat_media.unavailable")}
      onClick={() => { setFailed(""); setAttempt(n => n + 1); }}
      className="flex h-full w-full flex-col items-center justify-center gap-1 text-[11px] text-muted-foreground focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      <RefreshCw aria-hidden size={14} />{t("chat_media.retry")}
    </button> : <Dialog.Root>
      <Dialog.Trigger asChild>
        <button type="button" title={label} aria-label={fill(t("chat_media.expand"), { file: label })}
          className="relative flex h-full w-full cursor-zoom-in items-center justify-center rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
          <ChatThumbnail key={attempt} src={src} alt={label} decoding="async" loading={live ? "eager" : "lazy"}
            onError={() => setFailed(src)} className="m-0 h-full w-full object-contain" />
          <span className="absolute bottom-1 left-1 rounded bg-background/90 p-0.5 text-foreground shadow-sm">
            <Icon aria-hidden size={12} />
          </span>
          <Maximize2 aria-hidden className="absolute right-1 top-1 h-5 w-5 rounded bg-background/90 p-1 text-foreground opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" />
        </button>
      </Dialog.Trigger>
      <MediaViewerContent src={src} label={label} />
    </Dialog.Root>}
    {mode === "generate" && !draft && <a href={src} download aria-label={t("chat_media.download") + " · " + label}
      className="absolute bottom-1 right-1 rounded bg-background/90 p-1 text-foreground opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:ring-2 focus-visible:ring-ring [@media(hover:none)]:opacity-100">
      <Download aria-hidden size={12} />
    </a>}
  </div>;
}

export function ImageActivityStrip({ items, pending }: Pick<ReturnType<typeof imageActivity>, "items" | "pending">) {
  const t = useT();
  if (!items.length && !pending.length) return null;
  const labels = pending.map(mode => mode === "inspect" ? t("chat_media.inspecting") : t("chat_media.generating"));
  if (items.some(item => item.draft)) labels.push(t("chat_media.draft"));
  return <div className="not-prose min-w-0 max-w-full space-y-1.5 py-1" data-testid="image-activity">
    {labels.length > 0 && <div role="status" className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <LoaderCircle aria-hidden size={13} className="motion-safe:animate-spin" />
      {labels.join(" · ")}
    </div>}
    {items.length > 0 && <div className="flex max-w-full flex-nowrap gap-1.5 overflow-x-auto overscroll-x-contain pb-1">
      {pending.includes("generate") && !items.some(item => item.mode === "generate" && item.live) &&
        <span aria-hidden className="flex h-16 w-20 shrink-0 items-center justify-center rounded-lg border border-dashed border-border bg-muted/20 text-muted-foreground">
          <ImagePlus size={18} />
        </span>}
      {items.map((tile, index) => <ActivityPicture key={tile.draft ? "frame-" + index : tile.src} tile={tile} index={index} />)}
    </div>}
  </div>;
}

/** Keep original answer text available to exports and copy. Only fold automatic receipts on screen. */
export function useImageActivity(turn: TurnItem, inspections: InspectionPlacement = "turn") {
  const activity = useMemo(() => imageActivity(turn.blocks, turn.status, inspections), [turn.blocks, turn.status, inspections]);
  return { ...activity, strip: <ImageActivityStrip {...activity} /> };
}
