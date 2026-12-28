import { useEffect, useId, useRef, useState } from "react";
import { ArrowUpRight, ChevronRight, CircleHelp, ClockAlert, Copy, ListChecks, Radar, Terminal, Users, WifiOff, Wrench, X } from "lucide-react";
import { useT } from "@/i18n";
import { effortLabel } from "@/lib/effortLadder";
import { robustCopy } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import type { LiveActivity } from "./liveActivityModel";
import { plural, tr, traceDuration } from "./traceEntries";
import "./LiveActivities.css";

export interface LiveTurnInfo {
  provider?: string;
  model?: string;
  effort?: string;
  tokens?: number;
  costUsd?: number;
  contextPercent?: number;
  permissionMode?: string;
  cwd?: string;
}

type Props = {
  viewKey?: string;
  info?: LiveTurnInfo;
  activities: readonly LiveActivity[];
  onOpenAgent?: (id: string) => void;
  onStop?: (taskId: string) => Promise<boolean>;
};
type StopState = "pending" | "sent" | "error";
const icons = { shell: Terminal, monitor: Radar, agent: Users, task: ListChecks, tool: Wrench };
const kinds = Object.keys(icons) as LiveActivity["kind"][];
/** Ended work the summary still counts. Finished and failed work is only listed inside the open panel. */
const counted = { timeout: ClockAlert, disconnected: WifiOff, cancelled: X, unknown: CircleHelp };
const active = (row: LiveActivity) => !(row.status in counted || row.status === "finished" || row.status === "failed");

function ActivityText({ value, field }: { value: string; field: "command" | "output" | "stderr" }) {
  const t = useT();
  const [limit, setLimit] = useState(4096);
  const [copied, setCopied] = useState<boolean>();
  const tail = useRef(true);
  const block = useRef<HTMLPreElement>(null);
  const clipped = value.length > limit;
  useEffect(() => {
    if (block.current && tail.current && field !== "command") block.current.scrollTop = block.current.scrollHeight;
  }, [value, field]);
  useEffect(() => {
    if (copied === undefined) return;
    const id = window.setTimeout(() => setCopied(undefined), 2200);
    return () => window.clearTimeout(id);
  }, [copied]);
  const label = t(`trace_report.live.${field}`);
  return <div className="min-w-0 rounded-md bg-muted/50 px-2.5 py-1">
    <div className="flex flex-wrap items-center justify-between gap-1 text-muted-foreground">
      <span>{label}</span>
      <button type="button" className="flex min-h-7 items-center gap-1 hover:text-foreground"
        onClick={async () => setCopied(await robustCopy(value))}>
        <Copy size={12} aria-hidden />{t(`trace_report.live.copy_${field}`)}
      </button>
    </div>
    {copied !== undefined && <span role="status">{t(copied ? "trace_report.live.copied" : "trace_report.live.copy_failed")}</span>}
    {clipped && <button type="button" className="min-h-7 underline" onClick={() => {
      tail.current = false;
      setLimit(limit + 8192);
      if (block.current) block.current.scrollTop = 0;
    }}>{t("trace_report.show_more")}</button>}
    <pre ref={block} tabIndex={0} aria-label={label} onScroll={({ currentTarget: el }) => {
      tail.current = el.scrollHeight - el.scrollTop - el.clientHeight < 8;
    }} className="max-h-48 overflow-auto whitespace-pre-wrap pb-1 font-mono text-xs [overflow-wrap:anywhere]">
      {field !== "command" ? value.slice(-limit) : value.slice(0, limit)}
    </pre>
  </div>;
}

function Metadata({ fields, label }: { fields: Record<string, string | number | undefined>; label?: string }) {
  const t = useT();
  const values = Object.entries(fields).filter(([, value]) => value != null && value !== "");
  if (!values.length) return null;
  return <dl aria-label={label} className="flex min-w-0 flex-wrap gap-x-4 gap-y-1 [overflow-wrap:anywhere]">
    {values.map(([key, value]) => <div className="flex min-w-0 flex-wrap gap-x-1.5" key={key}>
      <dt className="text-muted-foreground">{t(`trace_report.live.${key}`)}</dt><dd>{key === "effort" && typeof value === "string" ? effortLabel(value, t) : value}</dd>
    </div>)}
  </dl>;
}

function TurnInfo({ info }: { info: LiveTurnInfo }) {
  const t = useT();
  const locale = t("trace_report.locale");
  const { costUsd, contextPercent, tokens, ...other } = info;
  return <Metadata label={t("trace_report.live.turn_info")} fields={{
    ...other,
    tokens: tokens?.toLocaleString(locale),
    contextPercent: contextPercent === undefined ? undefined : (contextPercent / 100).toLocaleString(locale, { style: "percent", maximumFractionDigits: 2 }),
    costUsd: costUsd?.toLocaleString(locale, { style: "currency", currency: "USD", maximumFractionDigits: 6 }),
  }} />;
}

