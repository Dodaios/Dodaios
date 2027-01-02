import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { ExternalLink, FileWarning, Loader2 } from "lucide-react";

import { useT } from "@/i18n";
import { fetchWorkspaceFilePreview, workspaceFileUrl, type WorkspaceFilePreviewResponse } from "@/lib/agenticIdeApi";
import { stillPage } from "@/lib/stillPage";
import { useCodeEditorStore } from "@/store/codeEditor";
import { renderKindOf, type ViewKind, type RenderKind } from "./fileKinds";
import { modelOf } from "./editorModels";
import { MarkdownDocument } from "./MarkdownDocument";

const baseName = (path: string) => path.split("/").pop() ?? path;
const folderOf = (path: string) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : "");

/** Extract an optional `#L42` / `#L42-L50` line reference from a Markdown href. */
export function lineFromHash(href: string): number | undefined {
  const hashIndex = href.indexOf("#");
  if (hashIndex < 0) return undefined;
  const match = /^#L(\d+)(?:-L?\d+)?$/i.exec(href.slice(hashIndex));
  if (!match) return undefined;
  const line = Number(match[1]);
  return Number.isFinite(line) && line > 0 ? line : undefined;
}

/** `../img/a.png` relative to `docs/guide.md`, as a workspace or absolute path; null outside root. */
export function resolveRelative(fromFile: string, href: string): string | null {
  let target = href.split("#", 1)[0].split("?", 1)[0];
  try {
    target = decodeURIComponent(target);
  } catch {
    return null;
  }
  if (!target) return null;
  const leadingSlash = fromFile.startsWith("/") && !target.startsWith("/");
  const parts = target.startsWith("/") ? target.slice(1).split("/") : `${folderOf(fromFile)}${target}`.split("/");
  const resolved: string[] = [];
  for (const part of parts) {
    if (!part || part === ".") continue;
    if (part === "..") {
      if (!resolved.length) return null;
      resolved.pop();
    } else resolved.push(part);
  }
  if (!resolved.length) return null;
  return leadingSlash ? `/${resolved.join("/")}` : resolved.join("/");
}

export function OpenExternallyButton({ onClick }: { onClick: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border px-3 text-xs text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <ExternalLink className="h-3.5 w-3.5" aria-hidden />
      {t("code_editor.open_externally")}
    </button>
  );
}

/** Images, PDFs, audio and video, straight from the workspace file. */
export function MediaViewer({
  kind,
  workspaceId,
  path,
  reloadKey = 0,
  onOpenExternally,
}: {
  kind: Exclude<ViewKind, "document">;
  workspaceId: string;
  path: string;
  reloadKey?: number;
  onOpenExternally: () => void;
}) {
  const t = useT();
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  // A changed file on disk shows up when the tab is opened again or reloaded.
  const url = useMemo(
    () => `${workspaceFileUrl(workspaceId, path)}&v=${reloadKey}-${Date.now()}`,
    [workspaceId, path, reloadKey],
  );
  const failed = failedUrl === url;
  if (failed) {
    return (
      <Notice message={t("code_editor.media_failed")}>
        <OpenExternallyButton onClick={onOpenExternally} />
      </Notice>
    );
  }
  if (kind === "pdf") {
    return <iframe data-testid="code-editor-pdf" title={baseName(path)} src={url} className="h-full w-full border-0 bg-white" />;
  }
  return (
    <div className="flex h-full w-full items-center justify-center overflow-auto p-6">
      {kind === "image" && (
        <img src={url} alt={baseName(path)} onError={() => setFailedUrl(url)} className="max-h-full max-w-full rounded-md border border-border/60 object-contain" />
      )}
      {kind === "audio" && <audio src={url} controls onError={() => setFailedUrl(url)} className="w-full max-w-xl" />}
      {kind === "video" && (
        <video
          src={url}
          controls
          playsInline
          preload="metadata"
          onError={() => setFailedUrl(url)}
          className="max-h-full max-w-full bg-black"
        />
      )}
    </div>
  );
}

/**
 * The text the server can read out of a file that is not editable here: an
 * Office document, a file too large to edit, or a binary (shown as hex).
 */
