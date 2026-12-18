import { useEffect, useRef, useState } from "react";
import { WebGLRenderer } from "three";
import { Crosshair } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { useWebglSurface } from "@/hooks/useWebglSurface";
import { useT } from "@/i18n";
import redwood from "@/assets/canopy/redwood.json";
import circuit from "@/assets/canopy/circuit.json";
import harbor from "@/assets/canopy/harbor.json";
import mesa from "@/assets/canopy/mesa.json";
import { createViewer } from "./viewer";

const districts = [redwood, circuit, harbor, mesa];
const options = districts.map(({ title }, i) => ({ label: title, value: String(i) }));
type View = keyof typeof circuit.views;
const views = ["hero", "vista", "car", "trio", "proofing", "plotter", "archive", "review"] as const satisfies readonly View[];

export default function Campus() {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const surface = useRef<HTMLCanvasElement>(null);
  const { generation } = useWebglSurface(host);
  const [district, setDistrict] = useState(0);
  const [view, setView] = useState<View>("hero");
  const [attempt, retry] = useState(0);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const viewer = useRef<ReturnType<typeof createViewer> | null>(null);
  const site = districts[district];

  useEffect(() => {
    setStatus("loading");
    const renderer = new WebGLRenderer({ canvas: surface.current!, antialias: true });
    const player = createViewer(renderer, site);
    viewer.current = player;
    player.ready.then(() => {
      if (viewer.current === player) setStatus("ready");
    }, (error) => {
      if (viewer.current !== player) return;
      console.error("Canopy master failed to load", error);
      setStatus("error");
    });
    return () => { viewer.current = null; player.dispose(); };
  }, [site, generation, attempt]);

  const focus = (key: View) => {
    setView(key);
    viewer.current?.focus(site.views[key]);
  };
  return (
    <div ref={host} className="relative min-h-0 flex-1 overflow-hidden" data-testid="canopy-campus">
      <canvas key={generation} ref={surface} className="block h-full w-full" aria-label={t("sidebar.canopy.tip")} />
      {status !== "ready" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-background">
          <span role="status">{t(status === "loading" ? "common.loading" : "sidebar.canopy.modelError")}</span>
          {status === "error" && <Button onClick={() => retry(attempt + 1)}>{t("common.retry")}</Button>}
        </div>
      )}
      <div className="absolute inset-x-3 top-3 flex flex-wrap items-center gap-2">
        <BrandedSelect ariaLabel={t("sidebar.canopy.district")} value={String(district)}
          onValueChange={(value) => { if (Number(value) !== district) { setView("hero"); setDistrict(Number(value)); } }}
          options={options} className="h-9 w-48 max-w-full bg-popover shadow-md" />
        {status === "ready" && <>
          <BrandedSelect ariaLabel={t("sidebar.canopy.camera")} value={view}
            onValueChange={(value) => focus(value as View)}
            options={views.map((value) => ({ value, label: t(`sidebar.canopy.${value}`) }))}
            className="h-9 w-44 max-w-full bg-popover shadow-md" />
          <Button size="icon" variant="outline" className="ml-auto bg-popover" onClick={() => focus("hero")}
            aria-label={t("sidebar.canopy.hero")} title={t("sidebar.canopy.hero")}><Crosshair /></Button>
        </>}
      </div>
      {status === "ready" && <span className="pointer-events-none absolute bottom-4 left-4 hidden rounded-md bg-popover/90 px-3 py-2 text-xs lg:block">
        {t("sidebar.canopy.controls")}
      </span>}
    </div>
  );
}
