import * as Dialog from "@radix-ui/react-dialog";
import { ChevronDown, X } from "lucide-react";
import { useRef, type ReactNode } from "react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { ThreadPopover } from "./ThreadPopover";

const part = "inline-flex h-full items-center justify-center gap-1 px-1.5 hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring disabled:opacity-50";

export function CaptionButton({ icon, label, title, onClick, menu, expanded, setExpanded, children, disabled }: {
  icon: ReactNode;
  label: string;
  title?: string;
  onClick: () => void;
  menu: string;
  expanded: boolean;
  setExpanded: (open: boolean) => void;
  children?: ReactNode;
  disabled?: boolean;
}) {
  const anchor = useRef<HTMLDivElement>(null);
  return <div ref={anchor} className="inline-flex h-6 items-center overflow-hidden rounded-[7px] border border-foreground/15 bg-foreground/[.035] text-xs font-medium text-foreground-strong shadow-xs">
    <button type="button" className={part} aria-label={label} title={title || label} disabled={disabled} onClick={() => { setExpanded(false); onClick(); }}>
      {icon}<span className="hidden max-w-[9rem] truncate min-[960px]:inline">{label}</span>
    </button>
    {children && <>
      <button type="button" aria-label={menu} title={menu} aria-expanded={expanded} aria-haspopup="menu"
        onClick={() => setExpanded(!expanded)} className={cn(part, "w-5 border-l border-foreground/15 px-0 text-muted-foreground", expanded && "bg-foreground/10")}>
        <ChevronDown aria-hidden className="size-3.5" />
      </button>
      <ThreadPopover anchor={anchor} open={expanded} onClose={() => setExpanded(false)} label={menu} align="end" width={268}>
        <div role="menu" aria-label={menu}>{children}</div>
      </ThreadPopover>
    </>}
  </div>;
}

export const field = "w-full rounded-md border border-border bg-background px-2.5 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring";
export const submit = "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50";
export const quiet = "rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground";

export function CaptionDialog({ title, folder, description, close, children, busy }: {
  title: string; folder: string; description?: string; close: () => void; children: ReactNode; busy?: boolean;
}) {
  const t = useT();
  return <Dialog.Root open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[130] bg-black/45" />
      <Dialog.Content className="fixed left-1/2 top-1/2 z-[131] max-h-[90vh] w-[min(512px,94vw)] -translate-x-1/2 -translate-y-1/2 overflow-auto rounded-2xl border border-border bg-popover p-5 text-sm text-popover-foreground shadow-float">
        <Dialog.Title className="pr-7 text-base font-semibold">{title}</Dialog.Title>
        <Dialog.Description title={folder} className="mb-4 mt-1 text-sm leading-5 text-muted-foreground">{description || folder}</Dialog.Description>
        <Dialog.Close disabled={busy} aria-label={t("common.close")} className="absolute right-4 top-4 rounded-md p-1 hover:bg-secondary"><X className="size-4" /></Dialog.Close>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