export function ExtractedPreview({
  workspaceId,
  path,
  note,
  onOpenExternally,
}: {
  workspaceId: string;
  path: string;
  note: string;
  onOpenExternally: () => void;
}) {
  const t = useT();
  const [preview, setPreview] = useState<WorkspaceFilePreviewResponse | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setPreview(null);
    setError("");
    fetchWorkspaceFilePreview(workspaceId, path)
      .then((answer) => alive && setPreview(answer))
      .catch((err: unknown) => alive && setError((err as Error).message));
    return () => {
      alive = false;
    };
  }, [workspaceId, path]);

  return (
    <div className="scrollbar-jarvis h-full overflow-auto">
      <div className="sticky top-0 z-[1] flex flex-wrap items-center gap-2 border-b border-border/60 bg-background/95 px-4 py-2 text-xs text-muted-foreground backdrop-blur-sm">
        <FileWarning className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="min-w-0 flex-1">{note}</span>
        <OpenExternallyButton onClick={onOpenExternally} />
      </div>
      {error ? (
        <p className="px-4 py-3 text-xs text-destructive">{error}</p>
      ) : !preview ? (
        <p className="flex items-center gap-2 px-4 py-3 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
          {t("code_editor.loading")}
        </p>
      ) : preview.text ? (
        <>
          {preview.truncated && <p className="px-4 pt-3 text-xs text-muted-foreground">{t("code_editor.truncated")}</p>}
          <pre data-testid="code-editor-extracted" className="whitespace-pre-wrap break-words px-4 py-3 font-mono text-[12.5px] leading-relaxed text-foreground">
            {preview.text}
          </pre>
        </>
      ) : preview.hex_preview ? (
        <pre data-testid="code-editor-extracted" className="whitespace-pre-wrap break-words px-4 py-3 font-mono text-[12.5px] leading-relaxed text-muted-foreground">
          {preview.hex_preview}
        </pre>
      ) : (
        <p className="px-4 py-3 text-xs text-muted-foreground">{t("code_editor.empty")}</p>
      )}
    </div>
  );
}

/** The live buffer's text, re-read on every edit. */
function useModelText(fileKey: string): string {
  const [text, setText] = useState(() => modelOf(fileKey)?.getValue() ?? "");
  useEffect(() => {
    const model = modelOf(fileKey);
    if (!model) {
      setText("");
      return;
    }
    setText(model.getValue());
    const listener = model.onDidChangeContent(() => setText(model.getValue()));
    return () => listener.dispose();
  }, [fileKey]);
  return text;
}

/**
 * Markdown, HTML or SVG shown rendered from the live buffer (Ctrl+Shift+V or
 * side-by-side via Ctrl+K V). HTML runs in a sandbox without scripts; SVG is
 * drawn as an image, which never runs script either.
 */
export function RenderedPreview({
  kind,
  fileKey,
  workspaceId,
  path,
  onJumpToLine,
}: {
  kind: RenderKind;
  fileKey: string;
  workspaceId: string;
  path: string;
  /** Jump the source editor to the 1-based line double-clicked in Markdown preview. */
  onJumpToLine?: (line: number) => void;
}) {
  const t = useT();
  const text = useModelText(fileKey);
  const svgUrl = useMemo(
    () => (kind === "svg" ? URL.createObjectURL(new Blob([text], { type: "image/svg+xml" })) : ""),
    [kind, text],
  );
  useEffect(() => () => {
    if (svgUrl) URL.revokeObjectURL(svgUrl);
  }, [svgUrl]);

  const resolveImageUrl = useCallback(
    (src: string) => {
      const target = resolveRelative(path, src);
      return target ? workspaceFileUrl(workspaceId, target) : null;
    },
    [path, workspaceId],
  );

  const handleOpenLink = useCallback(
    (href: string) => {
      const target = resolveRelative(path, href);
      if (!target) return;
      const line = lineFromHash(href);
      const mode = !line && renderKindOf(target) === "markdown" ? "rendered" : "edit";
      useCodeEditorStore.getState().openFile(workspaceId, target, { preview: false, mode, line });
    },
    [path, workspaceId],
  );

  const page = useMemo(() => (kind === "html" ? stillPage(text) : ""), [kind, text]);
  if (kind === "html") {
    return <iframe data-testid="code-editor-rendered" title={t("code_editor.preview")} sandbox="" srcDoc={page} className="h-full w-full border-0 bg-white" />;
  }
  if (kind === "svg") {
    return (
      <div data-testid="code-editor-rendered" className="flex h-full w-full items-center justify-center overflow-auto p-6">
        <img src={svgUrl} alt={baseName(path)} className="max-h-full max-w-full" />
      </div>
    );
  }
  return (
    <MarkdownDocument
      text={text}
      testId="code-editor-rendered"
      syncFileKey={fileKey}
      resolveImageUrl={resolveImageUrl}
      onOpenLink={handleOpenLink}
      onJumpToLine={onJumpToLine}
    />
  );
}

export function Notice({ message, children }: { message: string; children?: ReactNode }) {
  return (
    <div className="flex h-full w-full items-center justify-center p-6">
      <div className="flex max-w-sm flex-col items-center gap-3 text-center">
        <FileWarning className="h-8 w-8 text-muted-foreground/70" aria-hidden />
        <p className="text-sm text-muted-foreground">{message}</p>
        {children}
      </div>
    </div>
  );
}
