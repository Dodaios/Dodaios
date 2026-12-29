import { ChatThumbnail, prefetchViewerImage } from "@/components/agentchat/ChatThumbnail";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowUp, ChevronUp, FileText, Film, Image as ImageIcon, Loader2, Maximize2, Play, X } from "lucide-react";
import { MediaViewerContent, mediaKind, localMediaUrl, type GalleryImage } from "@/components/agentchat/MediaPreview";
import type { UserAttachment } from "@/components/agentchat/userAttachment";
import { fill, useT } from "@/i18n";
import { discardQueuedMessage, editQueuedMessage, resumeAgentChatQueue, sendQueuedNow } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";

export interface QueuedEntry {
  id: string;
  text: string;
  /** The person's own typed words when attachments are also carried (may be empty). */
  typed?: string;
  /** Files attached to this queued message. */
  attachments?: UserAttachment[];
  /** Still on its way to the server, so there is nothing to edit, send or take back yet. */
  sending?: boolean;
}

function attachmentVisualKind(file: UserAttachment): "image" | "video" | "file" {
  const safe = file.url ? localMediaUrl(file.url) : null;
  if (safe) {
    const detected = mediaKind(safe);
    if (detected === "image" || detected === "video") return detected;
  }
  if (file.kind === "image") return "image";
  if (file.kind === "video") return "video";
  return "file";
}

function QueuedAttachmentBadge({
  attachments,
  broken,
  onBroken,
}: {
  attachments: readonly UserAttachment[];
  broken: Record<string, boolean>;
  onBroken: (key: string) => void;
}) {
  if (attachments.length === 0) return null;
  const firstImage = attachments.find((file, index) => {
    const safe = file.url ? localMediaUrl(file.url) : null;
    const key = `${index}:${file.url ?? file.name}`;
    return Boolean(safe) && attachmentVisualKind(file) === "image" && !broken[key];
  });
  const firstImageIndex = firstImage ? attachments.indexOf(firstImage) : -1;
  const firstImageKey = firstImage ? `${firstImageIndex}:${firstImage.url ?? firstImage.name}` : "";
  const firstKind = attachmentVisualKind(attachments[0]);
  const FallbackIcon = firstKind === "video" ? Film : firstKind === "image" ? ImageIcon : FileText;

  return (
    <span data-testid="thread-queue-row-attachments" className="flex shrink-0 items-center gap-1">
      {firstImage && firstImage.url ? (
        <span className="h-5 w-5 shrink-0 overflow-hidden rounded-[5px] border border-border/70 bg-secondary">
          <ChatThumbnail
            src={firstImage.url}
            alt=""
            onError={() => onBroken(firstImageKey)}
            className="h-full w-full object-cover"
          />
        </span>
      ) : (
        <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-[5px] border border-border/70 bg-secondary text-muted-foreground">
          <FallbackIcon className="h-3 w-3" aria-hidden />
        </span>
      )}
      {attachments.length > 1 && (
        <span className="rounded bg-secondary px-1 text-[10px] font-medium leading-4 text-muted-foreground">
          +{attachments.length - 1}
        </span>
      )}
    </span>
  );
}

