import { useEffect, useState } from "react";
import { Loader2, X } from "lucide-react";
import { useEventStore } from "@/store/events";
import { removeAddedPlugin } from "@/lib/customConnector";
import { fill, translate } from "@/i18n";
import { withSlot } from "@/views/plugins/oauthClient";
import { BrandTile } from "@/views/plugins/pluginMarks";
import type { Plugin } from "@/views/plugins/pluginTypes";

// ---------------------------------------------------------------------------
// Disconnect Confirm Dialog — guards the destructive "remove plugin" action.
// Clicking the connected ✓ no longer disconnects immediately; it asks first.
// ---------------------------------------------------------------------------

export function DisconnectConfirmDialog({
  plugin,
  isPending,
  onCancel,
  onConfirm,
  errorMessage,
}: {
  plugin: Plugin;
  isPending: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  errorMessage: string | null;
}) {
  const assistantName = useEventStore((s) => s.assistantName);
  // Close on Escape (unless a removal is in flight).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isPending) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel, isPending]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="disconnect-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isPending) onCancel();
      }}
    >
      <div className="relative w-full max-w-sm overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center justify-between border-b border-border px-5 py-4">
          <div className="flex items-center gap-3">
            <BrandTile plugin={plugin} />
            <div>
              <h2
                id="disconnect-dialog-title"
                className="font-display text-base font-semibold tracking-tight"
              >
                {fill(translate("plugins_view.remove_named"), { plugin: plugin.name })}
              </h2>
              <p className="text-micro text-muted-foreground">
                {translate("plugins_view.disconnect_plugin")}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={isPending}
            className="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
            aria-label={translate("common.cancel")}
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="px-5 py-5">
          <p className="text-sm leading-relaxed text-muted-foreground">
            {withSlot(
              fill(translate("plugins_view.disconnect_body"), { assistant: assistantName }),
              "plugin",
              <span className="font-medium text-foreground">{plugin.name}</span>,
            )}
          </p>
          {errorMessage && (
            <div className="mt-3 rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {errorMessage}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onCancel}
            disabled={isPending}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
          >
            {translate("common.cancel")}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={isPending}
            className="inline-flex items-center gap-1.5 rounded-md bg-destructive px-3.5 py-1.5 text-xs font-semibold text-destructive-foreground transition-all hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-40"
          >
            {isPending ? (
              <>
                <Loader2 className="h-3 w-3 animate-spin" />
                {translate("plugins_view.removing")}
              </>
            ) : (
              translate("plugins_view.remove")
            )}
          </button>
        </footer>
      </div>
    </div>
  );
}

/** "Remove {name}?" for a plugin the owner added: drops the catalog entry,
 *  its stored sign-in and its tools. Built-in plugins never reach here. */
export function RemovePluginDialog({
  plugin,
  onCancel,
  onRemoved,
}: {
  plugin: Plugin;
  onCancel: () => void;
  onRemoved: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !pending) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel, pending]);

  const remove = async () => {
    setPending(true);
    setError(null);
    try {
      await removeAddedPlugin(plugin.id);
      onRemoved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setPending(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="remove-plugin-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget && !pending) onCancel();
      }}
    >
      <div className="relative w-full max-w-sm overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center gap-3 border-b border-border px-5 py-4">
          <BrandTile plugin={plugin} />
          <h2 id="remove-plugin-title" className="font-display text-base font-semibold tracking-tight">
            {fill(translate("plugins_view.remove_named"), { plugin: plugin.name })}
          </h2>
        </header>
        <div className="px-5 py-5">
          <p className="text-sm leading-relaxed text-muted-foreground">
            {translate("custom_connector.remove_body")}
          </p>
          {error && (
            <div role="alert" className="mt-3 rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}
        </div>
        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onCancel}
            disabled={pending}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
          >
            {translate("common.cancel")}
          </button>
          <button
            type="button"
            onClick={() => void remove()}
            disabled={pending}
            className="inline-flex items-center gap-1.5 rounded-md bg-destructive px-3.5 py-1.5 text-xs font-semibold text-destructive-foreground transition-all hover:bg-destructive/90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {pending && <Loader2 className="h-3 w-3 animate-spin" />}
            {translate("custom_connector.remove")}
          </button>
        </footer>
      </div>
    </div>
  );
}
