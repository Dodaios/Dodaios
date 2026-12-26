import { useEffect, useMemo, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ChevronDown, Globe, Image as ImageIcon, X } from "lucide-react";
import { MediaViewerContent } from "@/components/agentchat/MediaPreview";
import type { ChatAttachments } from "@/components/agentchat/useChatAttachments";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  browserAnnotationScreenshotNames,
  dataUrlToPngFile,
  NO_BROWSER_ANNOTATIONS,
  NO_PENDING_SCREENSHOTS,
  shortAnnotationTarget,
  shortBrowserPageLabel,
  useBrowserAnnotationsStore,
  type BrowserAnnotationBundle,
} from "../sidePanel/browser/browserAnnotations";

/**
 * Syncs staged in-app browser annotation bundles and their annotated PNG
 * screenshots with a coding-agent composer's `useChatAttachments` pipeline.
 *
 * Screenshots upload silently and are filtered out of `visibleAttachments`
 * because `ComposerBrowserAnnotationsStrip` surfaces them via its compact
 * header badge, while `files.attachments` still holds them so every runner
 * receives the annotated PNG on send.
 */
export function useComposerBrowserAnnotations(
  threadKey: string,
  files: Pick<ChatAttachments, "attachments" | "previews" | "analyzing" | "silentAnalyzing" | "attachFiles" | "remove">,
  onFocusRequested: () => void,
) {
  const bundles = useBrowserAnnotationsStore((state) => state.byTarget[threadKey] ?? NO_BROWSER_ANNOTATIONS);
  const pendingShots = useBrowserAnnotationsStore((state) => state.pendingScreenshots[threadKey] ?? NO_PENDING_SCREENSHOTS);
  const removedShots = useBrowserAnnotationsStore((state) => state.removedScreenshots[threadKey]);
  const focusNonce = useBrowserAnnotationsStore((state) => state.focusNonce[threadKey] ?? 0);
  const lastFocusRef = useRef(focusNonce);
  const onFocusRef = useRef(onFocusRequested);
  onFocusRef.current = onFocusRequested;

  useEffect(() => {
    lastFocusRef.current = useBrowserAnnotationsStore.getState().focusNonce[threadKey] ?? 0;
  }, [threadKey]);

  useEffect(() => {
    if (focusNonce === lastFocusRef.current) return;
    lastFocusRef.current = focusNonce;
    onFocusRef.current();
  }, [focusNonce]);

  useEffect(() => {
    if (pendingShots.length === 0) return;
    const shots = useBrowserAnnotationsStore.getState().consumePendingScreenshots(threadKey);
    const pngFiles: File[] = [];
    for (const shot of shots) {
      if (shot.replace) {
        for (const file of files.attachments) if (file.name === shot.filename) files.remove(file.reference);
      }
      const file = dataUrlToPngFile(shot.dataUrl, shot.filename);
      if (file) pngFiles.push(file);
    }
    if (pngFiles.length > 0) {
      files.attachFiles(pngFiles, { silent: true });
    }
  }, [pendingShots, threadKey, files.attachments, files.attachFiles, files.remove]);

  useEffect(() => {
    if (!removedShots || removedShots.length === 0) return;
    const names = useBrowserAnnotationsStore.getState().consumeRemovedScreenshots(threadKey);
    for (const file of files.attachments) {
      if (names.includes(file.name)) files.remove(file.reference);
    }
  }, [removedShots, threadKey, files.attachments, files.remove]);

  const hiddenAttachmentNames = useMemo(() => {
    const names = new Set(browserAnnotationScreenshotNames(bundles));
    for (const shot of pendingShots) names.add(shot.filename);
    if (removedShots) {
      for (const name of removedShots) names.add(name);
    }
    return names;
  }, [bundles, pendingShots, removedShots]);

  const visibleAttachments = useMemo(
    () => files.attachments.filter((item) => !hiddenAttachmentNames.has(item.name)),
    [files.attachments, hiddenAttachmentNames],
  );
  const visibleAnalyzing = Math.max(0, files.analyzing - (files.silentAnalyzing ?? 0));

  const screenshotPreviews = useMemo(() => {
    const previews: Record<string, string> = {};
    for (const file of files.attachments) {
      if (hiddenAttachmentNames.has(file.name)) previews[file.name] = files.previews[file.reference];
    }
    return previews;
  }, [files.attachments, files.previews, hiddenAttachmentNames]);

  return { bundles, visibleAttachments, visibleAnalyzing, screenshotPreviews };
}

function safeScreenshotSrc(raw?: string): string {
  if (!raw) return "";
  if (raw.startsWith("data:image/") || raw.startsWith("blob:") || raw.startsWith("/api/agent-chat/attachments/")) {
    return raw;
  }
  return "";
}

/**
 * Refined, neutral card for visual browser annotations staged in a coding-agent
 * composer. Matches Dodaios's own `ComposerQuoteStrip` and `ThreadComposer`
 * aesthetic: calm neutral surfaces, hairline dividers, monochrome numbered
 * indices, an inline clickable Screenshot badge that opens the full-size
 * lightbox, and immediate visibility of every comment with per-item removal.
 */