function QueuedAttachmentStrip({
  attachments,
  broken,
  onBroken,
}: {
  attachments: readonly UserAttachment[];
  broken: Record<string, boolean>;
  onBroken: (key: string) => void;
}) {
  const t = useT();
  if (attachments.length === 0) return null;

  const gallery: GalleryImage[] = [];
  const galleryIndexByKey = new Map<string, number>();
  attachments.forEach((file, index) => {
    const key = `${index}:${file.url ?? file.name}`;
    const safe = file.url ? localMediaUrl(file.url) : null;
    if (safe && attachmentVisualKind(file) === "image" && !broken[key]) {
      galleryIndexByKey.set(key, gallery.length);
      gallery.push({ src: safe, label: file.name });
    }
  });

  return (
    <div
      data-testid="thread-queue-attachments"
      className="mb-2 flex max-h-28 flex-wrap items-center gap-2 overflow-y-auto scrollbar-jarvis"
    >
      {attachments.map((file, index) => {
        const key = `${index}:${file.url ?? file.name}`;
        const safe = file.url ? localMediaUrl(file.url) : null;
        const kind = attachmentVisualKind(file);
        const canDraw = Boolean(safe) && (kind === "image" || kind === "video") && !broken[key];
        const Icon = kind === "video" ? Film : kind === "image" ? ImageIcon : FileText;

        if (canDraw && safe && (kind === "image" || kind === "video")) {
          return (
            <Dialog.Root key={key}>
              <Dialog.Trigger asChild>
                <button
                  type="button"
                  data-testid={kind === "image" ? "thread-queue-attachment-image" : "thread-queue-attachment-video"}
                  aria-label={fill(t("chat_media.expand"), { file: file.name })}
                  title={file.name}
                  onPointerEnter={kind === "image" ? () => prefetchViewerImage(safe) : undefined}
                  onFocus={kind === "image" ? () => prefetchViewerImage(safe) : undefined}
                  className="group/thumb relative block h-16 min-w-[4rem] max-w-[10rem] shrink-0 cursor-zoom-in overflow-hidden rounded-xl border border-border bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {kind === "video" ? (
                    <>
                      <video
                        src={safe}
                        muted
                        playsInline
                        preload="metadata"
                        onError={() => onBroken(key)}
                        className="h-full w-auto max-w-[10rem] object-cover"
                      />
                      <span aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center">
                        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white">
                          <Play className="ml-0.5 h-3 w-3 fill-current" />
                        </span>
                      </span>
                    </>
                  ) : (
                    <>
                      <ChatThumbnail
                        src={safe}
                        alt={file.name}
                        onError={() => onBroken(key)}
                        className="h-full w-auto min-w-[4rem] max-w-[10rem] object-cover"
                      />
                      <Maximize2
                        aria-hidden
                        className="pointer-events-none absolute bottom-1 right-1 h-4 w-4 rounded bg-background/85 p-0.5 text-foreground opacity-0 transition-opacity group-hover/thumb:opacity-100 group-focus-visible/thumb:opacity-100"
                      />
                    </>
                  )}
                </button>
              </Dialog.Trigger>
              <MediaViewerContent
                src={safe}
                label={file.name}
                kind={kind}
                items={kind === "image" ? gallery : undefined}
                initialIndex={kind === "image" ? galleryIndexByKey.get(key) : undefined}
              />
            </Dialog.Root>
          );
        }

        return (
          <span
            key={key}
            data-testid="thread-queue-attachment-file"
            title={file.name}
            className="inline-flex h-9 max-w-[14rem] shrink-0 items-center gap-1.5 rounded-xl border border-border bg-secondary px-2.5 text-xs text-foreground"
          >
            <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span className="truncate font-medium">{file.name}</span>
          </span>
        );
      })}
    </div>
  );
}

/**
 * The follow-ups waiting for the agent, as a tray on top of the composer.
 * A row is one line; opening it slides it up into a box that shows the whole
 * message (including any attached images or files) and lets the person rewrite
 * it before it starts. Every row can be sent at once (into the running turn,
 * or by stopping it) or taken back.
 */
