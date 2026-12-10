import { useEffect, useMemo, useState } from "react";
import { Anchor, ChevronLeft, ChevronRight, ClipboardList, Layers3, Mountain, MountainSnow } from "lucide-react";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import type { Say } from "@/components/factory/line/plateArt";
import { AlpineOutput } from "./AlpineOutput";
import { stageForProject, useAlpineProjects } from "./project";
import { plots, placeProject, readPlacements, watchPlacements, type District, type Stage } from "./plots";
import type { WorldSite } from "./worldSite";
import { UnrealWorld } from "./UnrealWorld";
import "./alpine.css";

const regions = { summit: MountainSnow, valley: Mountain, harbor: Anchor };

export function AlpineBase({ say, onOrders, supported }: { say: Say; supported: boolean; onOrders: () => void }) {
  const [placements, setPlacements] = useState(readPlacements);
  const [session, setSession] = useState("");
  const placedIds = useMemo(() => placements.map(site => site.projectId), [placements]);
  const { projects, status } = useAlpineProjects(placedIds, session);
  const [selected, setSelected] = useState(plots[0].id);
  const [focus, setFocus] = useState<{ id: string; sequence: number } | null>(null);
  const [candidate, setCandidate] = useState("");
  const [limit, setLimit] = useState(12);
  const [storageFailed, setStorageFailed] = useState(false);
  const [opened, setOpened] = useState<{ projectId: string; outputId: string } | null>(null);
  useEffect(() => watchPlacements(() => setPlacements(readPlacements())), []);
  const plot = plots.find(p => p.id === selected)!;
  const placement = placements.find(p => p.plotId === selected);
  const project = projects.find(p => p.id === placement?.projectId);
  const agents = project?.agents.filter(a => !session || a.sessionId === session) ?? [];
  const outputs = project?.outputs.filter(o => !session || o.sessionId === session) ?? [];
  const agentIds = new Set(agents.map(a => a.id));
  const choices = projects.filter(p => !placements.some(lot => lot.projectId === p.id));
  const choice = choices.find(p => p.id === candidate) ?? choices[0];
  const output = opened && projects.find(p => p.id === opened.projectId)?.outputs.find(o => o.id === opened.outputId);
  const sites = useMemo<WorldSite[]>(() => placements.map(placed => {
    const data = projects.find(p => p.id === placed.projectId);
    const workers = data?.agents.filter(a => a.state === "working").length ?? 0;
    const stage: Stage = data ? stageForProject(data) : "planned";
    return { plotId: placed.plotId, stage, workers,
      pieces: (data?.outputs ?? []).slice(0, 4).map(o => ({
        id: o.id, kind: o.kind, passed: o.passed,
      })) };
  }), [placements, projects]);
  const pick = (id: string, fly: boolean) => {
    setSelected(id); setOpened(null); setStorageFailed(false); setSession(""); setLimit(12);
    if (fly) setFocus(previous => ({ id, sequence: (previous?.sequence ?? 0) + 1 }));
  };
  const build = async () => {
    if (!choice || placement) return;
    try {
      setPlacements(await placeProject({ plotId: selected, projectId: choice.id, name: choice.name, builtAt: Date.now() }));
      setStorageFailed(false);
    } catch { setStorageFailed(true); }
  };
  const step = (direction: number) => pick(plots[(plots.indexOf(plot) + direction + plots.length) % plots.length].id, true);
  return <section className="alpine-base" data-testid="alpine-base">
    {supported && <UnrealWorld sites={sites} say={say} focus={focus} select={id => pick(id, false)}
      openPiece={(id, item) => {
        const placed = placements.find(p => p.plotId === id);
        if (placed) { setSelected(id); setOpened({ projectId: placed.projectId, outputId: item }); }
      }} />}
    <header className="alpine-mast"><div className="alpine-wordmark"><MountainSnow size={25} /><h1>{say("alpine.title")}</h1></div>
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
      {project && <>
        <label htmlFor="alpine-session">{say("alpine.order")}</label>
        <select id="alpine-session" value={session} onChange={event => { setSession(event.target.value); setLimit(12); }}>
          <option value="">{say("alpine.all_orders")}</option>
          {project.agents.filter(a => a.sessionId === a.id).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <label>{say("alpine.crew")}</label>
        <div className="alpine-list">{agents.map(agent => <button key={agent.id} onClick={() => openCodingThread(agent.sessionId)}>
          <span>{agent.name}</span><small>{say("bench.state."+agent.state)}</small></button>)}</div>
        {project.links.filter(link => agentIds.has(link.to)).map(link => <p className="alpine-meta" key={link.id}>
          {project.agents.find(a => a.id === link.from)?.name} → {project.agents.find(a => a.id === link.to)?.name}
        </p>)}
        <label>{say("alpine.output")}</label>
        <p className="alpine-meta">{say("alpine.day", { n: outputs.filter(o => o.atMs >= Date.now() - 86400000).length })}</p>
        <div className="alpine-list">{outputs.slice(0, limit).map(item => <button key={item.id} data-testid="alpine-output" onClick={() => setOpened({ projectId: project.id, outputId: item.id })}>
          <span>{item.name}</span><small>{item.version}</small></button>)}</div>
        {limit < outputs.length && <button onClick={() => setLimit(limit + 20)}>{say("alpine.more")}</button>}
        {project.updatedMs > 0 && <p className="alpine-meta">{say("alpine.recent")} · {new Date(project.updatedMs).toLocaleString(document.documentElement.lang || undefined)}</p>}
      </>}
    </aside>
    <nav className="alpine-regions" aria-label={say("alpine.lots")}>{(Object.keys(regions) as District[]).map(d => {
      const Icon = regions[d];
      return <button key={d} data-testid={"alpine-region-"+d} aria-current={plot.district === d ? "location" : undefined}
        onClick={() => pick(plots.find(p => p.district === d)!.id, true)}><Icon size={18}/>{say("alpine."+d)}</button>;
    })}</nav>
    {supported && <p className="alpine-controls">{say("alpine.camera")}</p>}
    {output && <AlpineOutput output={output} onClose={() => setOpened(null)} say={say}/>}
  </section>;
}
