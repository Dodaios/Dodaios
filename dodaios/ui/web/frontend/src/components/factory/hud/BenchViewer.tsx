import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Box, FileCode2, Image as ImageIcon, Play, X } from "lucide-react";

import type { DiffLine } from "@/components/agentchat/toolDiff";
import { AgentMark } from "@/components/agentic/AgentMark";
import { useFramedPageLinks } from "@/hooks/useFramedPageLinks";
import { cn } from "@/lib/utils";

import { clock, fetchOrderFile, revisionDiff, verdictOf, type FactoryOrder, type OrderArtifact, type OrderFile, type OrderRevision } from "../data/orders";
import type { Say } from "../say";

/**
 * The bench's viewer: the real result of the order whose piece stands at the
 * bench. A changed file is shown with its recorded lines and as it is on disk
 * now; a produced picture is the picture; a produced model can be turned; a
 * page the order wrote runs in the app's sealed frame, after a click.
 */

const ModelViewer = lazy(() => import("./ModelViewer"));

type Entry =
  | { kind: "change"; id: string; revision: OrderRevision }
  | { kind: "artifact"; id: string; artifact: OrderArtifact };

function entriesOf(order: FactoryOrder): Entry[] {
  const artifacts: Entry[] = order.artifacts.map((artifact) => ({ kind: "artifact", id: `a:${artifact.id}`, artifact }));
  const changes: Entry[] = order.changed.map((revision) => ({ kind: "change", id: `c:${revision.id}`, revision }));
  // What the order produced to be looked at comes first, then the files it changed.
  return [...artifacts.filter((entry) => entry.kind === "artifact" && entry.artifact.kind !== "page"), ...artifacts.filter((entry) => entry.kind === "artifact" && entry.artifact.kind === "page"), ...changes];
}

function DiffRows({ lines }: { lines: DiffLine[] }) {
  return (
    <pre className="factory-code" data-testid="factory-bench-diff">
      {lines.map((line, index) => (
        <div key={index} className="factory-code-row" data-kind={line.kind}>
          <span className="factory-code-mark">{line.kind === "add" ? "+" : line.kind === "del" ? "−" : line.kind === "gap" ? "⋯" : " "}</span>
          <span>{line.text || " "}</span>
        </div>
      ))}
    </pre>
  );
}

/** The file as it is on disk now, with the lines this change added marked. */
function FileNow({ sessionId, revision, say }: { sessionId: string; revision: OrderRevision; say: Say }) {
  const [file, setFile] = useState<OrderFile | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    setFile(null);
    setFailed(false);
    fetchOrderFile(sessionId, revision.path).then((reply) => { if (live) setFile(reply); }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [sessionId, revision.path]);
  const added = useMemo(() => new Set(revisionDiff(revision).lines.filter((line) => line.kind === "add" && line.text.trim()).map((line) => line.text)), [revision]);
  if (failed) return <p className="factory-empty">{say("viewer.file_unavailable")}</p>;
  if (!file) return <p className="factory-empty">{say("viewer.loading")}</p>;
  if (!file.exists) return <p className="factory-empty">{say("viewer.file_gone")}</p>;
  const rows = file.text.split("\n");
  return (
    <>
      <p className="mb-1 text-[11px] opacity-60">{say("viewer.file_now", { time: clock(file.modified_ms) })}{file.truncated ? ` · ${say("viewer.truncated")}` : ""}</p>
      <pre className="factory-code" data-testid="factory-bench-file">
        {rows.map((row, index) => (
          <div key={index} className="factory-code-row" data-kind={added.has(row) ? "add" : "ctx"}>
            <span className="factory-code-mark">{index + 1}</span>
            <span>{row || " "}</span>
          </div>
        ))}
      </pre>
    </>
  );
}

function ArtifactStage({ artifact, say }: { artifact: OrderArtifact; say: Say }) {
  const [running, setRunning] = useState(false);
  const page = useRef<HTMLIFrameElement>(null);
  useFramedPageLinks(page);
  useEffect(() => { setRunning(false); }, [artifact.id]);
  if (artifact.kind === "image") {
    return <img src={artifact.url} alt={artifact.name} data-testid="factory-bench-image" className="mx-auto max-h-full max-w-full object-contain" />;
  }
  if (artifact.kind === "model") {
    return (
      <Suspense fallback={<p className="factory-empty">{say("viewer.loading")}</p>}>
        <ModelViewer key={artifact.url} url={artifact.url} name={artifact.name} unavailable={say("viewer.model_unavailable")} hint={say("viewer.model_hint")} />
      </Suspense>
    );
  }
  if (!running) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
        <p className="max-w-[46ch] text-[13px] opacity-80">{say("viewer.page_note")}</p>
        <button type="button" className="factory-button is-primary" data-testid="factory-bench-run" onClick={() => setRunning(true)}>
          <Play className="h-3.5 w-3.5" />{say("viewer.page_run")}
        </button>
      </div>
    );
  }
  // The same seal the app's own artifact pages use: scripts may run, nothing may leave the frame.
  return <iframe ref={page} title={artifact.name} src={artifact.url} sandbox="allow-scripts" data-testid="factory-bench-page" className="h-full w-full rounded border-0 bg-white" />;
}

