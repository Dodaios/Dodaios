import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { backendMessage } from "@/lib/backendMessage";
import { useEventStore } from "@/store/events";

export interface CliImportSource {
  id: string;
  label: string;
  path: string;
  found: boolean;
  server_count: number;
  new_count: number;
  error: string | null;
}

interface ImportSourcesResponse {
  sources: CliImportSource[];
}

interface ImportClisResponse {
  ok: boolean;
  count: number;
  added: string[];
  skipped: number;
  sources_used: string[];
  note: string;
  note_code?: string;
  note_params?: Record<string, string>;
}

async function fetchImportSources(): Promise<ImportSourcesResponse> {
  const res = await fetch("/api/mcps/import-sources");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function postImportFromClis(sources: string[]): Promise<ImportClisResponse> {
  const res = await fetch("/api/mcps/import-from-clis", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sources }),
  });
  if (!res.ok) {
    const txt = await res.text().catch(() => "");
    throw new Error(`HTTP ${res.status}: ${txt || res.statusText}`);
  }
  return res.json();
}

export function ImportClisDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  const qc = useQueryClient();
  const pushToast = useEventStore((s) => s.pushToast);
  const [selected, setSelected] = useState<string[]>([]);
  const [initialized, setInitialized] = useState(false);

  const sourcesQuery = useQuery({
    queryKey: ["mcp-import-sources"],
    queryFn: fetchImportSources,
  });

  const foundSources = (sourcesQuery.data?.sources ?? []).filter((s) => s.found);

  useEffect(() => {
    if (!sourcesQuery.data || initialized) return;
    const defaults = sourcesQuery.data.sources
      .filter((s) => s.found && s.new_count > 0 && !s.error)
      .map((s) => s.id);
    setSelected(defaults);
    setInitialized(true);
  }, [sourcesQuery.data, initialized]);

  const toggleSource = (id: string) => {
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const runImport = useMutation({
    mutationFn: () => postImportFromClis(selected),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["mcps"] });
      qc.invalidateQueries({ queryKey: ["mcp-import-sources"] });
      pushToast(
        res.count > 0 ? "success" : "info",
        backendMessage(t, "mcps_view.cli_import_note", res.note_code, res.note_params, res.note),
      );
      onClose();
    },
    onError: (err) => {
      pushToast("error", `${t("mcps_view.import_failed")}: ${(err as Error).message}`);
    },
  });

  const summaryOf = (source: CliImportSource): string => {
    if (source.error) return t("common.error");
    if (source.server_count === 0) return t("mcps_view.import_clis_none");
    if (source.new_count === 0) {
      return fill(t("mcps_view.import_clis_all_present"), { total: String(source.server_count) });
    }
    return fill(t("mcps_view.import_clis_counts"), {
      new: String(source.new_count),
      total: String(source.server_count),
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label={t("mcps_view.import_clis_title")}
    >
      <div className="flex w-full max-w-xl flex-col rounded-lg bg-popover shadow-float">
        <div className="flex items-start justify-between gap-4 border-b border-border p-6">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <Download className="h-4 w-4 text-muted-foreground" />
              <h3 className="font-display text-lg font-semibold tracking-tight">
                {t("mcps_view.import_clis_title")}
              </h3>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {t("mcps_view.import_clis_description")}
            </p>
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
              {t("mcps_view.import_clis_empty")}
            </div>
          )}
          {!sourcesQuery.isLoading && !sourcesQuery.error && foundSources.length > 0 && (
            <ul className="space-y-2">
              {foundSources.map((source) => {
                const disabled = source.server_count === 0 || Boolean(source.error);
                const checked = selected.includes(source.id);
                return (
                  <li key={source.id}>
                    <label
                      className={`flex items-start gap-3 rounded-md border border-border px-3 py-2.5 text-sm ${
                        disabled ? "opacity-60" : "cursor-pointer hover:bg-secondary/60"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={disabled}
                        onChange={() => toggleSource(source.id)}
                        className="mt-1 h-4 w-4 accent-primary"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-foreground">{source.label}</span>
                          <span className="shrink-0 text-xs text-muted-foreground">
                            {summaryOf(source)}
                          </span>
                        </div>
                        <p
                          className="mt-0.5 truncate font-mono text-micro text-muted-foreground"
                          title={source.error ?? source.path}
                        >
                          {source.error ?? source.path}
                        </p>
                      </div>
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-border p-4">
          <Button type="button" variant="ghost" onClick={onClose}>
            {t("mcps_view.cancel")}
          </Button>
          <Button
            type="button"
            onClick={() => runImport.mutate()}
            disabled={runImport.isPending || selected.length === 0}
          >
            {runImport.isPending ? t("mcps_view.importing") : t("mcps_view.import_clis_action")}
          </Button>
        </div>
      </div>
    </div>
  );
}
