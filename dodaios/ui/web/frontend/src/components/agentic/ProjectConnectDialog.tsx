import { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, FolderOpen, Loader2, Pencil, X } from "lucide-react";
import { fetchFolders } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { FolderPicker } from "./FolderPicker";
import { leafName } from "./folderPaths";

interface Props {
  onClose: () => void;
  onConnect: (path: string, name?: string) => Promise<void>;
}

const focusRing =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover";
const secondaryButton = `inline-flex h-9 items-center justify-center gap-2 rounded-lg px-3.5 text-sm font-medium text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50 ${focusRing}`;
const primaryButton = `inline-flex h-9 items-center justify-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40 ${focusRing}`;

/** Single-step project connection: search, browse or create a folder and connect directly. */
export function ProjectConnectDialog({ onClose, onConnect }: Props) {
  const t = useT();
  const [name, setName] = useState("");
  const [editingName, setEditingName] = useState(false);
  const [candidate, setCandidate] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const pickerRegion = useRef<HTMLDivElement>(null);
  const nameInput = useRef<HTMLInputElement>(null);

  const focusSearch = () => {
    pickerRegion.current?.querySelector<HTMLInputElement>("input")?.focus();
  };

  useEffect(() => {
    if (editingName) nameInput.current?.focus();
  }, [editingName]);

  const perform = async (operation: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      await operation();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("ide_projects.connect_failed"));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const connectFolder = () => {
    if (!candidate) return;
    void perform(async () => {
      // Recents and pasted paths may have disappeared since they were listed.
      const folder = await fetchFolders(candidate, true);
      if (folder.error) throw new Error(folder.error);
      if (!folder.path) throw new Error(t("ide_projects.choose_folder_error"));
      await onConnect(folder.path, name.trim() || undefined);
    });
  };

  const displayName = candidate ? name.trim() || leafName(candidate) : "";

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !inFlight.current) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-background/70 backdrop-blur-sm" />
        <Dialog.Content
          aria-busy={busy}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            focusSearch();
          }}
          onEscapeKeyDown={(event) => {
            if (
              inFlight.current ||
              (event.target instanceof Element && event.target.closest("[data-escape-local]"))
            ) {
              event.preventDefault();
            }
          }}
          onInteractOutside={(event) => {
            if (inFlight.current) event.preventDefault();
          }}
          className="fixed left-1/2 top-1/2 z-[90] flex h-[min(42rem,calc(100dvh-2rem))] w-[calc(100vw-2rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-2xl border border-border bg-popover text-popover-foreground shadow-2xl"
        >
          <header className="flex shrink-0 items-center gap-3 px-5 pb-2.5 pt-5 sm:px-6">
            <Dialog.Title className="flex-1 text-lg font-semibold tracking-tight">
              {t("ide_projects.connect_title")}
            </Dialog.Title>
            <Dialog.Close
              disabled={busy}
              aria-label={t("common.close")}
              className={cn(
                "-mr-1.5 rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50",
                focusRing,
              )}
            >
              <X className="h-4 w-4" />
            </Dialog.Close>
            <Dialog.Description className="sr-only">
              {t("ide_projects.connect_description")}
            </Dialog.Description>
          </header>

          {/* The picker scrolls its own list; the dialog around it must not
              scroll as well, or the search field at the top leaves the screen. */}
          <fieldset
            disabled={busy}
            className="flex min-h-0 min-w-0 flex-1 flex-col px-2.5 disabled:opacity-60 sm:px-3.5"
          >
            <div ref={pickerRegion} className="flex min-h-0 min-w-0 flex-1 flex-col">
              <FolderPicker
                showSelection={false}
                selected={candidate}
                onSelect={(next) => {
                  setCandidate(next);
                  setError(null);
                }}
                onConfirm={connectFolder}
                className="pb-0 pt-1"
              />
            </div>
          </fieldset>

          <footer className="shrink-0 border-t border-border bg-muted/20 px-5 py-3.5 sm:px-6">
            {error && (
              <p role="alert" className="mb-2.5 text-sm text-destructive">
                {error}
              </p>
            )}
            <div className="flex items-center justify-between gap-3">
              {candidate ? (
                <div className="flex min-w-0 flex-1 items-center gap-2 text-sm" title={candidate}>
                  <FolderOpen
                    className="h-4 w-4 shrink-0 text-muted-foreground"
                    aria-hidden="true"
                  />
                  {editingName ? (
                    <div
                      data-escape-local=""
                      className="flex min-w-0 max-w-[14rem] flex-1 items-center gap-1 rounded-md border border-input bg-background px-2 py-1 focus-within:border-ring focus-within:ring-1 focus-within:ring-ring"
                    >
                      <input
                        ref={nameInput}
                        value={name}
                        disabled={busy}
                        onChange={(event) => setName(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Escape") {
                            event.preventDefault();
                            setEditingName(false);
                            focusSearch();
                          } else if (event.key === "Enter") {
                            event.preventDefault();
                            setEditingName(false);
                          }
                        }}
                        aria-label={t("ide_projects.project_name")}
                        placeholder={leafName(candidate)}
                        className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
                      />
                      <button
                        type="button"
                        aria-label={t("common.save")}
                        onClick={() => setEditingName(false)}
                        className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                      >
                        <Check className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setEditingName(true)}
                      aria-label={t("ide_projects.project_name")}
                      title={t("ide_projects.project_name_optional")}
                      className={cn(
                        "group inline-flex max-w-[48%] shrink-0 items-center gap-1.5 rounded-md px-1.5 py-0.5 text-left font-medium hover:bg-muted",
                        focusRing,
                      )}
                    >
                      <span className="truncate">{displayName}</span>
                      <Pencil
                        className="h-3 w-3 shrink-0 text-muted-foreground opacity-60 transition-opacity group-hover:opacity-100"
                        aria-hidden="true"
                      />
                    </button>
                  )}
                  <span className="min-w-0 truncate font-mono text-xs text-muted-foreground">
                    {candidate}
                  </span>
                </div>
              ) : (
                <p className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                  {t("ide_projects.choose_folder_hint")}
                </p>
              )}

              <div className="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={onClose}
                  className={secondaryButton}
                >
                  {t("common.cancel")}
                </button>
                <button
                  type="button"
                  disabled={busy || !candidate}
                  onClick={connectFolder}
                  className={primaryButton}
                >
                  {busy && <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" />}
                  {busy ? t("ide_projects.connecting") : t("ide_projects.connect_title")}
                </button>
              </div>
            </div>
          </footer>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
