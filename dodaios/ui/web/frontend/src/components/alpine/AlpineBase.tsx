import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, ClipboardList, Compass, Layers3 } from "lucide-react";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import type { Say } from "@/components/factory/line/plateArt";
import { ReceiptViewer } from "./ReceiptViewer";
import type { ReceiptRequest } from "./archiveReceipt";
import { isOpaqueDocument, outputTitle } from "./outputTitle";
import { commissioningOutput, worldWorkpieces } from "./workpieceSelection";
import { stageForProject, useAlpineProjects } from "./project";
import { plots, placeProject, commissionSite, readPlacements, watchPlacements, type District, type Stage } from "./plots";
import type { WorldSite } from "./worldSite";
import { TacticalMinimap } from "./TacticalMinimap";
import { UnrealWorld, type CameraTelemetry } from "./UnrealWorld";
import "./alpine.css";

export function AlpineBase({ say, onOrders, supported }: { say: Say; supported: boolean; onOrders: () => void }) {
  const [placements, setPlacements] = useState(readPlacements);
  const [session, setSession] = useState("");
  const [selected, setSelected] = useState(plots[0].id);
  const placement = placements.find(p => p.plotId === selected);
  const placedIds = useMemo(() => placements.map(site => site.projectId), [placements]);
  const { projects, status } = useAlpineProjects(placedIds, session || placement?.milestone?.sessionId || "");
  const [focus, setFocus] = useState<{ id: string; sequence: number } | null>(null);
  const [jump, setJump] = useState<{ x: number; y: number; sequence: number } | null>(null);
  const [camera, setCamera] = useState<CameraTelemetry | null>(null);
  const [candidate, setCandidate] = useState("");
  const [limit, setLimit] = useState(12);
  const [storageFailed, setStorageFailed] = useState(false);
  const [opened, setOpened] = useState<ReceiptRequest | null>(null);
  useEffect(() => watchPlacements(() => setPlacements(readPlacements())), []);
  useEffect(() => {
    let active = true;
    for (const site of placements) {
      if (site.milestone?.readable && site.milestone.kind) continue;
      const data = projects.find(p => p.id === site.projectId);
      if (!data) continue;
      const previous = data.outputs.find(output => output.id === site.milestone?.outputId);
      if (site.milestone && !previous) continue;
      const result = previous && !isOpaqueDocument(previous) && previous.kind !== "check"
        ? previous : commissioningOutput(data);
      if (result) {
        void commissionSite(site.plotId, data.id, { sessionId: result.sessionId, outputId: result.id, kind: result.kind, readable: true }, site.milestone?.outputId)
          .then(() => { if (active) setPlacements(readPlacements()); })
          .catch(() => { if (active) setStorageFailed(true); });
      }
    }
    return () => { active = false; };
  }, [placements, projects]);
  const plot = plots.find(p => p.id === selected)!;
  const project = projects.find(p => p.id === placement?.projectId);
  const agents = project?.agents.filter(a => !session || a.sessionId === session) ?? [];
  const outputs = project?.outputs.filter(o => !session || o.sessionId === session) ?? [];
  const agentIds = new Set(agents.map(a => a.id));
  const choices = projects.filter(p => !placements.some(lot => lot.projectId === p.id));
  const choice = choices.find(p => p.id === candidate) ?? choices[0];
  const sites = useMemo<WorldSite[]>(() => placements.map(placed => {
    const data = projects.find(p => p.id === placed.projectId);
    const filter = placed.plotId === selected ? session : "";
    const crew = data?.agents.filter(a => !filter || a.sessionId === filter) ?? [];
    const history = data?.outputs.filter(o => !filter || o.sessionId === filter) ?? [];
    const workers = crew.filter(a => a.state === "working").length;
    const current: Stage = data ? stageForProject({ ...data, agents: crew, outputs: history }) : "planned";
    const stage: Stage = placed.milestone?.readable && current !== "review" ? "complete" : current;
    const pieces = worldWorkpieces(history, placed.milestone, output => outputTitle(output, say), say("alpine.original_workpiece"));
    return { plotId: placed.plotId, stage, workers, pieces };
  }), [placements, projects, selected, session, say]);
  const pick = (id: string, fly: boolean) => {
    setSelected(id); setOpened(null); setStorageFailed(false); setSession(""); setLimit(12);
    if (fly) setFocus(previous => ({ id, sequence: (previous?.sequence ?? 0) + 1 }));
  };
  const selectSector = (district: District) => {
    const target = plots.find(p => p.district === district);
    if (target) pick(target.id, true);
  };
  const jumpWorld = (x: number, y: number) => {
    setJump(previous => ({ x, y, sequence: (previous?.sequence ?? 0) + 1 }));
  };
  const triggerOverview = () => setFocus(previous => ({ id: "overview", sequence: (previous?.sequence ?? 0) + 1 }));
  const build = async () => {
    if (!choice || placement) return;
    try {
      setPlacements(await placeProject({ plotId: selected, projectId: choice.id, name: choice.name, builtAt: Date.now() }));
      setStorageFailed(false);
    } catch { setStorageFailed(true); }
  };
  const step = (direction: number) => pick(plots[(plots.indexOf(plot) + direction + plots.length) % plots.length].id, true);
  return <section className="alpine-base" data-testid="alpine-base">
    {supported && <UnrealWorld sites={sites} selectedPlotId={selected} say={say} focus={focus} jump={jump} onCamera={setCamera}
      select={id => pick(id, false)}
      openPiece={(id, item) => {
        const placed = placements.find(p => p.plotId === id);
        if (!placed) return;
        const live = projects.find(p => p.id === placed.projectId)?.outputs.find(o => o.id === item);
        const original = placed.milestone?.outputId === item ? placed.milestone : undefined;
        const source = original ?? (live && { sessionId: live.sessionId, outputId: live.id, kind: live.kind });
        if (source) {
          setSelected(id);
          setSession(projects.find(p => p.id === placed.projectId)?.agents.some(agent => agent.sessionId === source.sessionId) ? source.sessionId : "");
          setOpened({ ...source, projectId: placed.projectId, commissioned: !!original });
        }
      }} />}
    <header className="alpine-mast"><h1><button className="alpine-wordmark" title={say("alpine.overview")}
      onClick={triggerOverview}>
      <Compass size={22} />{say("alpine.title")}</button></h1>
      <button onClick={onOrders}><ClipboardList size={16} />{say("alpine.workbench")}</button></header>
    <aside className="alpine-inspector" aria-label={say("alpine.lots")}>
      <div className="alpine-location"><span>{say("alpine."+plot.district)}</span><div>
        <button aria-label={say("alpine.previous")} onClick={() => step(-1)}><ChevronLeft size={17} /></button>
        <button aria-label={say("alpine.next")} onClick={() => step(1)}><ChevronRight size={17} /></button>
      </div></div>
      <h2>{placement?.name ?? say("alpine.vacant")}</h2>
      <p className="alpine-meta">{say("alpine.plot", { n: plots.indexOf(plot) + 1 })}</p>
      {status === "offline" && <p role="status">{say("alpine.offline")}</p>}
      {storageFailed && <p role="alert">{say("alpine.storage")}</p>}
      {!placement && <>
        <label htmlFor="alpine-project">{say("alpine.projects")}</label>
        <select id="alpine-project" value={choice?.id ?? ""} onChange={event => setCandidate(event.target.value)}>
          {!choices.length && <option value="">{say("handheld.no_orders")}</option>}
          {choices.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <button className="alpine-primary" disabled={!choice} data-testid="alpine-place" onClick={build}><Layers3 size={15}/>{say("alpine.place")}</button>
      </>}
      {placement && !project && <p>{say("alpine.pending")}</p>}
      {placement?.milestone && !outputs.slice(0, limit).some(o => o.id === placement.milestone?.outputId) &&
        <button data-testid="alpine-original-output" onClick={() => {
          if (placement.milestone) setOpened({ ...placement.milestone, projectId: placement.projectId, commissioned: true });
        }}>{say("alpine.original_workpiece")}</button>}
      {project && <>
        <label htmlFor="alpine-session">{say("alpine.order")}</label>
        <select id="alpine-session" value={session} onChange={event => { setSession(event.target.value); setLimit(12); }}>
          <option value="">{say("alpine.all_orders")}</option>
          {project.agents.filter(a => a.sessionId === a.id).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <label>{say("alpine.crew")}</label>
        <div className="alpine-list">{agents.map(agent => <button key={agent.id} onClick={() => openCodingThread(agent.sessionId)}>
          <span>{agent.name}</span><small>{say("bench.state."+agent.state)}</small></button>)}</div>
        {project.links.filter(link => session && agentIds.has(link.to)).map(link => <p className="alpine-meta" key={link.id}>
          {project.agents.find(a => a.id === link.from)?.name} → {project.agents.find(a => a.id === link.to)?.name}
        </p>)}
        <label>{say("alpine.output")}</label>
        <p className="alpine-meta">{say("alpine.day", { n: outputs.filter(o => o.atMs >= Date.now() - 86400000).length })}</p>
        <div className="alpine-list">{outputs.slice(0, limit).map(item => <button key={item.id} data-testid="alpine-output" onClick={() => setOpened({
          projectId: project.id, sessionId: item.sessionId, outputId: item.id, kind: item.kind,
        })}>
          <span>{outputTitle(item, say)}</span><small>{item.version}</small></button>)}</div>
        {limit < outputs.length && <button onClick={() => setLimit(limit + 20)}>{say("alpine.more")}</button>}
        {project.updatedMs > 0 && <p className="alpine-meta">{say("alpine.recent")} · {new Date(project.updatedMs).toLocaleString(document.documentElement.lang || undefined)}</p>}
      </>}
    </aside>
    <TacticalMinimap
      activeDistrict={plot.district}
      sites={sites}
      camera={camera}
      onSelectSector={selectSector}
      onJumpWorld={jumpWorld}
      onOverview={triggerOverview}
      say={say}
    />
    {supported && <p className="alpine-controls">{say("alpine.camera")}</p>}
    {opened && <ReceiptViewer key={JSON.stringify([opened.projectId, opened.sessionId, opened.outputId])}
      receipt={opened} onClose={() => setOpened(null)} say={say} onVerified={output => {
        if (!opened.commissioned || !placement?.milestone || placement.milestone.outputId !== output.id ||
          placement.projectId !== output.projectId || (placement.milestone.readable && placement.milestone.kind)) return;
        void commissionSite(placement.plotId, output.projectId, {
          sessionId: output.sessionId, outputId: output.id, kind: output.kind, readable: true,
        }, output.id).then(() => setPlacements(readPlacements())).catch(() => setStorageFailed(true));
      }}/>}
  </section>;
}
