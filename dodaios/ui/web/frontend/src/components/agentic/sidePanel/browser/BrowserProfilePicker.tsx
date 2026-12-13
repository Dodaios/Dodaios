import { useCallback, useEffect, useRef, useState } from "react";
import {
  Check,
  Download,
  Info,
  Loader2,
  RefreshCw,
  Trash2,
  UserRound,
} from "lucide-react";
import { useT } from "@/i18n";

export interface ExternalBrowserProfile {
  id: string;
  browser: string;
  browser_label: string;
  profile_name: string;
  display_name: string;
  email?: string;
  path: string;
  platform_note: string;
}

export interface ImportedBrowserProfile {
  id: string;
  name: string;
  browser: string;
  browser_label: string;
  source_profile_name: string;
  source_path: string;
  profile_dir: string;
  imported_at: string;
  imported_items: string[];
  cookie_count: number;
  bookmark_count: number;
  platform_note: string;
}

const ACTIVE_PROFILE_KEY = "jarvis.agenticIde.browserProfileId.v1";

export function getSelectedBrowserProfileId(): string {
  try {
    return localStorage.getItem(ACTIVE_PROFILE_KEY) || "";
  } catch {
    return "";
  }
}

export function setSelectedBrowserProfileId(profileId: string): void {
  try {
    if (profileId) {
      localStorage.setItem(ACTIVE_PROFILE_KEY, profileId);
    } else {
      localStorage.removeItem(ACTIVE_PROFILE_KEY);
    }
  } catch {
    // Storage may be unavailable in restricted contexts.
  }
}

interface BrowserProfilePickerProps {
  buttonClassName?: string;
  onSelectProfile?: (profile: ImportedBrowserProfile | null) => void;
}

