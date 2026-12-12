import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";

import { MediaPreview } from "@/components/agentchat/MediaPreview";
import type { AlpineOutput as Output } from "./evidence";
import { outputTitle } from "./outputTitle";

export function AlpineOutput({ output, say, onClose }: {
  output: Output;
  say: (key: string, vars?: Record<string, string | number>) => string;
  onClose: () => void;
}) {
  const media = output.kind === "image" || output.kind === "page" ? output.kind : null;
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[80] bg-black/70" />
      <Dialog.Content className="fixed left-1/2 top-1/2 z-[81] flex max-h-[85vh] w-[min(48rem,92vw)] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-xl border border-slate-500 bg-slate-950 p-5 text-slate-100 shadow-2xl">
        <header className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <Dialog.Title className="break-words text-lg font-semibold">{outputTitle(output, say)}</Dialog.Title>
            <Dialog.Description className="mt-1 break-all font-mono text-xs text-slate-300">
              {output.path && output.path + " · "}#{output.version} · {new Date(output.atMs).toLocaleString()}
            </Dialog.Description>
          </div>
          <Dialog.Close aria-label={say("viewer.close")} className="rounded border border-slate-600 p-2"><X size={18}/></Dialog.Close>
        </header>
        <div className="mt-4 overflow-auto">
          {output.kind === "check" && <p>{say(output.passed === true ? "console.inspection.passed" : output.passed === false ? "console.inspection.failed" : "console.inspection.unread")}</p>}
          {media ? <MediaPreview kind={media} src={output.url} label={output.name} /> :
            <pre className="whitespace-pre-wrap break-words rounded bg-slate-900 p-3 font-mono text-sm">{output.body || say("plate.no_lines")}</pre>}
          {output.truncated && <p>{say("viewer.truncated")}</p>}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
