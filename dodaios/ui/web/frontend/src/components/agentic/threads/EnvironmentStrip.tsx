import { useCallback, useEffect, useState } from "react";
import { Laptop, RefreshCw, Server } from "lucide-react";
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

interface EnvironmentStripProps {
  selected: EnvironmentFilter;
  onSelect: (envId: EnvironmentFilter) => void;
}

/**
 * Compact multi-environment switcher/status bar for the IDE sidebar.
 *
 * When only the local host exists, renders a quiet single-line host pill so
 * the sidebar stays uncluttered. Once paired remote servers are present,
 * offers quick filtering across "All", "This PC", and each remote server with
 * live online status dots, latency badges, and an on-demand probe action.
 */
export function EnvironmentStrip({ selected, onSelect }: EnvironmentStripProps) {
  const t = useT();
  const [environments, setEnvironments] = useState<EnvironmentSummary[]>([]);
  const [probing, setProbing] = useState(false);

  const load = useCallback(async (probe: boolean) => {
    if (probe) setProbing(true);
    try {
      const items = await fetchEnvironments(probe);
      setEnvironments(items);
    } catch {
      // Offline or test environments without the endpoint degrade quietly.
    } finally {
      if (probe) setProbing(false);
    }
  }, []);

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

  // Single-host mode: compact local host pill without visual clutter.
  if (remoteEnvs.length === 0) {
    const label = localEnv?.name || t("ide_threads.environments.local");
    const tooltip = localEnv?.version ? `${label} · v${localEnv.version}` : label;
    return (
      <div
        data-testid="ide-environment-strip"
        aria-label={t("ide_threads.environments.label")}
        className="mb-1.5 flex items-center justify-between gap-1.5 px-1.5 pt-1"
      >
        <span
          data-testid="ide-env-local-pill"
          title={tooltip}
          className="inline-flex min-w-0 items-center gap-1.5 rounded-full bg-muted/60 px-2 py-0.5 text-micro text-muted-foreground"
        >
          <span
            aria-label={t("ide_threads.environments.online")}
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"
          />
          <Laptop aria-hidden className="h-3 w-3 shrink-0" strokeWidth={1.75} />
          <span className="truncate">{label}</span>
        </span>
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
    );
  }

  return (
    <div
      data-testid="ide-environment-strip"
      role="region"
      aria-label={t("ide_threads.environments.label")}
      className="mb-2 flex items-center gap-1 px-1.5 pt-1"
    >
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
  );
}