export function QueuedMessages({
  sessionId,
  entries,
  paused,
  running,
  steers,
  onPausedChange,
  onProblem,
  onGiveBack,
}: {
  sessionId: string | null;
  entries: QueuedEntry[];
  paused: boolean;
  running: boolean;
  /** The agent takes a message mid-turn, so Send now never stops it. */
  steers: boolean;
  onPausedChange: (paused: boolean) => void;
  onProblem: (message: string) => void;
  /** An edit whose message started meanwhile goes back into the composer. */
  onGiveBack: (text: string) => void;
}) {
  const t = useT();
  const [openId, setOpenId] = useState<string | null>(null);
  const [edit, setEdit] = useState("");
  /** The words the open message had when it was opened (or last saved). */
  const [original, setOriginal] = useState("");
  const [saving, setSaving] = useState(false);
  const [busyById, setBusyById] = useState<Record<string, "send" | "remove">>({});
  const [broken, setBroken] = useState<Record<string, boolean>>({});
  const boxRef = useRef<HTMLTextAreaElement | null>(null);
  const fail = (error: unknown) => onProblem(error instanceof Error ? error.message : String(error));
  const markBroken = (key: string) => setBroken((prev) => (prev[key] ? prev : { ...prev, [key]: true }));

  useEffect(() => {
    setBusyById((prev) => {
      const ids = new Set(entries.map((entry) => entry.id));
      let changed = false;
      const next: Record<string, "send" | "remove"> = {};
      for (const [id, kind] of Object.entries(prev)) {
        if (ids.has(id)) next[id] = kind;
        else changed = true;
      }
      return changed ? next : prev;
    });
  }, [entries]);

  const open = entries.find((entry) => entry.id === openId) ?? null;
  const openHasAttachments = (open?.attachments?.length ?? 0) > 0;
  const dirty = openId !== null && edit !== original;

  // The open message started (or was taken back) while it was being edited:
  // changed words are never lost, they come back into the composer.
  const editRef = useRef({ openId, edit, dirty });
  editRef.current = { openId, edit, dirty };
  useEffect(() => {
    const current = editRef.current;
    if (current.openId === null || entries.some((entry) => entry.id === current.openId)) return;
    if (current.dirty && current.edit.trim()) {
      onGiveBack(current.edit);
      onProblem(t("ide_threads.queue_edit_started"));
    }
    setOpenId(null);
  }, [entries, onGiveBack, onProblem, t]);

  // Grow with the text, leaving room for any attached thumbnails.
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    box.style.height = "auto";
    const cap = window.innerHeight * (openHasAttachments ? 0.3 : 0.4);
    box.style.height = `${Math.min(box.scrollHeight, cap)}px`;
  }, [edit, openId, openHasAttachments]);

  if (entries.length === 0) return null;

  const toggle = (entry: QueuedEntry) => {
    if (openId === entry.id) { setOpenId(null); return; }
    const initial = entry.typed ?? entry.text;
    setOpenId(entry.id);
    setEdit(initial);
    setOriginal(initial);
    requestAnimationFrame(() => {
      const box = boxRef.current;
      if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
    });
  };

  const save = async () => {
    if (!open || !sessionId || !dirty || (!edit.trim() && !openHasAttachments) || saving) return;
    const text = edit;
    setSaving(true);
    try {
      const edited = await editQueuedMessage(sessionId, open.id, text);
      if (!edited) {
        onGiveBack(text);
        onProblem(t("ide_threads.queue_edit_started"));
      }
      setOpenId(null);
    } catch (error) {
      fail(error);
    } finally {
      setSaving(false);
    }
  };

  const sendNow = async (entry: QueuedEntry) => {
    if (!sessionId || busyById[entry.id]) return;
    setBusyById((prev) => ({ ...prev, [entry.id]: "send" }));
    onPausedChange(false);
    const hasAttachments = (entry.attachments?.length ?? 0) > 0;
    try {
      // Unsaved words go with it: what the person reads is what is sent.
      if (openId === entry.id && dirty && (edit.trim() || hasAttachments)) await editQueuedMessage(sessionId, entry.id, edit);
      if (openId === entry.id) setOpenId(null);
      const outcome = await sendQueuedNow(sessionId, entry.id);
      if (outcome === "gone") onProblem(t("ide_threads.queue_edit_started"));
    } catch (error) {
      fail(error);
    } finally {
      setBusyById((prev) => {
        if (!prev[entry.id]) return prev;
        const next = { ...prev };
        delete next[entry.id];
        return next;
      });
    }
  };

  const removeEntry = async (entry: QueuedEntry) => {
    if (!sessionId || busyById[entry.id]) return;
    setBusyById((prev) => ({ ...prev, [entry.id]: "remove" }));
    try {
      await discardQueuedMessage(sessionId, entry.id);
    } catch (error) {
      fail(error);
    } finally {
      setBusyById((prev) => {
        if (!prev[entry.id]) return prev;
        const next = { ...prev };
        delete next[entry.id];
        return next;
      });
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      setOpenId(null);
    } else if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void save();
    }
  };

  const sendTitle = t(steers && running ? "ide_threads.send_now_steer_title"
    : running ? "ide_threads.send_now_stop_title" : "ide_threads.send_now_title");

  return <div data-testid="thread-queue"
    className="relative mx-4 -mb-3 overflow-hidden rounded-t-2xl border border-b-0 border-border bg-secondary/40 pb-3 backdrop-blur-sm">
    <div className="flex items-center justify-between gap-2 px-3 pt-1.5 text-[11px] text-muted-foreground">
      <span>{paused && !running ? t("ide_threads.queue_paused") : fill(t("ide_threads.queue_count"), { count: entries.length })}</span>
      {paused && !running && <button type="button"
        onClick={() => { onPausedChange(false); if (sessionId) void resumeAgentChatQueue(sessionId).catch(() => onPausedChange(true)); }}
        className="rounded px-1.5 py-0.5 text-foreground hover:bg-secondary">{t("ide_threads.send_next")}</button>}
    </div>
    <ul className="flex max-h-[50vh] flex-col overflow-y-auto px-1.5 pb-1">
      {entries.map((entry) => {
        const expanded = entry.id === openId;
        const rowBusy = entry.sending ? "send" : busyById[entry.id] ?? null;
        const attachments = entry.attachments ?? [];
        return <li key={entry.id} data-testid="thread-queue-item" data-open={expanded || undefined}
          className={cn("group rounded-xl transition-colors", expanded ? "bg-card" : "hover:bg-card/70")}>
          <div className="flex min-w-0 items-center gap-1.5 py-1 pe-1 ps-1.5">
            <button type="button" data-testid="thread-queue-open" aria-expanded={expanded}
              aria-label={t(expanded ? "ide_threads.queue_close" : "ide_threads.queue_open")}
              title={t(expanded ? "ide_threads.queue_close" : "ide_threads.queue_open")}
              disabled={entry.sending} onClick={() => toggle(entry)}
              className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md text-start text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <ChevronUp className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform duration-150", expanded && "rotate-180")} />
              {!expanded && <QueuedAttachmentBadge attachments={attachments} broken={broken} onBroken={markBroken} />}
              <span className={cn("min-w-0 flex-1 truncate", expanded ? "text-muted-foreground" : "text-foreground")}>
                {expanded ? t("ide_threads.queue_edit_label") : entry.text}
              </span>
            </button>
            <button type="button" data-testid="thread-queue-send-now" title={sendTitle}
              disabled={rowBusy !== null} aria-busy={rowBusy === "send" || undefined}
              onClick={() => void sendNow(entry)}
              className="flex shrink-0 items-center gap-1 rounded-full border border-border bg-card px-2 py-0.5 text-xs text-foreground transition-colors hover:bg-secondary disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {rowBusy === "send" ? <Loader2 className="h-3 w-3 animate-spin" /> : <ArrowUp className="h-3 w-3" />}{t("ide_threads.send_now")}</button>
            <button type="button" data-testid="thread-queue-remove"
              aria-label={t("ide_threads.remove_queued")} title={t("ide_threads.remove_queued")}
              disabled={rowBusy !== null} aria-busy={rowBusy === "remove" || undefined}
              onClick={() => void removeEntry(entry)}
              className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {rowBusy === "remove" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <X className="h-3.5 w-3.5" />}</button>
          </div>
          {expanded && <div className="px-2.5 pb-2">
            <QueuedAttachmentStrip attachments={attachments} broken={broken} onBroken={markBroken} />
            <textarea ref={boxRef} value={edit} data-testid="thread-queue-edit" aria-label={t("ide_threads.queue_edit_label")}
              onChange={(event) => setEdit(event.target.value)} onKeyDown={onKeyDown} rows={2}
              className={cn(
                "block min-h-[56px] w-full resize-none rounded-lg border border-border bg-background px-3 py-2 text-sm leading-6 text-foreground outline-none focus:border-border-strong",
                attachments.length > 0 ? "max-h-[30vh]" : "max-h-[40vh]",
              )} />
            <div className="mt-1.5 flex justify-end gap-1.5 text-xs">
              <button type="button" onClick={() => setOpenId(null)}
                className="rounded-full px-2.5 py-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground">{t("ide_threads.queue_cancel")}</button>
              <button type="button" data-testid="thread-queue-save" disabled={!dirty || (!edit.trim() && attachments.length === 0) || saving} onClick={() => void save()}
                className="rounded-full bg-foreground px-2.5 py-0.5 text-background transition-opacity disabled:opacity-40">{t("ide_threads.queue_save")}</button>
            </div>
          </div>}
        </li>;
      })}
    </ul>
  </div>;
}
