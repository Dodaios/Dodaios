import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, ChevronRight, CircleAlert, CircleHelp, Copy, ListChecks, Radar, Terminal, Users, Wrench, X } from "lucide-react";
import { useT } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import type { LiveActivity } from "./liveActivityModel";
import { plural, tr, traceDuration } from "./traceEntries";
import "./LiveActivities.css";

type Props = {
  activities: readonly LiveActivity[];
  onOpenAgent?: (id: string) => void;
  onStop?: (taskId: string) => Promise<boolean>;
};
type StopState = "pending" | "sent" | "error";
const icons = { shell: Terminal, monitor: Radar, agent: Users, task: ListChecks, tool: Wrench };
const kinds = Object.keys(icons) as LiveActivity["kind"][];
const settled = { failed: CircleAlert, cancelled: X, unknown: CircleHelp, finished: Check };
const active = (row: LiveActivity) => row.status === "running" || row.status === "waiting";

function ActivityText({ value, field }: { value: string; field: "command" | "output" }) {
  const t = useT();
  const [limit, setLimit] = useState(4096);
  const [copied, setCopied] = useState<boolean>();
  const tail = useRef(true);
  const block = useRef<HTMLPreElement>(null);
  const clipped = value.length > limit;
  useEffect(() => {
    if (block.current && tail.current && field === "output") block.current.scrollTop = block.current.scrollHeight;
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
      {field === "output" ? value.slice(-limit) : value.slice(0, limit)}
    </pre>
  </div>;
}

function Details({ row, onOpenAgent }: { row: LiveActivity; onOpenAgent: Props["onOpenAgent"] }) {
  const t = useT();
  const time = (ms?: number) => ms ? new Date(ms).toLocaleString(t("trace_report.locale")) : undefined;
  const meta = {
    parent: row.parent, provider: row.provider, model: row.model, effort: row.effort, tokens: row.tokens,
    cwd: row.cwd, pid: row.pid, started: time(row.sinceMs), last: time(row.lastMs), ended: time(row.endedMs), exit: row.exitCode,
  };
  return <div className="grid min-w-0 gap-2 pb-3 pl-5 [overflow-wrap:anywhere]">
    {row.detail && row.detail !== row.text && <p>{row.detail}</p>}
    <dl className="flex flex-wrap gap-x-4 gap-y-1">
      {Object.entries(meta).map(([key, value]) => value != null && value !== "" &&
        <div className="flex min-w-0 flex-wrap gap-x-1.5" key={key}>
          <dt className="text-muted-foreground">{t(`trace_report.live.${key}`)}</dt><dd>{value}</dd>
        </div>)}
    </dl>
    {row.command && <ActivityText value={row.command} field="command" />}
    {row.output && <ActivityText value={row.output} field="output" />}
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

export function LiveActivities({ activities, onOpenAgent, onStop }: Props) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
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
  const ticking = open && live.some(row => row.sinceMs > 0);
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);
  if (!activities.length) return null;
  const groups = kinds.map(kind => ({ kind, rows: live.filter(row => row.kind === kind) })).filter(g => g.rows.length);
  const history = activities.filter(row => !active(row));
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
      {progress !== undefined && progress >= 0 && progress <= 100 &&
        <div className="flex items-center gap-2 pl-5 text-muted-foreground">
          <progress aria-label={row.text} className="h-1 min-w-0 flex-1 accent-accent" value={progress} max={100} />{progress}%
        </div>}
      {show && <Details row={row} onOpenAgent={onOpenAgent} />}
      {show && active(row) && onStop && stopId && <StopButton key={stopId} state={stops.get(stopId)} request={() => void requestStop(stopId)} />}
    </li>;
  }
  return <div className="live-activities my-1 min-w-0 max-w-full rounded-lg border border-border text-xs text-foreground" data-testid="live-activities">
    <button type="button" className="activity-toggle flex-wrap text-muted-foreground" aria-expanded={open} onClick={() => setOpen(!open)}>
      {groups.map(({ kind, rows }) => {
        const Icon = icons[kind];
        return <span key={kind} className="inline-flex items-center gap-1 font-medium text-foreground">
          <Icon size={14} className="text-accent" aria-hidden />{count(kind, rows.length)}
        </span>;
      })}
      {(Object.keys(settled) as (keyof typeof settled)[]).map(status => {
        const n = history.filter(row => row.status === status).length;
        const Icon = settled[status];
        return n > 0 && <span key={status} data-status={status} className="inline-flex items-center gap-1">
          <Icon size={13} aria-hidden />{n} {t(`trace_report.live.${status}`)}
        </span>;
      })}
      <ChevronRight size={14} aria-hidden className={cn("ml-auto shrink-0", open && "rotate-90")} />
    </button>
    {open && <div className="activity-groups">
      {groups.map(({ kind, rows }) => <ul key={kind} aria-label={count(kind, rows.length)}>{rows.map(renderRow)}</ul>)}
      {history.length > 0 && <ul aria-label={t("trace_report.live.history")}>{history.map(renderRow)}</ul>}
    </div>}
  </div>;
}
