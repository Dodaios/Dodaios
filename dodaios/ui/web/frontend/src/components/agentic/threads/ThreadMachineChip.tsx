import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Cloud, ExternalLink, Laptop, Loader2, Plus, Server } from "lucide-react";
import { useComputerChoiceList } from "@/hooks/useComputers";
import type { AgentChatProvider } from "@/lib/agentChatApi";
import {
  cloudEnvOf,
  fetchCloudEnvironments,
  isCloudTarget,
  makeCloudTarget,
  type CloudEnvironmentOption,
} from "@/lib/agentCloudApi";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";

const CLOUD_ENV_PREFIX = "jarvis.agenticIde.cloudEnv.";

function envStorageKey(providerId: string, projectKey: string): string {
  return `${CLOUD_ENV_PREFIX}${providerId}.${projectKey || "default"}`;
}

function readStoredCloudEnv(providerId: string, projectKey: string): string {
  if (!providerId) return "";
  try {
    return localStorage.getItem(envStorageKey(providerId, projectKey)) || "";
  } catch {
    return "";
  }
}

function saveStoredCloudEnv(providerId: string, projectKey: string, env: string): void {
  if (!providerId) return;
  try {
    const key = envStorageKey(providerId, projectKey);
    if (env.trim()) localStorage.setItem(key, env.trim());
    else localStorage.removeItem(key);
  } catch {
    /* Storage may be blocked in restricted contexts; convenience only. */
  }
}

/**
 * Which machine a thread's turns run on: this computer, the active coding
 * agent's subscription cloud (when the runner supports one), or one of the
 * connected SSH computers.
 */
