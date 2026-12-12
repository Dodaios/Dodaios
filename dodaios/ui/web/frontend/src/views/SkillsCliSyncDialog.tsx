import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, RefreshCw, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { backendMessage } from "@/lib/backendMessage";
import { useEventStore } from "@/store/events";

export type SkillsCliMode = "import" | "sync";

interface SkillCliSource {
  id: string;
  label: string;
  path: string;
  found: boolean;
  skill_count: number;
  new_count: number;
  managed_count: number;
}

interface SkillSyncTarget {
  id: string;
  label: string;
  path: string;
  installed: boolean;
  exists: boolean;
  managed_count: number;
  is_shared_standard: boolean;
}

interface ImportSkillsResponse {
  ok: boolean;
  count: number;
  added: string[];
  skipped: number;
  drafted: string[];
  sources_used: string[];
  note: string;
  note_code?: string;
  note_params?: Record<string, string>;
}

interface SyncSkillsResponse {
  ok: boolean;
  synced: number;
  removed: number;
  skipped_manual: number;
  targets_used: string[];
  note: string;
  note_code?: string;
  note_params?: Record<string, string>;
}

async function fetchJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const txt = await res.text().catch(() => "");
    throw new Error(`HTTP ${res.status}: ${txt || res.statusText}`);
  }
  return res.json();
}

