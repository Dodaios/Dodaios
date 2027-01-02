import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Clock, Cloud, CloudUpload, Laptop, Plus, Server, Shuffle } from "lucide-react";
import { computersApi } from "@/lib/computersApi";
import { useComputerChoiceList } from "@/hooks/useComputers";
import type { AgentChatProvider } from "@/lib/agentChatApi";
import { CLOUD_TARGET, isCloudTarget } from "@/lib/agentCloudApi";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useCloudHandoff } from "./ThreadHandoff";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";

/** `pending_move`'s word for this computer (an empty computer id is this computer too). */
export const MOVE_HERE = "here";

/**
 * Which machine a thread's turns run on: this computer, the active coding
 * agent's subscription cloud (when the runner supports one), or one of the
 * connected SSH computers. While the agent works a pick waits for its answer
 * to end (`pendingMove`), so the step in flight is never cut off.
 */
export function ThreadMachineChip({
  computerId,
  onChange,
  draft,
  locked,
  className,
  provider = null,
  pendingMove = "",
}: {
  /** "" = this computer, "cloud" = provider cloud, else SSH computer id. */
  computerId: string;
  onChange: (computerId: string) => void;
  draft: boolean;
  /** The agent is working: a pick moves the thread once this answer is done. */
  locked: boolean;
  className: string;
  /** Active provider row (supplies runner-gated `cloud` capability). */
  provider?: Pick<AgentChatProvider, "id" | "cloud"> | null;
  /** The move waiting for the running turn: "here", a computer id or a cloud target; "" = none. */
  pendingMove?: string;
}) {
  const t = useT();
  const handoff = useCloudHandoff();
  const openCloud = draft || computerId ? null : handoff;
  const { computers, loaded } = useComputerChoiceList();
  const setActiveSection = useEventStore((state) => state.setActiveSection);
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const usable = computers.filter((computer) => computer.health.status !== "provisioning" && computer.enabled !== false);
  const [automatic, setAutomatic] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const request = useRef(0);
  const pushToast = useEventStore((state) => state.pushToast);
  const canBalance = draft && !locked && usable.length > 0 && Boolean(provider?.id);
  useEffect(() => {
    let alive = true;
    setAutomatic(false);
    setChoosing(false);
    if (canBalance && open) {
      void computersApi.placement().then((settings) => {
        if (alive) setAutomatic(Boolean(settings.enabled));
      }).catch(() => { /* An older host has no automatic placement. */ });
    }
    return () => { alive = false; request.current++; };
  }, [open, canBalance, provider?.id, computerId]);
  const choose = async () => {
    if (!provider || choosing) return;
    const token = ++request.current;
    setChoosing(true);
    try {
      const target = await computersApi.pickPlacement({ provider: provider.id });
      if (token === request.current) pick(target ?? "");
    } catch {
      if (token === request.current) pushToast("error", t("computers.load_failed"));
    } finally {
      if (token === request.current) setChoosing(false);
    }
  };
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

  // The move that waits for this answer; null = none ("" would be this computer).
  const waiting = pendingMove ? (pendingMove === MOVE_HERE ? "" : pendingMove) : null;
  const nameOf = (id: string): string => isCloudTarget(id)
    ? cloud?.label ?? t("ide_threads.machine_cloud")
    : computers.find((computer) => computer.id === id)?.name ?? (id ? id : t("workspace_launcher.run_on.local"));
  const waitingHint = (id: string) => waiting !== null && (waiting === id || (isCloudTarget(id) && isCloudTarget(waiting)))
    ? <span className="inline-flex items-center gap-1"><Clock aria-hidden className="h-3 w-3" />{t("ide_threads.move_waiting_hint")}</span>
    : undefined;

  const pick = (id: string) => {
    request.current++;
    setOpen(false);
    // Picking where the thread is while a move waits takes that move back.
    if (id !== computerId || (waiting !== null && waiting !== id)) onChange(id);
  };

  const buttonLabel = isCloud && cloud
    ? cloud.label
    : current
      ? current.name
      : nameOf(computerId);
  const buttonTitle = waiting !== null
    ? fill(t("ide_threads.move_waiting"), { target: nameOf(waiting) })
    : isCloud && cloud
      ? cloud.label
      : current
        ? fill(t("ide_threads.runs_on_computer"), { computer: current.name })
        : t("ide_threads.runs_on");

  return <>
    <button ref={anchor} type="button" className={className} aria-haspopup="menu" aria-expanded={open}
      data-testid="thread-machine" data-working={locked ? "true" : undefined} onClick={() => setOpen(!open)} title={buttonTitle}>
      {isCloud && cloud
        ? <Cloud aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />
        : computerId
          ? <Server aria-hidden className="h-3.5 w-3.5 shrink-0" />
          : <Laptop aria-hidden className="h-3.5 w-3.5 shrink-0" />}
      <span className="max-w-[160px] truncate">{buttonLabel}</span>
      {waiting !== null && <span className="inline-flex min-w-0 items-center gap-1 text-accent" data-testid="thread-machine-waiting">
        <Clock aria-hidden className="h-3 w-3 shrink-0" />
        <span className="max-w-[120px] truncate">{nameOf(waiting)}</span>
      </span>}
      <ChevronDown aria-hidden className="h-3 w-3 shrink-0" />
    </button>
    <ThreadPopover anchor={anchor} open={open} onClose={() => setOpen(false)} label={t("ide_threads.runs_on")} side="top" width={260}>
      <div role="menu">
        {openCloud && <>
          <ThreadMenuItem icon={<CloudUpload className="h-4 w-4 text-accent" />}
            label={t("ide_threads.transfer.cloud_action")}
            onSelect={() => { setOpen(false); openCloud(anchor.current); }} />
          <ThreadMenuSeparator />
        </>}
        {automatic && <ThreadMenuItem icon={<Shuffle className="h-3.5 w-3.5" />}
          label={t(choosing ? "ide_threads.environments.probing" : "workspace_launcher.run_on.auto")}
          onSelect={() => void choose()} />}
        <ThreadMenuHeading>{t("ide_threads.machine_local")}</ThreadMenuHeading>
        <ThreadMenuItem icon={<Laptop className="h-3.5 w-3.5" />} label={t("workspace_launcher.run_on.local")} selected={!computerId}
          hint={waitingHint("") ?? (!computerId ? <Check className="h-3.5 w-3.5" /> : undefined)} onSelect={() => pick("")} />
        {cloud && <>
          <ThreadMenuHeading>{t(openCloud ? "ide_threads.transfer.future" : "ide_threads.machine_cloud")}</ThreadMenuHeading>
          <ThreadMenuItem
            icon={<Cloud className="h-3.5 w-3.5 text-accent" />}
            label={<span className="truncate">{cloud.label}</span>}
            selected={isCloud}
            hint={waitingHint(CLOUD_TARGET) ?? (isCloud ? <Check className="h-3.5 w-3.5" /> : undefined)}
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
              hint={waitingHint(computer.id) ?? (computer.id === computerId ? <Check className="h-3.5 w-3.5" /> : online ? undefined : t("ide_threads.machine_offline"))}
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
