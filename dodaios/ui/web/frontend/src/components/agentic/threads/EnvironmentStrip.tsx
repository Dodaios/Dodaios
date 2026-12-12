import { BrandedSelect } from "@/components/ui/select";
import { useCallback, useEffect, useRef, useState } from "react";
import { ExternalLink, Laptop, Plus, RefreshCw, Server } from "lucide-react";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { pairedServersApi } from "@/lib/computersApi";
import { openExternalUrl } from "@/lib/openExternal";
import { FOCUS_RING } from "./threadTreeParts";

export interface EnvironmentSummary {
  id: string;
  name: string;
  kind: "local" | "remote";
  transport: "local" | "ssh" | "paired";
  enabled: boolean;
  address: string;
  online: boolean;
  latency_ms: number | null;
  version: string | null;
  platform: string | null;
  project_count: number;
}

export interface RemoteProjectSummary {
  id: string;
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
  threads?: { id: string; project_id: string; title: string }[];
  error: string | null;
}

export interface RemoteThreadResult {
  env_id: string;
  project_id: string;
  cwd: string;
  url?: string;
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

export async function startRemoteThread(envId: string, projectId: string, sessionId?: string): Promise<RemoteThreadResult> {
  const res = await fetch('/api/environments/' + encodeURIComponent(envId) + '/threads', {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, session_id: sessionId }),
    cache: "no-store",
  });
  if (!res.ok) throw new Error(String(res.status));
  const result = await res.json() as RemoteThreadResult;
  if (result.env_id !== envId || result.project_id !== projectId) throw new Error("Target changed");
  return result;
}

interface EnvironmentStripProps {
  selected: EnvironmentFilter;
  onSelect: (envId: EnvironmentFilter) => void;
  onRemoteThreadCreated?: (result: RemoteThreadResult) => void;
  onPairedChange?: (paired: boolean) => void;
}

export function EnvironmentStrip({
  selected, onSelect, onRemoteThreadCreated, onPairedChange,
}: EnvironmentStripProps) {
  const t = useT();
  const [environments, setEnvironments] = useState<EnvironmentSummary[]>([]);
  const [probing, setProbing] = useState(false);
  const [failed, setFailed] = useState(false);
  const generation = useRef(0);
  const load = useCallback(async (probe: boolean) => {
    const current = ++generation.current;
    setProbing(probe);
    try {
      const items = await fetchEnvironments(probe);
      if (current !== generation.current) return;
      setEnvironments(items);
      setFailed(false);
    } catch {
      if (current === generation.current) setFailed(true);
    } finally {
      if (current === generation.current) setProbing(false);
    }
  }, []);
  useEffect(() => {
    void load(false);
    const refresh = () => void load(false);
    window.addEventListener("computers-changed", refresh);
    return () => {
      generation.current++;
      window.removeEventListener("computers-changed", refresh);
    };
  }, [load]);

  const localEnv = environments.find((env) => env.kind === "local") ?? null;
  const remoteEnvs = environments.filter((env) => env.kind === "remote" && env.transport !== undefined);
  const selectedRemote = remoteEnvs.find((env) => env.id === selected);
  const paired = selectedRemote?.transport === "paired";
  useEffect(() => {
    onPairedChange?.(paired);
    if (environments.length && selected !== "all" && selected !== "local" && !selectedRemote) onSelect("all");
  }, [environments, selectedRemote, paired, onPairedChange, onSelect, selected]);

  if (!remoteEnvs.length) return null;
  return (
    <div data-testid="ide-environment-strip" role="region" aria-label={t("ide_threads.environments.label")}
      className="mb-2 flex flex-col gap-1.5 px-1.5 pt-1">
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

      {failed && <span role="alert" className="text-xs text-destructive">{t("computers.load_failed")}</span>}
      {selectedRemote && <HostOverview key={selectedRemote.id} host={selectedRemote} onCreated={onRemoteThreadCreated} />}
    </div>
  );
}

