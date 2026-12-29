import { useEffect, useMemo, useState } from "react";
import { Download, RotateCcw, Play, Box, Code2 } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { useT } from "@/i18n";
import { useThreadChatStore } from "../../threads/threadModel";
import { useCadTarget } from "./command";
import { revisions, sample, type Model, type Program } from "./model";
import { Viewport } from "./Viewport";

const demo = { entry: "model.part", files: { "model.part": sample } };
const button = "inline-flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 hover:bg-muted disabled:opacity-50";
const input = "w-20 rounded-md border border-border bg-background px-2 py-1 text-right tabular-nums";
const modes = ["model", "simulation", "make"] as const;

function useLabel() {
  const t = useT();
  return (key: string) => t("ide_side_panel.cad." + key);
}

export default function CadTab() {
  const target = useCadTarget();
  const chat = target.chat ?? useThreadChatStore;
  const session = chat(s => s.activeSessionId);
  const timeline = chat(s => s.timeline);
  const versions = useMemo(() => revisions(timeline), [timeline]);
  const latest = versions.at(-1);
  const t = useLabel();
  const [choice, choose] = useState("");
  const current = versions.find(v => v.id === choice) ?? latest;
  return <div className="flex h-full min-h-0 flex-col overflow-auto text-xs">
    <div className="flex items-center gap-2 border-b border-border px-3 py-2">
      <Box size={15} />
      {latest ? <BrandedSelect ariaLabel={t("version")} value={current?.id ?? latest.id}
        className="h-7 w-auto min-w-0 gap-1 bg-transparent px-2 py-0 text-xs hover:bg-muted"
        options={versions.map((v, i) => ({ value: v.id, label: `v${i + 1} · ${v.program.entry}` }))}
        onValueChange={id => choose(id === latest.id ? "" : id)} />
        : <span>{t("sample")}</span>}
      <span className="ml-auto text-muted-foreground">mm</span>
    </div>
    <Workbench key={JSON.stringify([session ?? target.key, current?.id])} initial={current?.program ?? demo} />
  </div>;
}

function download(stl: ArrayBuffer, name: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([stl], { type: "model/stl" }));
  link.download = name.replace(/\.(part|asm)$/i, "") + ".stl";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