export function ComposerBrowserAnnotationsStrip({
  bundles,
  screenshotPreviews,
  onRemoveBundle,
  onRemoveAnnotation,
  className,
}: {
  bundles: readonly BrowserAnnotationBundle[];
  /** Optional attachment preview map keyed by filename as a fallback for restored bundles. */
  screenshotPreviews?: Readonly<Record<string, string>>;
  onRemoveBundle: (bundleId: string) => void;
  onRemoveAnnotation: (bundleId: string, annotationId: string) => void;
  className?: string;
}) {
  const t = useT();
  const [collapsedIds, setCollapsedIds] = useState<ReadonlySet<string>>(() => new Set());
  if (bundles.length === 0) return null;

  const toggle = (id: string) =>
    setCollapsedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div
      role="region"
      aria-label={t("ide_side_panel.browser.annotate_strip_label")}
      data-testid="composer-browser-annotations"
      className={cn("flex flex-col gap-1.5", className)}
    >
      {bundles.map((bundle) => {
        const expanded = !collapsedIds.has(bundle.id);
        const count = bundle.annotations.length;
        const countLabel =
          count === 1
            ? t("ide_side_panel.browser.annotate_count_one")
            : fill(t("ide_side_panel.browser.annotate_count_many"), { count });
        const pageLabel = shortBrowserPageLabel(bundle.url);
        const screenshotSrc = safeScreenshotSrc(
          bundle.screenshotDataUrl ||
            (bundle.screenshotFilename ? screenshotPreviews?.[bundle.screenshotFilename] : undefined),
        );

        return (
          <div
            key={bundle.id}
            data-testid="composer-browser-annotation-bundle"
            className="min-w-0 overflow-hidden rounded-xl border border-border/75 bg-secondary/45 text-xs text-foreground"
          >
            {/* Compact neutral header */}
            <div className="flex min-w-0 items-center gap-1.5 px-2.5 py-1.5">
              <button
                type="button"
                aria-expanded={expanded}
                data-testid="composer-browser-annotation-toggle"
                onClick={() => toggle(bundle.id)}
                className="flex min-w-0 items-center gap-2 rounded-sm text-left transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Globe aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="min-w-0 truncate font-medium text-foreground" title={bundle.url}>
                  {pageLabel}
                </span>
                <span className="shrink-0 rounded-md border border-border/60 bg-background/80 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-muted-foreground">
                  {countLabel}
                </span>
              </button>
              {screenshotSrc && (
                <Dialog.Root>
                  <Dialog.Trigger asChild>
                    <button
                      type="button"
                      data-testid="composer-browser-annotation-screenshot"
                      aria-label={fill(t("ide_side_panel.browser.annotate_screenshot_open"), { page: pageLabel })}
                      title={t("ide_side_panel.browser.annotate_screenshot_preview")}
                      className="inline-flex shrink-0 cursor-zoom-in items-center gap-1 rounded-md border border-border/75 bg-background/90 px-1.5 py-0.5 text-[10px] font-medium text-foreground transition-colors hover:border-border-strong hover:bg-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <ImageIcon aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />
                      <span>{t("ide_side_panel.browser.annotate_screenshot_badge")}</span>
                    </button>
                  </Dialog.Trigger>
                  <MediaViewerContent
                    src={screenshotSrc}
                    label={fill(t("ide_side_panel.browser.annotate_screenshot_title"), { page: pageLabel })}
                    kind="image"
                  />
                </Dialog.Root>
              )}
              <button
                type="button"
                aria-expanded={expanded}
                aria-label={t(
                  expanded
                    ? "ide_side_panel.browser.annotate_collapse"
                    : "ide_side_panel.browser.annotate_expand",
                )}
                data-testid="composer-browser-annotation-chevron"
                onClick={() => toggle(bundle.id)}
                className="ml-auto inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronDown
                  aria-hidden
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-150",
                    expanded && "rotate-180",
                  )}
                />
              </button>
              <button
                type="button"
                aria-label={t("ide_side_panel.browser.annotate_remove_bundle")}
                title={t("ide_side_panel.browser.annotate_remove_bundle")}
                data-testid="composer-browser-annotation-remove"
                onClick={() => onRemoveBundle(bundle.id)}
                className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-3 w-3" aria-hidden />
              </button>
            </div>

            {/* Clean hairline list of numbered comments */}
            {expanded && (
              <ul
                data-testid="composer-browser-annotation-list"
                className="max-h-36 divide-y divide-border/50 overflow-y-auto border-t border-border/60 bg-background/40 scrollbar-jarvis"
              >
                {bundle.annotations.map((ann) => (
                  <li
                    key={ann.id}
                    className="group flex items-start gap-2 px-2.5 py-1.5 text-xs transition-colors hover:bg-secondary/40"
                  >
                    <span className="mt-0.5 inline-flex h-[17px] min-w-[17px] shrink-0 items-center justify-center rounded-full bg-foreground px-1 text-[10px] font-semibold tabular-nums text-background">
                      {ann.number}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="whitespace-pre-wrap leading-4 text-foreground [overflow-wrap:anywhere]">
                        {ann.comment}
                      </p>
                      <p className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground/75">
                        {shortAnnotationTarget(ann)}
                      </p>
                    </div>
                    <button
                      type="button"
                      aria-label={t("ide_side_panel.browser.annotate_delete")}
                      onClick={() => onRemoveAnnotation(bundle.id, ann.id)}
                      className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground/60 opacity-70 transition-opacity hover:bg-secondary hover:text-foreground group-hover:opacity-100"
                    >
                      <X className="h-3 w-3" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}