export function ThreadMachineChip({
  computerId,
  onChange,
  draft,
  locked,
  className,
  provider = null,
  projectKey = "",
  folder = "",
}: {
  /** "" = this computer, "cloud" / "cloud:<env>" = provider cloud, else computer id. */
  computerId: string;
  onChange: (computerId: string) => void;
  draft: boolean;
  /** The agent is working: its turn cannot move to another machine. */
  locked: boolean;
  className: string;
  /** Active provider row (supplies runner-gated `cloud` capability). */
  provider?: Pick<AgentChatProvider, "id" | "cloud"> | null;
  /** Project identifier used to remember per-project cloud environment IDs. */
  projectKey?: string;
  /** Active folder path for cloud environment discovery. */
  folder?: string;
}) {
  const t = useT();
  const { computers, loaded } = useComputerChoiceList();
  const setActiveSection = useEventStore((state) => state.setActiveSection);
  const [open, setOpen] = useState(false);
  const [envDraft, setEnvDraft] = useState("");
  const [envs, setEnvs] = useState<CloudEnvironmentOption[]>([]);
  const [envsLoading, setEnvsLoading] = useState(false);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const usable = computers.filter((computer) => computer.health.status !== "provisioning" && computer.enabled !== false);
  const cloud = provider?.cloud ?? null;
  const isCloud = isCloudTarget(computerId);
  const activeCloudEnv = cloudEnvOf(computerId);
  const current = isCloud ? undefined : computers.find((computer) => computer.id === computerId);

  // Sync the inline environment input when the selected target or project changes.
  useEffect(() => {
    const remembered = provider ? readStoredCloudEnv(provider.id, projectKey) : "";
    setEnvDraft(activeCloudEnv || remembered);
  }, [activeCloudEnv, provider?.id, projectKey]);

  // A remembered SSH computer that was removed since falls back to this computer.
  const missingComputer =
    draft && loaded && computerId !== "" && !isCloud && !usable.some((computer) => computer.id === computerId);
  useEffect(() => { if (missingComputer) onChange(""); }, [missingComputer, onChange]);

  // Switching a draft to a provider without a cloud mode falls back cleanly to local.
  const unsupportedCloud = draft && isCloud && provider !== null && !cloud;
  useEffect(() => { if (unsupportedCloud) onChange(""); }, [unsupportedCloud, onChange]);

  // Lazily discover cloud environments (e.g. Codex Cloud) when the menu opens.
  useEffect(() => {
    if (!open || !provider || !cloud?.requires_env) return;
    let alive = true;
    setEnvsLoading(true);
    void fetchCloudEnvironments(provider.id, folder || undefined)
      .then((res) => { if (alive) setEnvs(res.environments ?? []); })
      .catch(() => { if (alive) setEnvs([]); })
      .finally(() => { if (alive) setEnvsLoading(false); });
    return () => { alive = false; };
  }, [open, provider?.id, cloud?.requires_env, folder]);

  const pick = (id: string) => {
    setOpen(false);
    if (id !== computerId) onChange(id);
  };

  const pickCloud = (explicitEnv?: string) => {
    const providerId = provider?.id ?? "";
    const chosenEnv = explicitEnv !== undefined
      ? explicitEnv.trim()
      : (activeCloudEnv || readStoredCloudEnv(providerId, projectKey)).trim();
    if (providerId && chosenEnv) saveStoredCloudEnv(providerId, projectKey, chosenEnv);
    const next = makeCloudTarget(chosenEnv);
    if (next !== computerId) onChange(next);
    // Keep the menu open when an environment ID is still required so the user can enter/pick one.
    if (!cloud?.requires_env || chosenEnv) setOpen(false);
  };

  const applyEnvInput = () => {
    const cleaned = envDraft.trim();
    if (provider?.id) saveStoredCloudEnv(provider.id, projectKey, cleaned);
    const next = makeCloudTarget(cleaned);
    if (next !== computerId) onChange(next);
    if (cleaned) setOpen(false);
  };

  const buttonLabel = isCloud && cloud
    ? cloud.label
    : current
      ? current.name
      : t("workspace_launcher.run_on.local");
  const buttonTitle = isCloud && cloud
    ? (activeCloudEnv ? `${cloud.label} (${activeCloudEnv})` : cloud.label)
    : current
      ? fill(t("ide_threads.runs_on_computer"), { computer: current.name })
      : t("ide_threads.runs_on");

  return <>
    <button ref={anchor} type="button" className={className} disabled={locked} aria-haspopup="menu" aria-expanded={open}
      data-testid="thread-machine" onClick={() => setOpen(!open)} title={buttonTitle}>
      {isCloud && cloud
        ? <Cloud aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />
        : current
          ? <Server aria-hidden className="h-3.5 w-3.5 shrink-0" />
          : <Laptop aria-hidden className="h-3.5 w-3.5 shrink-0" />}
      <span className="max-w-[160px] truncate">{buttonLabel}</span>
      <ChevronDown aria-hidden className="h-3 w-3 shrink-0" />
    </button>
    <ThreadPopover anchor={anchor} open={open} onClose={() => setOpen(false)} label={t("ide_threads.runs_on")} side="top" width={300}>
      <div role="menu">
        <ThreadMenuHeading>{t("ide_threads.machine_local")}</ThreadMenuHeading>
        <ThreadMenuItem icon={<Laptop className="h-3.5 w-3.5" />} label={t("workspace_launcher.run_on.local")} selected={!isCloud && !current}
          hint={!isCloud && !current ? <Check className="h-3.5 w-3.5" /> : undefined} onSelect={() => pick("")} />
        {cloud && <>
          <ThreadMenuHeading>{t("ide_threads.machine_cloud")}</ThreadMenuHeading>
          <ThreadMenuItem
            icon={<Cloud className="h-3.5 w-3.5 text-accent" />}
            label={<span className="flex min-w-0 items-center gap-1.5">
              <span className="truncate">{cloud.label}</span>
            </span>}
            selected={isCloud}
            hint={isCloud
              ? <Check className="h-3.5 w-3.5" />
              : <span className="text-[11px] text-muted-foreground">
                  {cloud.mode === "stream" ? t("ide_threads.cloud_live") : t("ide_threads.cloud_async")}
                </span>}
            onSelect={() => pickCloud()}
          />
          {(cloud.requires_env || (isCloud && cloud.supports_env)) && (
            <div className="mx-1.5 mb-1.5 mt-1 rounded-lg border border-border bg-secondary/40 p-2" data-testid="thread-cloud-env-panel">
              <div className="mb-1 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                <span>
                  {cloud.requires_env ? t("ide_threads.cloud_env_label") : t("ide_threads.cloud_env_optional")}
                </span>
                {cloud.portal_url && (
                  <a href={cloud.portal_url} target="_blank" rel="noreferrer"
                    className="inline-flex items-center gap-0.5 text-accent hover:underline"
                    onClick={(event) => event.stopPropagation()}>
                    <span>{t("ide_threads.cloud_open_portal")}</span>
                    <ExternalLink className="h-2.5 w-2.5" aria-hidden />
                  </a>
                )}
              </div>
              {envsLoading && (
                <div className="mb-1.5 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                  <span>{t("ide_threads.cloud_env_loading")}</span>
                </div>
              )}
              {envs.length > 0 && (
                <div className="mb-1.5 flex flex-wrap gap-1" data-testid="thread-cloud-env-suggestions">
                  {envs.map((entry) => {
                    const picked = isCloud && activeCloudEnv === entry.id;
                    return (
                      <button key={entry.id} type="button"
                        onClick={() => { setEnvDraft(entry.id); pickCloud(entry.id); }}
                        className={cn(
                          "inline-flex max-w-full items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] transition-colors",
                          picked
                            ? "border-accent bg-accent/15 text-foreground"
                            : "border-border bg-background/70 text-muted-foreground hover:text-foreground",
                        )}
                        title={entry.detail ? `${entry.id} · ${entry.detail}` : entry.id}>
                        <span className="truncate font-mono">{entry.label}</span>
                      </button>
                    );
                  })}
                </div>
              )}
              <div className="flex items-center gap-1">
                <input
                  type="text"
                  value={envDraft}
                  onChange={(event) => setEnvDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      applyEnvInput();
                    }
                  }}
                  placeholder={t("ide_threads.cloud_env_placeholder")}
                  aria-label={t("ide_threads.cloud_env_label")}
                  data-testid="thread-cloud-env-input"
                  className="h-6 min-w-0 flex-1 rounded-md border border-border bg-background px-2 font-mono text-[11px] text-foreground placeholder:text-muted-foreground/70 focus:border-accent focus:outline-none"
                />
                <button type="button" onClick={applyEnvInput}
                  data-testid="thread-cloud-env-apply"
                  className="h-6 shrink-0 rounded-md bg-accent/15 px-2 text-[11px] font-medium text-accent hover:bg-accent/25">
                  {t("ide_threads.cloud_env_use")}
                </button>
              </div>
            </div>
          )}
        </>}
        {usable.length > 0 && <>
          <ThreadMenuHeading>{t("ide_threads.machine_computers")}</ThreadMenuHeading>
          {usable.map((computer) => {
            const online = computer.health.status === "online";
            return <ThreadMenuItem key={computer.id} icon={<Server className="h-3.5 w-3.5" />} selected={computer.id === computerId}
              label={<span className="flex min-w-0 items-center gap-2">
                <span className="truncate">{computer.name}</span>
                <span aria-hidden className={cn("h-1.5 w-1.5 shrink-0 rounded-full", online ? "bg-accent" : "bg-foreground-faint")} />
              </span>}
              hint={computer.id === computerId ? <Check className="h-3.5 w-3.5" /> : online ? undefined : t("ide_threads.machine_offline")}
              onSelect={() => pick(computer.id)} />;
          })}
        </>}
        <ThreadMenuSeparator />
        <ThreadMenuItem icon={<Plus className="h-3.5 w-3.5" />} label={t("ide_threads.connect_computer")}
          onSelect={() => { setOpen(false); setActiveSection("computers"); }} />
      </div>
    </ThreadPopover>
  </>;
}
