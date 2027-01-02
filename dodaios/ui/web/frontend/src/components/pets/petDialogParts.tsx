import type { ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

/**
 * The frame both "Create pet" dialogs share: overlay, header with title and
 * close button, a scrolling body (the form) and the cancel / create footer.
 * While `busy` the dialog cannot be dismissed.
 */
export function PetDialogFrame({
  open,
  onOpenChange,
  busy,
  testId,
  title,
  description,
  widthClass,
  formId,
  submitTestId,
  submitLabel,
  pendingLabel,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  busy: boolean;
  testId: string;
  title: string;
  description: string;
  /** Tailwind width and max-height of the panel. */
  widthClass: string;
  formId: string;
  submitTestId: string;
  submitLabel?: string;
  pendingLabel?: string;
  /** The form itself, carrying `id={formId}`. */
  children: ReactNode;
}) {
  const t = useT();
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-scrim/75 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0 motion-reduce:animate-none" />
        <Dialog.Content
          data-testid={testId}
          className={cn(
            "fixed inset-0 z-[80] m-auto flex h-fit flex-col overflow-hidden rounded-2xl border border-border bg-popover text-popover-foreground shadow-float outline-none data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 motion-reduce:animate-none",
            widthClass,
          )}
        >
          <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
            <div className="min-w-0">
              <Dialog.Title className="text-lg font-semibold text-foreground-strong">{title}</Dialog.Title>
              <Dialog.Description className="mt-0.5 text-sm text-muted-foreground">
                {description}
              </Dialog.Description>
            </div>
            <Dialog.Close
              disabled={busy}
              aria-label={t("common.close")}
              className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
            >
              <X className="h-4 w-4" aria-hidden />
            </Dialog.Close>
          </div>

          {children}

          <div className="flex justify-end gap-2 border-t border-border px-6 py-4">
            <Button type="button" variant="ghost" disabled={busy} onClick={() => onOpenChange(false)}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" form={formId} disabled={busy} data-testid={submitTestId}>
              {busy && <Loader2 className="animate-spin" aria-hidden />}
              {busy ? pendingLabel ?? t("pets.create_dialog.creating") : submitLabel ?? t("pets.create_dialog.create")}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** A labelled text input with a character counter and an inline error. */
export function CountedField({
  id,
  label,
  value,
  max,
  testId,
  placeholder,
  error,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  max: number;
  testId: string;
  placeholder?: string;
  error?: string;
  onChange: (value: string) => void;
}) {
  const errorId = `${id}-error`;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="text-sm font-medium text-foreground">
          {label}
        </label>
        <span className="text-xs text-foreground-faint">{`${value.length}/${max}`}</span>
      </div>
      <Input
        id={id}
        data-testid={testId}
        className="mt-1.5"
        value={value}
        maxLength={max}
        placeholder={placeholder}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      <FieldError id={errorId} message={error} />
    </div>
  );
}

export function FieldError({ id, message }: { id: string; message?: string }) {
  return message ? (
    <p id={id} role="alert" className="mt-1.5 text-sm text-destructive">
      {message}
    </p>
  ) : null;
}
