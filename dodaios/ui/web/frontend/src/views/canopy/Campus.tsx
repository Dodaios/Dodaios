import { useEffect, useRef, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { ChevronLeft, ChevronRight, Crosshair, Pause, Play } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { useCanvasAwake } from "@/hooks/useCanvasAwake";
import { useWebglSurface } from "@/hooks/useWebglSurface";
import { fill, useT } from "@/i18n";
import { usePrefersReducedMotion } from "@/lib/windowActivity";
import { DESKS, followCampus, relaySelection, watchSelection, type CampusSeat } from "../canopyLink";
import { districts } from "./landscape";
import Scene from "./Scene";

const districtsMenu = districts.map(({ name }, i) => ({ label: name, value: String(i) }));

function useDeskLink(detached: boolean, digest: string | undefined, close: () => void) {
  const [open, offer] = useState<(() => void) | null>(null);
  useEffect(() => {
    offer(null);
    if (!digest) return;
    let live = true;
    const link = detached ? relaySelection(() => live, offer)
      : watchSelection(() => live, (factory) => {
        const resolve = factory?.();
        offer(resolve ? () => () => {
          const id = resolve();
          if (id) { openCodingThread(id); close(); }
        } : null);
      });
    link.select(digest);
    return () => { live = false; link.dispose(); };
  }, [detached, digest, close]);
  return open;
}

export default function Campus({ detached, onClose }: { detached: boolean; onClose: () => void }) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const { generation } = useWebglSurface(host);
  const awake = useCanvasAwake(host);
  const reduced = usePrefersReducedMotion();
  const [paused, setPaused] = useState(reduced);
  const [district, setDistrict] = useState(0);
  const [seats, setSeats] = useState<CampusSeat[]>([]);
  const [chosen, choose] = useState<{ index: number; digest?: string } | null>(null);
  const select = (index: number | null) => choose(index === null ? null : { index, digest: seats[index]?.digest });
  const selected = chosen?.digest ? seats.findIndex((s) => s.digest === chosen.digest) : chosen?.index ?? null;
  const focused = selected === -1 ? null : selected;
  useEffect(() => { if (selected === -1) choose(null); }, [selected]);
  const [reset, setReset] = useState(0);
  useEffect(() => followCampus(detached, setSeats), [detached]);
  const seat = focused === null ? undefined : seats[focused];
  const open = useDeskLink(detached, seat?.digest, onClose);
  const overview = () => { select(null); setReset((n) => n + 1); };
  const desk = (id: number) => fill(t("sidebar.canopy.desk"), { n: String(id + 1) });
  return (
    <div ref={host} className="relative min-h-0 flex-1 overflow-hidden" data-testid="canopy-campus">
      <Canvas key={generation} flat shadows frameloop="demand" dpr={[1, 1.5]}
        camera={{ fov: 40, near: .1, far: 130, position: [8, 14, 21] }}
        gl={{ antialias: true }} aria-label={t("sidebar.canopy.tip")}>
        <Scene district={district} selected={focused} select={select} seats={seats}
          moving={awake && !paused} reset={reset} />
      </Canvas>
      <div className="absolute inset-x-3 top-3 flex items-start justify-between gap-2">
        <BrandedSelect ariaLabel={t("sidebar.canopy.district")} value={String(district)}
          onValueChange={(value) => { setDistrict(Number(value)); overview(); }}
          options={districtsMenu} className="h-9 w-44 min-w-0 bg-popover shadow-md" />
        <div className="flex rounded-lg bg-popover p-0.5 shadow-md">
          <Button size="icon" variant="ghost" onClick={overview} aria-label={t("sidebar.canopy.overview")}
            title={t("sidebar.canopy.overview")}><Crosshair /></Button>
          <Button size="icon" variant="ghost" onClick={() => setPaused(!paused)}
            aria-label={t(paused ? "sidebar.canopy.play" : "sidebar.canopy.pause")}>
            {paused ? <Play /> : <Pause />}
          </Button>
        </div>
      </div>
      {focused === null && <span className="pointer-events-none absolute bottom-4 left-4 hidden rounded-md bg-popover/90 px-3 py-2 text-xs lg:block">
        {t("sidebar.canopy.controls")}
      </span>}
      <div className="absolute inset-x-3 bottom-3 flex flex-col items-center gap-2">
        {focused !== null && (
          <div className="flex flex-wrap items-center justify-center gap-2 rounded-lg bg-popover px-3 py-2 text-sm shadow-md">
            <strong>{desk(focused)}</strong>
            <span role="status">{t(!seat ? "sidebar.canopy.free" : seat.running ? "sidebar.canopy.busy" : "sidebar.canopy.idle")}</span>
            {open && <Button size="sm" onClick={open}>{t("society.chat.coding_thread_open")}</Button>}
            <Button size="sm" variant="outline" onClick={overview}>{t("sidebar.canopy.overview")}</Button>
          </div>
        )}
        <div className="flex items-center rounded-xl bg-popover p-1 shadow-lg">
          <Button size="icon" variant="ghost" aria-label={t("sidebar.canopy.prev")}
            onClick={() => select(((focused ?? 0) + DESKS - 1) % DESKS)}><ChevronLeft /></Button>
          {Array.from({ length: DESKS }, (_, i) => (
            <Button key={i} size="icon" className="relative h-8 w-8 sm:h-9 sm:w-9" aria-label={desk(i)}
              aria-pressed={i === selected} variant={i === selected ? "default" : "ghost"}
              onClick={() => i === selected ? overview() : select(i)}>
              {i + 1}
              {seats[i] && <span className={`absolute bottom-1 h-1 w-1 rounded-full ${seats[i].running ? "bg-success" : "bg-current"}`} />}
            </Button>
          ))}
          <Button size="icon" variant="ghost" aria-label={t("sidebar.canopy.next")}
            onClick={() => select(((focused ?? -1) + 1) % DESKS)}><ChevronRight /></Button>
        </div>
      </div>
    </div>
  );
}