export interface BenchViewerProps {
  order: FactoryOrder;
  say: Say;
  /** Whether "open the thread" leads anywhere (not for sample orders). */
  canOpenThread: boolean;
  onOpenThread: (sessionId: string) => void;
  onClose: () => void;
}

export function BenchViewer({ order, say, canOpenThread, onOpenThread, onClose }: BenchViewerProps) {
  const entries = useMemo(() => entriesOf(order), [order]);
  const [picked, setPicked] = useState<string | null>(null);
  const [mode, setMode] = useState<"change" | "file">("change");
  const entry = entries.find((candidate) => candidate.id === picked) ?? entries[0] ?? null;
  const diff = entry?.kind === "change" ? revisionDiff(entry.revision) : null;
  return (
    <div data-testid="factory-bench-viewer" role="dialog" aria-label={say("viewer.title")} className="factory-viewer"
      onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <header className="factory-viewer-head">
        <AgentMark agent={order.agent} label={order.agent_label} variant="plain" size="md" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-[15px] font-semibold">{order.title}</p>
          <p className="truncate text-[12px] opacity-70">
            #{order.code} · {order.agent_label} · {say("plate.revision", { n: order.revisions, files: order.files })}
            {order.finished ? ` · ${say("bench.finished_at", { time: clock(order.finished.at_ms) })}` : ""}
          </p>
        </div>
        <span className="factory-chip" data-testid="factory-bench-check" data-tone={order.check ? { passed: "good", failed: "bad", unread: "idle" }[verdictOf(order.check)] : "idle"}>
          {order.check ? `${say(`plate.check_${verdictOf(order.check)}`)} · ${order.check.summary || say(`console.check_kind.${order.check.kind}`)}` : say("bench.no_check")}
        </span>
        {canOpenThread && (
          <button type="button" className="factory-button" onClick={() => onOpenThread(order.session_id)}>
            <ArrowUpRight className="h-3.5 w-3.5" />{say("handheld.open_thread")}
          </button>
        )}
        <button type="button" autoFocus className="factory-icon-button" aria-label={say("viewer.close")} data-testid="factory-bench-close" onClick={onClose}><X className="h-4 w-4" /></button>
      </header>
      <div className="factory-viewer-body">
        <nav className="factory-viewer-list" aria-label={say("viewer.results")}>
          {entries.length === 0 && <p className="factory-empty">{say("viewer.nothing")}</p>}
          {entries.map((candidate) => {
            const artifact = candidate.kind === "artifact" ? candidate.artifact : null;
            const change = candidate.kind === "change" ? revisionDiff(candidate.revision) : null;
            return (
              <button key={candidate.id} type="button" data-testid="factory-bench-entry" className={cn("factory-row", entry?.id === candidate.id && "is-active")}
                onClick={() => { setPicked(candidate.id); setMode("change"); }}>
                {artifact ? (artifact.kind === "model" ? <Box className="h-4 w-4 shrink-0" /> : artifact.kind === "image" ? <ImageIcon className="h-4 w-4 shrink-0" /> : <Play className="h-4 w-4 shrink-0" />) : <FileCode2 className="h-4 w-4 shrink-0" />}
                <span className="min-w-0 flex-1 text-left">
                  <span className="block truncate text-[13px] font-medium">{artifact ? artifact.name : change?.name}</span>
                  <span className="block truncate text-[11px] opacity-70">
                    {artifact ? `${say(`viewer.kind.${artifact.kind}`)} · ${clock(artifact.modified_ms)}` : `${change?.folder} · +${change?.added} −${change?.removed}`}
                  </span>
                </span>
              </button>
            );
          })}
        </nav>
        <section className="factory-viewer-stage">
          {entry?.kind === "change" && diff && (
            <>
              <div className="mb-2 flex items-center gap-2">
                <p className="min-w-0 flex-1 truncate font-mono text-[13px]">{diff.path}</p>
                <span className="text-[11px] opacity-60" data-testid="factory-bench-source">
                  {say(entry.revision.source === "disk" ? "viewer.recorded_disk" : "viewer.recorded", { n: entry.revision.number, tool: entry.revision.tool, time: clock(entry.revision.at_ms) })}
                </span>
                <button type="button" className={cn("factory-tab", mode === "change" && "is-on")} onClick={() => setMode("change")}>{say("viewer.mode.change")}</button>
                <button type="button" data-testid="factory-bench-file-tab" className={cn("factory-tab", mode === "file" && "is-on")} onClick={() => setMode("file")}>{say("viewer.mode.file")}</button>
              </div>
              <div className="min-h-0 flex-1 overflow-auto">
                {mode === "change" ? <DiffRows lines={diff.lines} /> : <FileNow sessionId={order.session_id} revision={entry.revision} say={say} />}
              </div>
            </>
          )}
          {entry?.kind === "artifact" && <div className="min-h-0 flex-1"><ArtifactStage artifact={entry.artifact} say={say} /></div>}
        </section>
      </div>
      <footer className="factory-viewer-foot">{order.order?.text}</footer>
    </div>
  );
}