function Details({ row, onOpenAgent }: { row: LiveActivity; onOpenAgent: Props["onOpenAgent"] }) {
  const t = useT();
  const { output, stderr } = row;
  const time = (ms?: number) => ms ? new Date(ms).toLocaleString(t("trace_report.locale")) : undefined;
  const meta = {
    parent: row.parent, provider: row.provider, model: row.model, effort: row.effort, tokens: row.tokens,
    cwd: row.cwd, pid: row.pid, started: time(row.sinceMs), last: time(row.lastMs), ended: time(row.endedMs), exit: row.exitCode,
  };
  return <div className="grid min-w-0 gap-2 pb-3 pl-5 [overflow-wrap:anywhere]">
    {row.detail && row.detail !== row.text && row.detail !== row.waitingFor && <p>{row.detail}</p>}
    <Metadata fields={meta} />
    {row.command && <ActivityText value={row.command} field="command" />}
    {row.truncated && <p className="text-muted-foreground">{t("trace_report.live.truncated")}</p>}
    {output && <ActivityText value={output} field="output" />}
    {stderr && <ActivityText value={stderr} field="stderr" />}
    {row.agentId && onOpenAgent && <button type="button" className="flex min-h-8 items-center gap-1 justify-self-start hover:underline"
      onClick={() => onOpenAgent(row.agentId!)}>{t("trace_report.live.open_agent")}<ArrowUpRight size={14} aria-hidden /></button>}
  </div>;
}

function StopButton({ state, request }: { state?: StopState; request: () => void }) {
  const t = useT();
  const [confirm, setConfirm] = useState(false);
  if (state === "pending" || state === "sent") return <p role="status" className="pb-2 pl-5 text-muted-foreground">
    {t(`trace_report.live.stop_${state}`)}
  </p>;
  return <div className="flex flex-wrap items-center gap-2 pb-2 pl-5 [overflow-wrap:anywhere]">
    {state === "error" && !confirm && <p role="alert" className="text-destructive">{t("trace_report.live.stop_error")}</p>}
    {confirm && <span>{t("trace_report.live.stop_question")}</span>}
    <button type="button" className="min-h-8 rounded-md border border-border px-2 hover:bg-muted"
      onClick={() => setConfirm(!confirm)}>
      {t(confirm ? "trace_report.live.keep_running" : "trace_report.live.stop")}
    </button>
    {confirm && <button type="button" className="min-h-8 rounded-md border border-destructive/50 px-2 text-destructive hover:bg-destructive/10"
      onClick={() => { setConfirm(false); request(); }}>{t("trace_report.live.stop_confirm")}</button>}
  </div>;
}

function groupByAgent(rows: readonly LiveActivity[], main: string) {
  const groups = new Map<string, { label: string; rows: LiveActivity[] }>();
  for (const row of rows) {
    const key = row.parentId ? "id:" + row.parentId : row.parent ? "name:" + row.parent : "root";
    const group = groups.get(key) ?? { label: row.parent || main, rows: [] };
    group.rows.push(row);
    groups.set(key, group);
  }
  return groups;
}

// Keep only disclosure choices across timeline unmounts. Requests and confirmations
// belong to the mounted view and must never carry over to another conversation.
const views = new Map<string, { byAgent: boolean; open: boolean; expanded: Set<string> }>();

