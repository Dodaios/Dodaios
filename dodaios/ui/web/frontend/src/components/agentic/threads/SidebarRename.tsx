import { useRef, useState } from "react";
import { Check, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";

/**
 * A sidebar row's name being edited in place: Enter, the tick or leaving the
 * field saves, Escape and the cross leave the name as it was.
 */
export function SidebarRename({ value, label, saveLabel, maxLength, selectAll = false, placeholder, testId, className, onSave, onCancel }: {
  value: string;
  label: string;
  saveLabel: string;
  maxLength: number;
  /** Mark the whole name, so typing replaces it. */
  selectAll?: boolean;
  placeholder?: string;
  testId?: string;
  className?: string;
  onSave: (value: string) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const [text, setText] = useState(value);
  // The field loses the focus as it closes; that must not save a second time, nor after Escape.
  const closed = useRef(false);
  const close = (action: () => void) => {
    if (closed.current) return;
    closed.current = true;
    action();
  };
  const save = () => close(() => onSave(text));
  const cancel = () => close(onCancel);
  return <form className={cn("flex min-h-[30px] min-w-0 flex-1 items-center gap-1", className)}
    onSubmit={(event) => { event.preventDefault(); save(); }}>
    <input autoFocus aria-label={label} value={text} maxLength={maxLength} placeholder={placeholder} data-testid={testId}
      onFocus={(event) => { if (selectAll) event.currentTarget.select(); }}
      onChange={(event) => setText(event.target.value)}
      onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); cancel(); } }}
      onBlur={save}
      className="min-w-0 flex-1 rounded border border-input bg-background px-2 py-1 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
    <button type="submit" aria-label={saveLabel} className="rounded p-1 text-muted-foreground hover:text-foreground"><Check className="h-4 w-4" /></button>
    <button type="button" aria-label={t("ide_threads.cancel_renaming")} onMouseDown={(event) => event.preventDefault()} onClick={cancel}
      className="rounded p-1 text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
  </form>;
}
