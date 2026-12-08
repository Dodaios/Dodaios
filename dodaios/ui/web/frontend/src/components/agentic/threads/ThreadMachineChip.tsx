import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Cloud, Laptop, Plus, Server } from "lucide-react";
import { useComputerChoiceList } from "@/hooks/useComputers";
import type { AgentChatProvider } from "@/lib/agentChatApi";
import { CLOUD_TARGET, isCloudTarget } from "@/lib/agentCloudApi";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";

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
}: {
  /** "" = this computer, "cloud" = provider cloud, else SSH computer id. */
  computerId: string;
  onChange: (computerId: string) => void;
  draft: boolean;
  /** The agent is working: its turn cannot move to another machine. */
  locked: boolean;
  className: string;
  /** Active provider row (supplies runner-gated `cloud` capability). */
  provider?: Pick<AgentChatProvider, "id" | "cloud"> | null;
}) {
  const t = useT();
  const { computers, loaded } = useComputerChoiceList();
  const setActiveSection = useEventStore((state) => state.setActiveSection);
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const usable = computers.filter((computer) => computer.health.status !== "provisioning" && computer.enabled !== false);
  const cloud = provider?.cloud ?? null;
  const isCloud = isCloudTarget(computerId);
  const current = isCloud ? undefined : computers.find((computer) => computer.id === computerId);

  // A remembered SSH computer that was removed since falls back to this computer.
  const missingComputer =
    draft && loaded && computerId !== "" && !isCloud && !usable.some((computer) => computer.id === computerId);
  useEffect(() => { if (missingComputer) onChange(""); }, [missingComputer, onChange]);

  // Switching to a provider without a cloud mode falls back cleanly to local.
  const unsupportedCloud = isCloud && provider !== null && !cloud;
  useEffect(() => { if (unsupportedCloud) onChange(""); }, [unsupportedCloud, onChange]);

  const pick = (id: string) => {
    setOpen(false);
    if (id !== computerId) onChange(id);
  };

  const buttonLabel = isCloud && cloud
    ? cloud.label
    : current
      ? current.name
      : t("workspace_launcher.run_on.local");
  const buttonTitle = isCloud && cloud
    ? cloud.label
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
    <ThreadPopover anchor={anchor} open={open} onClose={() => setOpen(false)} label={t("ide_threads.runs_on")} side="top" width={260}>
      <div role="menu">
        <ThreadMenuHeading>{t("ide_threads.machine_local")}</ThreadMenuHeading>
        <ThreadMenuItem icon={<Laptop className="h-3.5 w-3.5" />} label={t("workspace_launcher.run_on.local")} selected={!isCloud && !current}
          hint={!isCloud && !current ? <Check className="h-3.5 w-3.5" /> : undefined} onSelect={() => pick("")} />
        {cloud && <>
          <ThreadMenuHeading>{t("ide_threads.machine_cloud")}</ThreadMenuHeading>
          <ThreadMenuItem
            icon={<Cloud className="h-3.5 w-3.5 text-accent" />}
            label={<span className="truncate">{cloud.label}</span>}
            selected={isCloud}
            hint={isCloud ? <Check className="h-3.5 w-3.5" /> : undefined}
            onSelect={() => pick(CLOUD_TARGET)}
          />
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