export function SkillsCliSyncDialog({
  initialMode,
  onClose,
}: {
  initialMode: SkillsCliMode;
  onClose: () => void;
}) {
  const t = useT();
  const qc = useQueryClient();
  const pushToast = useEventStore((s) => s.pushToast);
  const [mode, setMode] = useState<SkillsCliMode>(initialMode);
  const [selectedImport, setSelectedImport] = useState<string[]>([]);
  const [importInit, setImportInit] = useState(false);
  const [selectedSync, setSelectedSync] = useState<string[]>([]);
  const [syncInit, setSyncInit] = useState(false);
  const [includeBuiltin, setIncludeBuiltin] = useState(false);

  const sourcesQuery = useQuery({
    queryKey: ["skills-cli-sources"],
    queryFn: () => fetchJson<{ sources: SkillCliSource[] }>("/api/skills/cli-sources"),
    enabled: mode === "import",
  });

  const targetsQuery = useQuery({
    queryKey: ["skills-sync-targets"],
    queryFn: () => fetchJson<{ targets: SkillSyncTarget[] }>("/api/skills/sync-targets"),
    enabled: mode === "sync",
  });

  const foundSources = (sourcesQuery.data?.sources ?? []).filter((s) => s.found);
  const availableTargets = (targetsQuery.data?.targets ?? []).filter((tgt) => tgt.installed);

  useEffect(() => {
    if (!sourcesQuery.data || importInit) return;
    setSelectedImport(
      sourcesQuery.data.sources
        .filter((s) => s.found && s.new_count > 0)
        .map((s) => s.id),
    );
    setImportInit(true);
  }, [sourcesQuery.data, importInit]);

  useEffect(() => {
    if (!targetsQuery.data || syncInit) return;
    setSelectedSync(
      targetsQuery.data.targets
        .filter((tgt) => tgt.is_shared_standard || tgt.managed_count > 0)
        .map((tgt) => tgt.id),
    );
    setSyncInit(true);
  }, [targetsQuery.data, syncInit]);

  const toggleId = (list: string[], setList: (next: string[]) => void, id: string) => {
    setList(list.includes(id) ? list.filter((item) => item !== id) : [...list, id]);
  };

  const runImport = useMutation({
    mutationFn: (sources: string[]) =>
      postJson<ImportSkillsResponse>("/api/skills/import-from-clis", { sources }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["skills"] });
      qc.invalidateQueries({ queryKey: ["skills-cli-sources"] });
      pushToast(
        res.count > 0 ? "success" : "info",
        backendMessage(t, "skills_view.cli_import_note", res.note_code, res.note_params, res.note),
      );
      onClose();
    },
    onError: (err) => {
      pushToast("error", `${t("skills_view.cli_import_failed")}: ${(err as Error).message}`);
    },
  });

  const runSync = useMutation({
    mutationFn: (payload: { targets: string[]; include_builtin: boolean }) =>
      postJson<SyncSkillsResponse>("/api/skills/sync-to-clis", payload),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["skills-sync-targets"] });
      qc.invalidateQueries({ queryKey: ["skills-cli-sources"] });
      pushToast(
        res.synced > 0 ? "success" : "info",
        backendMessage(t, "skills_view.cli_sync_note", res.note_code, res.note_params, res.note),
      );
      onClose();
    },
    onError: (err) => {
      pushToast("error", `${t("skills_view.cli_sync_failed")}: ${(err as Error).message}`);
    },
  });

  const isImport = mode === "import";
  const title = isImport ? t("skills_view.cli_import_title") : t("skills_view.cli_sync_title");
  const description = isImport
    ? t("skills_view.cli_import_description")
    : t("skills_view.cli_sync_description");

  const importSummary = (src: SkillCliSource): string => {
    if (src.skill_count === 0) return t("skills_view.cli_import_none");
    if (src.new_count === 0) {
      return fill(t("skills_view.cli_import_all_present"), { total: String(src.skill_count) });
    }
    return fill(t("skills_view.cli_import_counts"), {
      new: String(src.new_count),
      total: String(src.skill_count),
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="flex w-full max-w-xl flex-col rounded-lg bg-popover shadow-float">
        <div className="flex items-start justify-between gap-4 border-b border-border p-6">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              {isImport ? (
                <Download className="h-4 w-4 text-muted-foreground" />
              ) : (
                <RefreshCw className="h-4 w-4 text-muted-foreground" />
              )}
              <h3 className="font-display text-lg font-semibold tracking-tight">{title}</h3>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{description}</p>
            <div className="mt-3 inline-flex rounded-md border border-border p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setMode("import")}
                className={`rounded px-2.5 py-1 transition-colors ${
                  isImport ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t("skills_view.cli_tab_import")}
              </button>
              <button
                type="button"
                onClick={() => setMode("sync")}
                className={`rounded px-2.5 py-1 transition-colors ${
                  !isImport ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {t("skills_view.cli_tab_sync")}
              </button>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("common.close")}
            className="shrink-0 text-muted-foreground hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[360px] overflow-y-auto p-6">
          {isImport ? (
            <>
              {sourcesQuery.isLoading && (
                <div className="py-6 text-center text-sm text-muted-foreground">
                  {t("common.loading")}
                </div>
              )}
              {sourcesQuery.error && (
                <div className="rounded-lg bg-secondary p-3 text-sm text-destructive">
                  {t("common.error")}: {(sourcesQuery.error as Error).message}
                </div>
              )}
              {!sourcesQuery.isLoading && !sourcesQuery.error && foundSources.length === 0 && (
                <div className="py-6 text-center text-sm text-muted-foreground">
                  {t("skills_view.cli_import_empty")}
                </div>
              )}
              {!sourcesQuery.isLoading && !sourcesQuery.error && foundSources.length > 0 && (
                <ul className="space-y-2">
                  {foundSources.map((src) => {
                    const disabled = src.skill_count === 0;
                    const checked = selectedImport.includes(src.id);
                    return (
                      <li key={src.id}>
                        <label
                          className={`flex items-start gap-3 rounded-md border border-border px-3 py-2.5 text-sm ${
                            disabled ? "opacity-60" : "cursor-pointer hover:bg-secondary/60"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggleId(selectedImport, setSelectedImport, src.id)}
                            className="mt-1 h-4 w-4 accent-primary"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-foreground">{src.label}</span>
                              <span className="shrink-0 text-xs text-muted-foreground">
                                {importSummary(src)}
                              </span>
                            </div>
                            <p
                              className="mt-0.5 truncate font-mono text-micro text-muted-foreground"
                              title={src.path}
                            >
                              {src.path}
                            </p>
                          </div>
                        </label>
                      </li>
                    );
                  })}
                </ul>
              )}
            </>
          ) : (
            <>
              {targetsQuery.isLoading && (
                <div className="py-6 text-center text-sm text-muted-foreground">
                  {t("common.loading")}
                </div>
              )}
              {targetsQuery.error && (
                <div className="rounded-lg bg-secondary p-3 text-sm text-destructive">
                  {t("common.error")}: {(targetsQuery.error as Error).message}
                </div>
              )}
              {!targetsQuery.isLoading && !targetsQuery.error && (
                <>
                  <ul className="space-y-2">
                    {availableTargets.map((target) => {
                      const checked = selectedSync.includes(target.id);
                      return (
                        <li key={target.id}>
                          <label className="flex cursor-pointer items-start gap-3 rounded-md border border-border px-3 py-2.5 text-sm hover:bg-secondary/60">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleId(selectedSync, setSelectedSync, target.id)}
                              className="mt-1 h-4 w-4 accent-primary"
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-medium text-foreground">{target.label}</span>
                                <span className="shrink-0 text-xs text-muted-foreground">
                                  {target.managed_count > 0
                                    ? fill(t("skills_view.cli_sync_managed"), {
                                        n: String(target.managed_count),
                                      })
                                    : t("skills_view.cli_sync_not_synced")}
                                </span>
                              </div>
                              <p
                                className="mt-0.5 truncate font-mono text-micro text-muted-foreground"
                                title={target.path}
                              >
                                {target.path}
                              </p>
                            </div>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                  <label className="mt-4 flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={includeBuiltin}
                      onChange={(e) => setIncludeBuiltin(e.target.checked)}
                      className="h-3.5 w-3.5 accent-primary"
                    />
                    <span>{t("skills_view.cli_sync_include_builtin")}</span>
                  </label>
                </>
              )}
            </>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border p-4">
          <Button type="button" variant="ghost" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          {isImport ? (
            <Button
              type="button"
              onClick={() => runImport.mutate(selectedImport)}
              disabled={runImport.isPending || selectedImport.length === 0}
            >
              {runImport.isPending
                ? t("skills_view.cli_importing")
                : t("skills_view.cli_import_action")}
            </Button>
          ) : (
            <Button
              type="button"
              onClick={() =>
                runSync.mutate({ targets: selectedSync, include_builtin: includeBuiltin })
              }
              disabled={runSync.isPending || selectedSync.length === 0}
            >
              {runSync.isPending
                ? t("skills_view.cli_syncing")
                : t("skills_view.cli_sync_action")}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
