import { useCallback, useEffect, useState } from "react";
import { ExternalLink, Laptop, Plus, RefreshCw, Server } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { FOCUS_RING } from "./threadTreeParts";

export interface EnvironmentSummary {
  id: string;
  name: string;
  kind: "local" | "remote";
  address: string;
  online: boolean;
  latency_ms: number | null;
  version: string | null;
  platform: string | null;
  project_count: number;
}

export interface RemoteProjectSummary {
  name: string;
  path: string;
}

export interface EnvironmentOverview {
  env_id: string;
  name: string;
  address: string;
  online: boolean;
  latency_ms: number | null;
  projects: RemoteProjectSummary[];
  project_count: number;
  thread_count?: number | null;
  error: string | null;
}

export interface RemoteThreadResult {
  env_id: string;
  env_name: string;
  address: string;
  session_id: string;
  cwd: string;
  provider: string;
  title: string;
}

export type EnvironmentFilter = "all" | "local" | string;

export async function fetchEnvironments(probe = false): Promise<EnvironmentSummary[]> {
  const res = await fetch(`/api/environments?probe=${probe ? "true" : "false"}`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { environments?: EnvironmentSummary[] };
  return Array.isArray(data.environments) ? data.environments : [];
}

export async function probeEnvironment(envId: string): Promise<EnvironmentSummary> {
  const res = await fetch(`/api/environments/${encodeURIComponent(envId)}/probe`, {
    method: "POST",
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as EnvironmentSummary;
}

export async function fetchEnvironmentOverview(envId: string): Promise<EnvironmentOverview> {
  const res = await fetch(`/api/environments/${encodeURIComponent(envId)}/overview`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as EnvironmentOverview;
}

export async function startRemoteThread(
  envId: string,
  body: { cwd: string; prompt?: string; runner?: string },
): Promise<RemoteThreadResult> {
  const res = await fetch(`/api/environments/${encodeURIComponent(envId)}/threads`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      cwd: body.cwd,
      prompt: body.prompt ?? "",
      runner: body.runner ?? "",
    }),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as RemoteThreadResult;
}

function remoteUiHref(address: string): string {
  const trimmed = address.trim().replace(/\/+$/, "");
  if (!trimmed) return "#";
  if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) return trimmed;
  return `http://${trimmed}`;
}

interface EnvironmentStripProps {
  selected: EnvironmentFilter;
  onSelect: (envId: EnvironmentFilter) => void;
  onRemoteThreadCreated?: (result: RemoteThreadResult) => void;
}

/**
 * Compact multi-environment switcher and remote overview bar for the IDE sidebar.
 *
 * Stays hidden when only the local host exists so single-machine workspaces
 * remain uncluttered. Once paired remote servers are present, offers quick
 * filtering across "All", "This PC", and each remote server, plus a compact
 * remote overview bar with project count, live latency, "Open Remote UI", and
 * a one-click "New remote thread" action.
 */
export function EnvironmentStrip({
  selected,
  onSelect,
  onRemoteThreadCreated,
}: EnvironmentStripProps) {
  const t = useT();
  const [environments, setEnvironments] = useState<EnvironmentSummary[]>([]);
  const [probing, setProbing] = useState(false);
  const [overview, setOverview] = useState<EnvironmentOverview | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [creatingThread, setCreatingThread] = useState(false);
  const [threadStatus, setThreadStatus] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadOverview = useCallback(async (envId: string) => {
    setOverviewLoading(true);
    try {
      const data = await fetchEnvironmentOverview(envId);
      setOverview(data);
    } catch {
      setOverview(null);
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  const load = useCallback(
    async (probe: boolean) => {
      if (probe) setProbing(true);
      try {
        const items = await fetchEnvironments(probe);
        setEnvironments(items);
        if (probe && selected !== "all" && selected !== "local") {
          void loadOverview(selected);
        }
      } catch {
        // Offline or test environments without the endpoint degrade quietly.
      } finally {
        if (probe) setProbing(false);
      }
    },
    [loadOverview, selected],
  );

  useEffect(() => {
    let active = true;
    void fetchEnvironments(false)
      .then((items) => {
        if (active) setEnvironments(items);
      })
      .catch(() => {
        // Degrade quietly when the endpoint is unavailable.
      });
    return () => {
      active = false;
    };
  }, []);

  const localEnv = environments.find((env) => env.kind === "local") ?? null;
  const remoteEnvs = environments.filter((env) => env.kind === "remote");
  const selectedRemote =
    selected !== "all" && selected !== "local"
      ? remoteEnvs.find((env) => env.id === selected) ?? null
      : null;

  useEffect(() => {
    setThreadStatus(null);
    if (!selectedRemote) {
      setOverview(null);
      setOverviewLoading(false);
      return;
    }
    let active = true;
    setOverviewLoading(true);
    void fetchEnvironmentOverview(selectedRemote.id)
      .then((data) => {
        if (active) setOverview(data);
      })
      .catch(() => {
        if (active) setOverview(null);
      })
      .finally(() => {
        if (active) setOverviewLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedRemote]);

  if (remoteEnvs.length === 0) {
    return null;
  }

  const handleNewRemoteThread = async () => {
    if (!selectedRemote || creatingThread) return;
    setCreatingThread(true);
    setThreadStatus(null);
    try {
      const defaultCwd = overview?.projects[0]?.path ?? "";
      const created = await startRemoteThread(selectedRemote.id, { cwd: defaultCwd });
      setThreadStatus({ kind: "ok", text: t("ide_threads.environments.thread_created") });
      onRemoteThreadCreated?.(created);
    } catch {
      setThreadStatus({ kind: "err", text: t("ide_threads.environments.thread_failed") });
    } finally {
      setCreatingThread(false);
    }
  };

  const effectiveOnline = overview ? overview.online : (selectedRemote?.online ?? false);
  const effectiveLatency = overview ? overview.latency_ms : (selectedRemote?.latency_ms ?? null);
  const effectiveAddress = overview?.address || selectedRemote?.address || "";
  const effectiveProjectCount = overview
    ? overview.project_count
    : (selectedRemote?.project_count ?? 0);

  return (
    <div
      data-testid="ide-environment-strip"
      role="region"
      aria-label={t("ide_threads.environments.label")}
      className="mb-2 flex flex-col gap-1.5 px-1.5 pt-1"
    >
      <div className="flex items-center gap-1">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
          <button
            type="button"
            data-testid="ide-env-filter-all"
            aria-pressed={selected === "all"}
            onClick={() => onSelect("all")}
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-micro font-medium transition-colors",
              FOCUS_RING,
              selected === "all"
                ? "bg-primary/15 text-foreground-strong"
                : "bg-muted/50 text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <span>{t("ide_threads.environments.all")}</span>
          </button>

          {localEnv && (
            <button
              type="button"
              data-testid="ide-env-filter-local"
              aria-pressed={selected === "local"}
              title={localEnv.version ? `${localEnv.name} · v${localEnv.version}` : localEnv.name}
              onClick={() => onSelect("local")}
              className={cn(
                "inline-flex max-w-[120px] items-center gap-1 rounded-full px-2 py-0.5 text-micro transition-colors",
                FOCUS_RING,
                selected === "local"
                  ? "bg-primary/15 font-medium text-foreground-strong"
                  : "bg-muted/50 text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              <span
                aria-label={t("ide_threads.environments.online")}
                className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"
              />
              <Laptop aria-hidden className="h-3 w-3 shrink-0" strokeWidth={1.75} />
              <span className="truncate">{t("ide_threads.environments.local")}</span>
            </button>
          )}

          {remoteEnvs.map((env) => {
            const active = selected === env.id;
            const statusLabel = t(
              env.online ? "ide_threads.environments.online" : "ide_threads.environments.offline",
            );
            const latencyLabel =
              env.online && env.latency_ms !== null
                ? fill(t("ide_threads.environments.latency"), { ms: env.latency_ms })
                : null;
            return (
              <button
                key={env.id}
                type="button"
                data-testid={`ide-env-filter-${env.id}`}
                aria-pressed={active}
                title={`${env.name} (${env.address}) · ${statusLabel}${latencyLabel ? ` · ${latencyLabel}` : ""}`}
                onClick={() => onSelect(env.id)}
                className={cn(
                  "inline-flex max-w-[150px] items-center gap-1 rounded-full px-2 py-0.5 text-micro transition-colors",
                  FOCUS_RING,
                  active
                    ? "bg-primary/15 font-medium text-foreground-strong"
                    : "bg-muted/50 text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <span
                  aria-label={statusLabel}
                  className={cn(
                    "h-1.5 w-1.5 shrink-0 rounded-full",
                    env.online ? "bg-emerald-500" : "bg-muted-foreground/40",
                  )}
                />
                <Server aria-hidden className="h-3 w-3 shrink-0" strokeWidth={1.75} />
                <span className="truncate">{env.name}</span>
                {latencyLabel && (
                  <span
                    data-testid={`ide-env-latency-${env.id}`}
                    className="shrink-0 tabular-nums text-[10px] text-muted-foreground"
                  >
                    {latencyLabel}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          data-testid="ide-env-probe-btn"
          disabled={probing}
          aria-label={t(probing ? "ide_threads.environments.probing" : "ide_threads.environments.probe")}
          title={t("ide_threads.environments.probe")}
          onClick={() => void load(true)}
          className={cn(
            "flex h-5 w-5 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50",
            FOCUS_RING,
          )}
        >
          <RefreshCw
            aria-hidden
            className={cn("h-3 w-3", probing && "animate-spin")}
            strokeWidth={1.75}
          />
        </button>
      </div>

      {selectedRemote && (
        <div
          data-testid="remote-env-overview-bar"
          className="flex flex-col gap-1.5 rounded-lg border border-border/60 bg-muted/40 px-2 py-1.5 text-micro"
        >
          <div className="flex items-center justify-between gap-1.5">
            <div className="flex min-w-0 items-center gap-1.5">
              <span
                className={cn(
                  "h-1.5 w-1.5 shrink-0 rounded-full",
                  overviewLoading
                    ? "animate-pulse bg-amber-400"
                    : effectiveOnline
                      ? "bg-emerald-500"
                      : "bg-muted-foreground/40",
                )}
              />
              <span className="truncate font-medium text-foreground">
                {overviewLoading
                  ? t("ide_threads.environments.loading_overview")
                  : effectiveOnline
                    ? fill(t("ide_threads.environments.projects_count"), {
                        count: effectiveProjectCount,
                      })
                    : t("ide_threads.environments.unreachable")}
              </span>
            </div>
            {effectiveOnline && effectiveLatency !== null && (
              <span
                data-testid="remote-env-overview-latency"
                className="shrink-0 tabular-nums text-[10px] text-muted-foreground"
              >
                {fill(t("ide_threads.environments.latency"), { ms: effectiveLatency })}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              data-testid="remote-env-new-thread"
              disabled={creatingThread || (!overviewLoading && !effectiveOnline)}
              onClick={() => void handleNewRemoteThread()}
              className={cn(
                "inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-primary/15 px-2 py-1 font-medium text-foreground-strong transition-colors hover:bg-primary/25 disabled:cursor-not-allowed disabled:opacity-50",
                FOCUS_RING,
              )}
            >
              <Plus aria-hidden className="h-3 w-3 shrink-0" strokeWidth={2} />
              <span className="truncate">
                {creatingThread
                  ? t("ide_threads.environments.creating_thread")
                  : t("ide_threads.environments.new_remote_thread")}
              </span>
            </button>

            <a
              data-testid="remote-env-open-ui"
              href={remoteUiHref(effectiveAddress)}
              target="_blank"
              rel="noopener noreferrer"
              title={effectiveAddress}
              className={cn(
                "inline-flex shrink-0 items-center gap-1 rounded-md border border-border/60 bg-background/60 px-2 py-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
                FOCUS_RING,
              )}
            >
              <ExternalLink aria-hidden className="h-3 w-3 shrink-0" strokeWidth={1.75} />
              <span>{t("ide_threads.environments.open_remote_ui")}</span>
            </a>
          </div>

          {threadStatus && (
            <div
              data-testid="remote-env-thread-status"
              className={cn(
                "truncate text-[10px]",
                threadStatus.kind === "ok" ? "text-emerald-600 dark:text-emerald-400" : "text-destructive",
              )}
            >
              {threadStatus.text}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