export function BrowserProfilePicker({
  buttonClassName = "shrink-0 rounded-md p-1.5 hover:bg-secondary disabled:opacity-40",
  onSelectProfile,
}: BrowserProfilePickerProps) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [importingId, setImportingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [imported, setImported] = useState<ImportedBrowserProfile[]>([]);
  const [external, setExternal] = useState<ExternalBrowserProfile[]>([]);
  const [selectedId, setSelectedId] = useState<string>(getSelectedBrowserProfileId);
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [errorMessage, setErrorMessage] = useState<string>("");
  const containerRef = useRef<HTMLDivElement>(null);

  const loadProfiles = useCallback(async () => {
    if (typeof fetch !== "function") return;
    setLoading(true);
    setErrorMessage("");
    try {
      const [importedRes, externalRes] = await Promise.all([
        fetch("/api/agentic-ide/browser/profiles"),
        fetch("/api/agentic-ide/browser/external-profiles"),
      ]);
      if (importedRes.ok) {
        const body = (await importedRes.json()) as { profiles?: ImportedBrowserProfile[] };
        setImported(Array.isArray(body.profiles) ? body.profiles : []);
      }
      if (externalRes.ok) {
        const body = (await externalRes.json()) as { profiles?: ExternalBrowserProfile[] };
        setExternal(Array.isArray(body.profiles) ? body.profiles : []);
      }
    } catch {
      setErrorMessage(t("ide_side_panel.browser.profiles.load_error"));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    if (!open) return undefined;
    void loadProfiles();
    const handlePointerDown = (event: PointerEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open, loadProfiles]);

  const handleSelect = (profile: ImportedBrowserProfile | null) => {
    const nextId = profile?.id ?? "";
    setSelectedId(nextId);
    setSelectedBrowserProfileId(nextId);
    onSelectProfile?.(profile);
    setStatusMessage(
      profile
        ? t("ide_side_panel.browser.profiles.switched").replace("{profile}", profile.name)
        : t("ide_side_panel.browser.profiles.switched_default"),
    );
  };

  const handleImport = async (ext: ExternalBrowserProfile) => {
    if (importingId || typeof fetch !== "function") return;
    setImportingId(ext.id);
    setErrorMessage("");
    setStatusMessage("");
    try {
      const res = await fetch("/api/agentic-ide/browser/profiles/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          browser: ext.browser,
          source_path: ext.path,
          name: `${ext.browser_label} · ${ext.display_name}`,
        }),
      });
      const body = (await res.json()) as {
        ok?: boolean;
        profile?: ImportedBrowserProfile;
        detail?: string;
      };
      if (!res.ok || !body.profile) {
        setErrorMessage(body.detail || t("ide_side_panel.browser.profiles.import_error"));
        return;
      }
      const nextProfile = body.profile;
      setImported((prev) => [nextProfile, ...prev.filter((item) => item.id !== nextProfile.id)]);
      setSelectedId(nextProfile.id);
      setSelectedBrowserProfileId(nextProfile.id);
      onSelectProfile?.(nextProfile);
      setStatusMessage(
        t("ide_side_panel.browser.profiles.imported_success").replace("{profile}", nextProfile.name),
      );
    } catch {
      setErrorMessage(t("ide_side_panel.browser.profiles.import_error"));
    } finally {
      setImportingId(null);
    }
  };

  const handleDelete = async (profileId: string) => {
    if (deletingId || typeof fetch !== "function") return;
    setDeletingId(profileId);
    setErrorMessage("");
    try {
      const res = await fetch(`/api/agentic-ide/browser/profiles/${encodeURIComponent(profileId)}`, {
        method: "DELETE",
      });
      if (!res.ok) {
        setErrorMessage(t("ide_side_panel.browser.profiles.delete_error"));
        return;
      }
      setImported((prev) => prev.filter((item) => item.id !== profileId));
      if (selectedId === profileId) {
        setSelectedId("");
        setSelectedBrowserProfileId("");
        onSelectProfile?.(null);
      }
      setStatusMessage(t("ide_side_panel.browser.profiles.deleted_success"));
    } catch {
      setErrorMessage(t("ide_side_panel.browser.profiles.delete_error"));
    } finally {
      setDeletingId(null);
    }
  };

  const activeProfile = imported.find((item) => item.id === selectedId) ?? null;

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        type="button"
        data-testid="ide-browser-profile-picker"
        className={`${buttonClassName} relative ${open || activeProfile ? "bg-secondary text-foreground" : ""}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label={t("ide_side_panel.browser.profiles.button_label")}
        title={
          activeProfile
            ? `${t("ide_side_panel.browser.profiles.button_label")}: ${activeProfile.name}`
            : t("ide_side_panel.browser.profiles.button_label")
        }
        onClick={() => setOpen((prev) => !prev)}
      >
        <UserRound size={15} />
        {activeProfile && (
          <span
            aria-hidden
            className="absolute right-0.5 top-0.5 h-1.5 w-1.5 rounded-full bg-emerald-500"
          />
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label={t("ide_side_panel.browser.profiles.popover_title")}
          data-testid="ide-browser-profile-popover"
          className="absolute right-0 top-full z-40 mt-1.5 w-80 rounded-lg border border-border bg-popover p-3 text-xs text-popover-foreground shadow-lg"
        >
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="font-semibold text-foreground">
              {t("ide_side_panel.browser.profiles.popover_title")}
            </span>
            <button
              type="button"
              onClick={() => void loadProfiles()}
              disabled={loading}
              aria-label={t("ide_side_panel.browser.profiles.refresh")}
              className="rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40"
            >
              <RefreshCw size={12} className={loading ? "animate-spin" : undefined} />
            </button>
          </div>

          {statusMessage && (
            <p
              role="status"
              data-testid="ide-browser-profile-status"
              className="mb-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-1.5 text-[11px] text-emerald-700 dark:text-emerald-300"
            >
              {statusMessage}
            </p>
          )}
          {errorMessage && (
            <p
              role="alert"
              className="mb-2 rounded-md border border-destructive/30 bg-destructive/10 px-2 py-1.5 text-[11px] text-destructive"
            >
              {errorMessage}
            </p>
          )}

          {/* Active & Imported Profiles */}
          <div className="mb-3 space-y-1">
            <button
              type="button"
              data-testid="ide-browser-profile-default"
              onClick={() => handleSelect(null)}
              className={`flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left transition-colors ${
                !selectedId ? "bg-secondary font-medium text-foreground" : "hover:bg-secondary/60"
              }`}
            >
              <span className="truncate">{t("ide_side_panel.browser.profiles.default_profile")}</span>
              {!selectedId && <Check size={13} className="shrink-0 text-emerald-500" />}
            </button>

            {imported.map((profile) => {
              const isSelected = selectedId === profile.id;
              return (
                <div
                  key={profile.id}
                  data-testid={`ide-browser-imported-${profile.id}`}
                  className={`flex items-center gap-1.5 rounded-md px-2 py-1.5 transition-colors ${
                    isSelected ? "bg-secondary text-foreground" : "hover:bg-secondary/60"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => handleSelect(profile)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="truncate font-medium">{profile.name}</span>
                      {isSelected && <Check size={12} className="shrink-0 text-emerald-500" />}
                    </div>
                    <div className="truncate text-[10px] text-muted-foreground">
                      {t("ide_side_panel.browser.profiles.stats")
                        .replace("{bookmarks}", String(profile.bookmark_count))
                        .replace("{cookies}", String(profile.cookie_count))}
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={deletingId === profile.id}
                    aria-label={t("ide_side_panel.browser.profiles.delete")}
                    onClick={() => void handleDelete(profile.id)}
                    className="shrink-0 rounded p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-40"
                  >
                    {deletingId === profile.id ? (
                      <Loader2 size={12} className="animate-spin" />
                    ) : (
                      <Trash2 size={12} />
                    )}
                  </button>
                </div>
              );
            })}
          </div>

          {/* Import from external browsers */}
          <div className="border-t border-border/70 pt-2.5">
            <div className="mb-1.5 font-medium text-muted-foreground">
              {t("ide_side_panel.browser.profiles.import_heading")}
            </div>

            {loading && external.length === 0 ? (
              <div className="flex items-center gap-1.5 py-2 text-muted-foreground">
                <Loader2 size={13} className="animate-spin" />
                <span>{t("ide_side_panel.browser.profiles.loading")}</span>
              </div>
            ) : external.length === 0 ? (
              <p className="py-1.5 text-[11px] text-muted-foreground">
                {t("ide_side_panel.browser.profiles.empty_external")}
              </p>
            ) : (
              <div className="max-h-52 space-y-1.5 overflow-y-auto pr-0.5">
                {external.map((ext) => {
                  const busy = importingId === ext.id;
                  return (
                    <div
                      key={ext.id}
                      data-testid={`ide-browser-external-${ext.id}`}
                      className="rounded-md border border-border/60 bg-background/60 p-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="truncate font-medium text-foreground">
                            {ext.browser_label} · {ext.display_name}
                          </div>
                          {ext.email && (
                            <div className="truncate text-[10px] text-muted-foreground">
                              {ext.email}
                            </div>
                          )}
                        </div>
                        <button
                          type="button"
                          disabled={busy || importingId !== null}
                          data-testid={`ide-browser-import-btn-${ext.id}`}
                          onClick={() => void handleImport(ext)}
                          className="inline-flex shrink-0 items-center gap-1 rounded-md bg-secondary px-2 py-1 text-[11px] font-medium text-foreground hover:bg-secondary/80 disabled:opacity-50"
                        >
                          {busy ? (
                            <Loader2 size={11} className="animate-spin" />
                          ) : (
                            <Download size={11} />
                          )}
                          {t("ide_side_panel.browser.profiles.import_action")}
                        </button>
                      </div>
                      {ext.platform_note && (
                        <p className="mt-1 flex items-start gap-1 text-[10px] leading-snug text-muted-foreground">
                          <Info size={10} className="mt-0.5 shrink-0" aria-hidden />
                          <span>{ext.platform_note}</span>
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
