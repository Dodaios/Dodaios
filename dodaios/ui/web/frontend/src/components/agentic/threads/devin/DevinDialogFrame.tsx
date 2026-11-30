import * as Dialog from "@radix-ui/react-dialog";
import type { ReactNode } from "react";

import { useT } from "@/i18n";

/** The window every Devin send question shares; closing it keeps the message. */
export function DevinDialogFrame({ title, stale, onHold, children }: {
  title: string;
  stale: boolean;
  onHold: () => void;
  children: ReactNode;
}) {
  const t = useT();
  return <Dialog.Root open onOpenChange={(open) => { if (!open) onHold(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-background/80" />
      <Dialog.Content aria-describedby={undefined} className="fixed left-1/2 top-1/2 z-50 grid max-h-[85vh] w-[30rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 gap-3 overflow-y-auto rounded-lg border border-border bg-background p-4 text-sm text-foreground shadow-xl">
        <Dialog.Title className="font-medium">{title}</Dialog.Title>
        {stale ? <p role="alert" className="text-xs text-destructive">{t("devin.stale")}</p> : null}
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