export function LiveActivities({ activities, info, onOpenAgent, onStop, viewKey }: Props) {
  const t = useT();
  const panelId = useId();
  const previous = viewKey ? views.get(viewKey) : undefined;
  const [byAgent, setByAgent] = useState(previous?.byAgent ?? false);
  const [open, setOpen] = useState(previous?.open ?? false);
  const [expanded, setExpanded] = useState<Set<string>>(() => previous?.expanded ?? new Set());
  useEffect(() => {
    if (!viewKey) return;
    views.delete(viewKey);
    if (!open && !byAgent && !expanded.size) return;
    views.set(viewKey, { byAgent, open, expanded });
    if (views.size > 100) views.delete(views.keys().next().value!);
  }, [viewKey, byAgent, open, expanded]);
  const [stops, setStops] = useState<ReadonlyMap<string, StopState>>(() => new Map());
  async function requestStop(id: string) {
    if (!onStop || stops.get(id) === "pending" || stops.get(id) === "sent") return;
    setStops(previous => new Map(previous).set(id, "pending"));
    try {
      const sent = await onStop(id);
      setStops(previous => new Map(previous).set(id, sent ? "sent" : "error"));
    } catch {
      setStops(previous => new Map(previous).set(id, "error"));
    }
  }
  const [now, setNow] = useState(Date.now);
  const live = activities.filter(active);
  const ticking = open && live.some(row => row.sinceMs > 0 && !row.endedMs);
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);
  if (!activities.length) return null;
  const groups = kinds.map(kind => ({ kind, rows: live.filter(row => row.kind === kind) })).filter(g => g.rows.length);
  const history = activities.filter(row => !active(row));
  const summarized = live.length > 0 || history.some(row => row.status in counted);
  // An open panel stays until the reader closes it, even when its last activity ends.
  if (!summarized && !open) return null;
  const nested = activities.some(row => row.parent);
  const agents = open && nested && byAgent
    ? groupByAgent(activities, t("trace_report.live.main_agent")) : null;
  const count = (kind: LiveActivity["kind"], n: number) =>
    tr(t, `live.${kind}_${plural(t("trace_report.locale"), n)}`, { count: n });
  const toggle = (id: string) => setExpanded(previous => {
    const next = new Set(previous);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  function renderRow(row: LiveActivity) {
    const show = expanded.has(row.id);
    const end = row.endedMs ?? (active(row) ? now : undefined);
    const progress = row.progress;
    const Icon = icons[row.kind];
    const stopId = row.stopId;
    return <li key={row.id} data-status={row.status}>
      <button type="button" className="activity-toggle" aria-expanded={show} data-activity-id={row.id} onClick={() => toggle(row.id)}>
        <Icon size={14} aria-hidden className="shrink-0 text-muted-foreground" />
        <span className={cn("min-w-0 flex-1 text-left", show ? "[overflow-wrap:anywhere]" : "truncate")}>{row.text}</span>
        <span className="activity-status">{t(`trace_report.live.${row.status}`)}</span>
        {row.sinceMs > 0 && end !== undefined && end >= row.sinceMs &&
          <span className="shrink-0 tabular-nums text-muted-foreground">{traceDuration(end - row.sinceMs)}</span>}
        <ChevronRight size={13} aria-hidden className={cn("shrink-0", show && "rotate-90")} />
      </button>
      {row.waitingFor && <p className="pb-1 pl-5 text-muted-foreground [overflow-wrap:anywhere]">
        {t("trace_report.live.waiting_for")} {row.waitingFor}
      </p>}
      {progress !== undefined && progress >= 0 && progress <= 100 &&
        <div className="flex items-center gap-2 pl-5 text-muted-foreground">
          <progress aria-label={row.text} className="h-1 min-w-0 flex-1 accent-accent" value={progress} max={100} />{progress}%
        </div>}
      {show && <Details row={row} onOpenAgent={onOpenAgent} />}
      {show && active(row) && onStop && stopId && <StopButton key={stopId} state={stops.get(stopId)} request={() => void requestStop(stopId)} />}
    </li>;
  }
  return <div className="live-activities my-1 min-w-0 max-w-full rounded-lg border border-border text-xs text-foreground" data-testid="live-activities">
    <button type="button" className="activity-toggle flex-wrap text-muted-foreground" aria-expanded={open} aria-controls={open ? panelId : undefined} onClick={() => setOpen(!open)}>
      {groups.map(({ kind, rows }) => {
        const Icon = icons[kind];
        return <span key={kind} className="inline-flex items-center gap-1 font-medium text-foreground">
          <Icon size={14} className="text-accent" aria-hidden />{count(kind, rows.length)}
        </span>;
      })}
      {(Object.keys(counted) as (keyof typeof counted)[]).map(status => {
        const n = history.filter(row => row.status === status).length;
        const Icon = counted[status];
        return n > 0 && <span key={status} data-status={status} className="inline-flex items-center gap-1">
          <Icon size={13} aria-hidden />{n} {t(`trace_report.live.${status}`)}
        </span>;
      })}
      {!summarized && t("trace_report.live.history")}
      <ChevronRight size={14} aria-hidden className={cn("ml-auto shrink-0", open && "rotate-90")} />
    </button>
    {open && <div id={panelId} className="activity-groups">
      {(info || nested) && <div className="activity-info">
        {info && <TurnInfo info={info} />}
        {nested && <button type="button" className="inline-flex min-h-8 items-center gap-1 rounded-md border border-border px-2 aria-pressed:bg-muted"
          aria-pressed={byAgent} onClick={() => setByAgent(!byAgent)}>
          <Users size={13} aria-hidden />{t("trace_report.live.group_agents")}
        </button>}
      </div>}
      {agents ? Array.from(agents, ([id, group]) => <div key={id}>
        <p className="px-2.5 py-1 font-medium [overflow-wrap:anywhere]">{group.label}</p>
        <ul aria-label={group.label}>{group.rows.map(renderRow)}</ul>
      </div>) : <>
        {groups.map(({ kind, rows }) => <ul key={kind} aria-label={count(kind, rows.length)}>{rows.map(renderRow)}</ul>)}
        {history.length > 0 && <ul aria-label={t("trace_report.live.history")}>{history.map(renderRow)}</ul>}
      </>}
    </div>}
  </div>;
}
