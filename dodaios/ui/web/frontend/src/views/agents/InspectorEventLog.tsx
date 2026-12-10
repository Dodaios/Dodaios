import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Copy, Check } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { BrandedSelect, type BrandedSelectOption } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import type { AgentEvent, AgentVersionRecord } from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import { computeLineDiff, formatClockTime, tr } from "./agentsFormat";

export interface VersionDiffViewerProps {
  baseVersion: AgentVersionRecord | null;
  targetVersion: AgentVersionRecord;
}

export function VersionDiffViewer({ baseVersion, targetVersion }: VersionDiffViewerProps) {
  const t = useT();
  const diffLines = useMemo(() => {
    const before = baseVersion?.instructions ?? "";
    const after = targetVersion.instructions ?? "";
    return computeLineDiff(before, after);
  }, [baseVersion, targetVersion]);

  const hasChanges = diffLines.some((line) => line.kind !== "context");

  return (
    <div data-testid="inspector-version-diff" className="space-y-2">
      <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground-secondary">
          {tr(t, "agents.inspector.diff_heading", "Instruction diff")}
        </span>
        <span className="font-mono tabular-nums">
          {baseVersion ? `v${baseVersion.version} → v${targetVersion.version}` : `v${targetVersion.version}`}
        </span>
      </div>

      {!hasChanges && baseVersion ? (
        <p className="rounded-md border border-border bg-secondary px-3 py-2 text-xs text-muted-foreground">
          {tr(t, "agents.inspector.diff_unchanged", "No instruction changes between these versions.")}
        </p>
      ) : (
        <pre
          className="max-h-56 overflow-auto rounded-md border border-border bg-surface-raised p-2 font-mono text-xs"
          style={{ fontVariantLigatures: "none" }}
        >
          {diffLines.map((line, idx) => (
            <div
              key={`${idx}-${line.kind}`}
              className={cn(
                "flex gap-2 px-1.5",
                line.kind === "add" && "diff-line-add",
                line.kind === "del" && "diff-line-del",
                line.kind === "context" && "text-foreground-secondary",
              )}
            >
              <span aria-hidden="true" className="w-3 shrink-0 select-none opacity-70">
                {line.kind === "add" ? "+" : line.kind === "del" ? "-" : " "}
              </span>
              <span className="whitespace-pre-wrap break-words">{line.text || " "}</span>
            </div>
          ))}
        </pre>
      )}
    </div>
  );
}

export interface InspectorEventLogProps {
  events: readonly AgentEvent[];
}

export function InspectorEventLog({ events }: InspectorEventLogProps) {
  const t = useT();
  const [kindFilter, setKindFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [expandedSeqs, setExpandedSeqs] = useState<Record<number, boolean>>({});
  const [copiedSeq, setCopiedSeq] = useState<number | null>(null);

  const kindOptions = useMemo<BrandedSelectOption[]>(() => {
    const kinds = Array.from(new Set(events.map((ev) => ev.kind))).sort();
    return [
      { value: "all", label: "All event kinds" },
      ...kinds.map((kind) => ({ value: kind, label: kind })),
    ];
  }, [events]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...events]
      .sort((a, b) => a.seq - b.seq)
      .filter((ev) => (kindFilter === "all" ? true : ev.kind === kindFilter))
      .filter((ev) => {
        if (!q) return true;
        return (
          ev.kind.toLowerCase().includes(q) ||
          String(ev.seq).includes(q) ||
          JSON.stringify(ev.payload).toLowerCase().includes(q)
        );
      });
  }, [events, kindFilter, query]);

  const copyPayload = async (ev: AgentEvent) => {
    try {
      await navigator.clipboard?.writeText(JSON.stringify(ev, null, 2));
      setCopiedSeq(ev.seq);
      window.setTimeout(() => setCopiedSeq((prev) => (prev === ev.seq ? null : prev)), 1200);
    } catch {
      /* ignore clipboard unavailability in headless environments */
    }
  };

  return (
    <div data-testid="inspector-event-log" className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="w-56">
          <BrandedSelect
            value={kindFilter}
            options={kindOptions}
            onValueChange={setKindFilter}
            ariaLabel="Filter event kind"
          />
        </div>
        <div className="min-w-[200px] flex-1">
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter by seq, kind, or payload text..."
            aria-label="Filter event log"
          />
        </div>
        <span className="text-xs text-muted-foreground tabular-nums">
          {filtered.length} / {events.length}
        </span>
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-lg border border-border bg-card p-block text-sm text-muted-foreground shadow-rim">
          {tr(t, "agents.inspector.events_empty", "No events recorded for this session.")}
        </div>
      ) : (
        <div className="space-y-2">
          {filtered.map((ev) => {
            const expanded = Boolean(expandedSeqs[ev.seq]);
            return (
              <div
                key={`${ev.session_id}-${ev.seq}`}
                data-testid={`event-log-row-${ev.seq}`}
                className="rounded-lg border border-border bg-card shadow-rim"
              >
                <div className="flex items-center justify-between gap-2 px-3 py-2">
                  <button
                    type="button"
                    onClick={() =>
                      setExpandedSeqs((prev) => ({ ...prev, [ev.seq]: !prev[ev.seq] }))
                    }
                    aria-expanded={expanded}
                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left text-xs"
                  >
                    {expanded ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <span className="font-mono font-medium text-foreground-strong tabular-nums">
                      {fill(tr(t, "agents.inspector.event_seq", "seq #{seq}"), { seq: ev.seq })}
                    </span>
                    <Badge
                      variant={
                        ev.kind === "session_error"
                          ? "destructive"
                          : ev.kind === "approval_requested"
                            ? "warning"
                            : "default"
                      }
                    >
                      {ev.kind}
                    </Badge>
                    <span className="truncate font-mono text-muted-foreground">
                      {ev.session_id}
                    </span>
                  </button>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {formatClockTime(ev.created_at)}
                    </span>
                    <button
                      type="button"
                      onClick={() => void copyPayload(ev)}
                      aria-label={`Copy event ${ev.seq}`}
                      className="rounded-control p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
                    >
                      {copiedSeq === ev.seq ? (
                        <Check className="h-3.5 w-3.5 text-success" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                </div>
                {expanded && (
                  <pre
                    className="max-h-64 overflow-auto border-t border-border bg-surface-raised p-3 font-mono text-xs text-foreground"
                    style={{ fontVariantLigatures: "none" }}
                  >
                    {JSON.stringify(ev.payload, null, 2)}
                  </pre>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