export function Workbench({ initial }: { initial: Program }) {
  const t = useLabel();
  const [mode, setMode] = useState<typeof modes[number]>("model");
  const [program, setProgram] = useState(initial);
  const [params, update] = useState<Record<string, number>>({});
  const [edit, setEdit] = useState<Program>();
  const [model, setModel] = useState<Model>();
  const [error, setError] = useState("");
  const [selected, select] = useState("");
  const [drop, setDrop] = useState(0);
  const [reset, setReset] = useState(0);
  const [force, setForce] = useState(10);
  const [load, setLoad] = useState<{ force: number }>();
  const [estimate, setEstimate] = useState<{ stress: number; displacement: number }>();
  useEffect(() => {
    setError("");
    setEstimate(undefined);
    if (!load) {
      setModel(undefined);
      setDrop(0);
      select("");
    }
    const worker = new Worker(new URL("./compile.worker.ts", import.meta.url), { type: "module" });
    const fail = (reason: string) => { worker.terminate(); setError(reason); };
    const timer = window.setTimeout(() => fail("timeout"), 10000);
    worker.onerror = () => { clearTimeout(timer); fail("failed"); };
    worker.onmessage = ({ data }) => {
      clearTimeout(timer);
      worker.terminate();
      if (data.error) setError(data.error);
      else if (load) setEstimate(data.estimate);
      else setModel(data.model);
    };
    worker.postMessage({ program, params, force: load?.force });
    return () => { clearTimeout(timer); worker.terminate(); };
  }, [program, params, load]);
  const controls = Object.entries(model?.design.controls ?? {});
  function resetPose() {
    setDrop(0);
    setReset(n => n + 1);
    select("");
  }
  return <>
    <div className="flex flex-wrap items-center gap-1 px-2 py-1.5">
      {modes.map(m => <button key={m} className={button + (mode === m ? " bg-muted font-medium" : " text-muted-foreground")}
        aria-pressed={m === mode} onClick={() => { setMode(m); resetPose(); }}>{t(m)}</button>)}
      <button className={button + " ml-auto"} title={t("reset")} aria-label={t("reset")} onClick={resetPose}><RotateCcw size={14} /></button>
    </div>
    {model ? <Viewport model={model} drop={drop} reset={reset} onSelect={select} />
      : !error && <p className="m-auto p-4" role="status">{t("loading")}</p>}
    {error && <div role="alert" className="break-words p-3 text-destructive">
      {t(error === "timeout" ? "timeout" : "failed")}
      {error.startsWith("Error: ") && <pre className="mt-1 whitespace-pre-wrap">{error.slice(7, 247)}</pre>}
      <button className={button} onClick={() => { setLoad(undefined); update({}); setProgram(initial); setEdit(undefined); }}>{t("retry")}</button>
    </div>}
    <div className="space-y-2 border-t border-border p-3">
      {selected && <strong className="block truncate">{selected}</strong>}
      {mode === "model" && <>
        {initial === demo && <p className="text-muted-foreground">{t("intro")}</p>}
        {controls.map(([name, control]) => <label className="flex items-center justify-between gap-2" key={name}>
          {program === demo ? t(name) : control.label || name}
          <input type="number" key={control.value} className={input} min={control.min} max={control.max}
            step={name === "bolts" ? 1 : "any"} defaultValue={control.value}
            onKeyDown={e => { if (e.key === "Enter") e.currentTarget.blur(); }}
            onBlur={e => {
              const value = e.currentTarget.valueAsNumber;
              if (!e.currentTarget.validity.valid || !Number.isFinite(value)) e.currentTarget.value = String(control.value);
              else if (value !== control.value) { setLoad(undefined); update({ ...params, [name]: value }); }
            }} />
        </label>)}
      </>}
      {mode === "simulation" && model && <>
        <button className={button + " bg-muted"} onClick={() => { select(""); setDrop(n => n + 1); }}><Play size={14} />{t("drop")}</button>
        <p className="text-muted-foreground">{t("rigid")}</p>
        {program.entry.endsWith(".part") && <>
          <p>{t("steel")}</p>
          <div className="flex flex-wrap items-center gap-2">
            <input aria-label={t("load")} type="number" className={input} min={1} max={10000} value={force || ""}
              onChange={e => { setForce(Number(e.target.value)); }} /> N
            <button className={button + " bg-muted"} disabled={force < 1 || force > 10000}
              onClick={() => { setEstimate(undefined); setLoad({ force }); }}>{t("stress")}</button>
          </div>
          {estimate && load?.force === force && <output className="block tabular-nums">{estimate.stress.toPrecision(4)} MPa · {estimate.displacement.toPrecision(4)} mm</output>}
        </>}
      </>}
      {mode === "make" && <button className={"inline-flex items-center gap-1.5 rounded-md bg-primary px-2 py-1.5 text-primary-foreground hover:opacity-90 disabled:opacity-50"} disabled={!model}
        onClick={() => model && download(model.stl, program.entry)}><Download size={14} />{t("export")}</button>}
      <button className={button} aria-expanded={!!edit} onClick={() => setEdit(edit ? undefined : program)}><Code2 size={14} />Partdown</button>
      {edit && <div className="space-y-2">
        {Object.entries(edit.files).map(([name, text]) => <label key={name} className="block">{name}
          <textarea spellCheck={false} className="mt-1 h-40 w-full rounded border border-border bg-background p-2 font-mono" value={text}
            onChange={e => setEdit({ ...edit, files: { ...edit.files, [name]: e.target.value } })} /></label>)}
        <button className={button + " bg-muted"} onClick={() => { setLoad(undefined); update({}); setProgram(edit); setEdit(undefined); }}>{t("apply")}</button>
      </div>}
    </div>
  </>;
}
