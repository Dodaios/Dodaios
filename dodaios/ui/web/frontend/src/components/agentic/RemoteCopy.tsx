import { useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowUp, FileText, Folder, GitCompare, RefreshCw, X } from "lucide-react";
import { useLocaleChunk, useT } from "@/i18n";
import { cn } from "@/lib/utils";

export type RemoteOwner = { computer_id: string } & (
  { session_id: string } | { workspace_id: string; pane: string }
);

type Location = { mode: "list" | "file" | "changes"; path: string };
type Preview = { entries?: { name: string; directory: boolean }[]; text?: string; truncated: boolean };
const ROOT: Location = { mode: "list", path: "" };
const ACTION = "inline-flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-xs hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring";

/** Read the copy on the agent's computer. Nothing here mutates the client checkout. */
export function RemoteCopy({ owner, onClose }: { owner: RemoteOwner; onClose: () => void }) {
  useLocaleChunk("computers");
  const t = useT();
  const [location, go] = useState<Location>(ROOT);
  const [revision, refresh] = useState(0);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState(false);
  const body = JSON.stringify({ ...owner, ...location });
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    setPreview(null);
    void fetch("/api/agentic-ide/remote-copy", {
      method: "POST", headers: { "Content-Type": "application/json" },
      signal: controller.signal, body, cache: "no-store",
    }).then(async (res) => {
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json() as Preview;
      if (!controller.signal.aborted) setPreview(data);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [body, revision]);
  const changes = location.mode === "changes";
  return <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[160] bg-scrim/40" />
      <Dialog.Content className="fixed left-1/2 top-1/2 z-[161] flex h-[min(74vh,660px)] w-[min(92vw,840px)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-xl border border-border bg-background text-foreground shadow-xl">
        <div className="flex items-center gap-1 border-b border-border p-3">
          <Dialog.Title className="min-w-0 flex-1 truncate px-2 text-sm font-medium">{t("computers.remote_files")}</Dialog.Title>
          <button type="button" className={cn(ACTION, !changes && "bg-muted")} onClick={() => go(ROOT)}>
            <Folder className="size-4" />{t("computers.files")}
          </button>
          <button type="button" className={cn(ACTION, changes && "bg-muted")} onClick={() => go({ mode: "changes", path: "" })}>
            <GitCompare className="size-4" />{t("computers.remote_diff")}
          </button>
          <button type="button" className={ACTION} aria-label={t("computers.check_again")} onClick={() => refresh((r) => r + 1)}>
            <RefreshCw className="size-4" />
          </button>
          <Dialog.Close className={ACTION} aria-label={t("computers.close_review")}><X className="size-4" /></Dialog.Close>
        </div>
        <div className="flex min-w-0 items-center gap-2 border-b border-border px-4 py-2 text-xs text-muted-foreground">
          {location.path && <button type="button" className={ACTION} aria-label={t("computers.parent_folder")}
            onClick={() => go({ mode: "list", path: location.path.split("/").slice(0, -1).join("/") })}>
            <ArrowUp className="size-4" />
          </button>}
          <Dialog.Description className="truncate font-mono" dir="ltr">{changes ? t("computers.remote_diff") : "/" + location.path}</Dialog.Description>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-3">
          {failed ? <p role="alert" className="p-3 text-sm text-muted-foreground">{t("computers.copy_unavailable")}</p>
          : !preview ? <p role="status" className="p-3 text-sm">{t("ide_threads.environments.loading_overview")}</p>
          : <>
            {preview.entries?.map((row) => {
              const Icon = row.directory ? Folder : FileText;
              return <button type="button" key={row.name} className={cn(ACTION, "flex w-full justify-start gap-2 truncate font-mono")}
                onClick={() => go({ mode: row.directory ? "list" : "file", path: [location.path, row.name].filter(Boolean).join("/") })}>
                <Icon className={cn("size-4", row.directory ? "text-accent" : "text-muted-foreground")} />
                <bdi>{row.name}</bdi>
              </button>;
            })}
            {preview.text !== undefined && <pre dir="ltr" className="select-text px-2 font-mono text-xs leading-5">
              {changes ? preview.text.split("\n").map((line, i) => <span key={i} className={cn("block", line.startsWith("+") && "text-emerald-600 dark:text-emerald-400", line.startsWith("-") && "text-destructive")}>{line || " "}</span>) : preview.text}
            </pre>}
            {preview.truncated && <p className="p-2 text-xs text-muted-foreground">{t("computers.preview_limit")}</p>}
          </>}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