/** Remount per owner so late replies, project choices and tickets stay scoped to one host. */
function HostOverview({ host, onCreated }: {
  host: EnvironmentSummary;
  onCreated?: (result: RemoteThreadResult) => void;
}) {
  const t = useT();
  useLocaleChunk("computers");
  const [overview, setOverview] = useState<EnvironmentOverview | null>(null);
  const [project, setProject] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [link, setLink] = useState("");
  const current = useRef(0);
  const paired = host.transport === "paired";

  useEffect(() => {
    const version = ++current.current;
    setBusy(false);
    setOverview(null);
    setFailed(false);
    setLink("");
    if (!host.enabled) return;
    void fetchEnvironmentOverview(host.id).then((data) => {
      if (version !== current.current || data.env_id !== host.id) return;
      setOverview(data);
      setProject((old) => data.projects.some((p) => p.id === old) ? old : data.projects[0]?.id ?? "");
    }).catch(() => { if (version === current.current) setFailed(true); });
    return () => { current.current++; };
  }, [host]);

  const start = async (openOnly: boolean, sessionId?: string) => {
    if (busy) return;
    const version = current.current;
    setBusy(true);
    setLink("");
    setFailed(false);
    try {
      const result = openOnly ? null : await startRemoteThread(host.id, project, sessionId);
      if (version !== current.current) return;
      if (!paired && result) {
        onCreated?.(result);
        return;
      }
      const url = result ? result.url : (await pairedServersApi.open(host.id)).url;
      if (version !== current.current) return;
      if (!url || new URL(url).origin !== new URL(host.address).origin) throw new Error("Invalid origin");
      if (!await openExternalUrl(url) && version === current.current) setLink(url);
    } catch {
      if (version === current.current) setFailed(true);
    } finally {
      if (version === current.current) setBusy(false);
    }
  };

  const status = !host.enabled ? t("computers.row_switched_off")
    : overview?.error === "pair_again" ? t("computers.pair_again")
    : overview?.error ? t("ide_threads.environments.unreachable")
    : !overview ? t("ide_threads.environments.loading_overview")
    : paired ? fill(t("ide_threads.environments.projects_count"), { count: overview.project_count })
    : t("computers.ssh_project");
  return (
    <div data-testid="remote-env-overview-bar" className="flex flex-col gap-1.5 rounded-lg border border-border/60 px-2 py-2 text-micro">
      <div className="flex items-center justify-between gap-2 text-muted-foreground">
        <span>{status}</span>
        {overview?.latency_ms != null && <span data-testid="remote-env-overview-latency" className="shrink-0 tabular-nums">
          {fill(t("ide_threads.environments.latency"), { ms: overview.latency_ms })}
        </span>}
      </div>
      {overview && overview.projects.length > 0 && <BrandedSelect value={project} disabled={busy}
        className="w-full min-w-0 rounded border border-border bg-background px-1 py-1 text-xs"
        ariaLabel={t("ide_threads.projects")} onValueChange={value => { setProject(value); setLink(""); }}
        options={overview.projects.map(p => ({ value: p.id, label: p.name, hint: p.path }))} />}
      {paired && overview?.threads?.some((row) => row.project_id === project) &&
        <div className="max-h-44 overflow-y-auto">
          {overview.threads.filter((row) => row.project_id === project).map((row) =>
            <button type="button" key={row.id} disabled={busy} onClick={() => void start(false, row.id)}
              className={cn("flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-start text-xs hover:bg-muted", FOCUS_RING)}>
              <ExternalLink aria-hidden className="size-3 shrink-0" />
              <bdi className="truncate">{row.title || row.id}</bdi>
            </button>)}
        </div>}
      {host.enabled && <div className="flex flex-wrap gap-1">
        <button type="button" disabled={busy || !project || !overview || Boolean(overview.error)}
          className={cn("inline-flex items-center gap-1 rounded bg-primary/15 px-2 py-1 hover:bg-primary/25 disabled:opacity-50", FOCUS_RING)}
          data-testid="remote-env-new-thread" onClick={() => void start(false)}>
          <Plus aria-hidden className="h-3 w-3" />{t("ide_threads.environments.new_remote_thread")}
        </button>
        {paired && <button type="button" disabled={busy} data-testid="remote-env-open-ui"
          className={cn("inline-flex items-center gap-1 rounded px-2 py-1 hover:bg-muted", FOCUS_RING)}
          onClick={() => void start(true)}>
          <ExternalLink aria-hidden className="h-3 w-3" />{t("computers.paired_open")}
        </button>}
      </div>}
      {failed && <span role="alert" className="text-destructive">{t("ide_threads.environments.thread_failed")}</span>}
      {link && <a rel="noopener noreferrer" target="_blank" href={link} className="underline">{t("computers.paired_open")}</a>}
    </div>
  );
}
