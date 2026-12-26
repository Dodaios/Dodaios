import * as Dialog from "@radix-ui/react-dialog";

import { useT } from "@/i18n";
import { AppshotEditor } from "@/views/AppshotEditor";

function returnToCorner(id: string, flyFrom: [number, number, number, number]) {
  void fetch("/api/appshot/latest/card", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ id, fly_from: flyFrom }),
  }).catch(() => undefined);
}

/**
 * Lazy-loaded Radix Dialog wrapper for the appshot editor.
 *
 * Kept out of `AppshotEditorHost` so `@radix-ui/react-dialog`,
 * `react-remove-scroll`, `@radix-ui/react-dismissable-layer`, and
 * `@radix-ui/react-focus-scope` (~25 KB minified) never ride in the startup
 * entry chunk while the editor is closed.
 */
export function AppshotEditorDialog({
  openId,
  close,
  applied,
}: {
  openId: string;
  close: () => void;
  applied: () => void;
}) {
  const t = useT();
  return (
    <Dialog.Root open onOpenChange={(open) => !open && close()}>
      <Dialog.Portal>
        <Dialog.Content
          aria-describedby={undefined}
          onEscapeKeyDown={(event) => event.preventDefault()}
          onPointerDownOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
          className="fixed inset-0 z-[95] outline-none"
          data-testid="appshot-editor-host"
        >
          <Dialog.Title className="sr-only">{t("appshots.editor_title")}</Dialog.Title>
          <AppshotEditor
            key={openId}
            appshotId={openId}
            onClose={(exit) => {
              // Saved or used: the picture flies back to the bottom of the card stack.
              if (exit?.flyFrom) returnToCorner(openId, exit.flyFrom);
              close();
            }}
            onApplied={applied}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
