import { lazy, Suspense, useState } from "react";
import { Box, Trees } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ViewErrorBoundary } from "@/components/ViewErrorBoundary";
import { useT } from "@/i18n";
import { reportWebglLost, resetWebglProbe, useWebglSupported } from "@/lib/graphDimension";
import { CanopyShell, type PlayerProps } from "./CanopyShell";
import CanopyDialog from "./CanopyDialog";

const Campus = lazy(() => import("./canopy/Campus"));

export default function CanopyPlayer({ detached, onClose }: PlayerProps) {
  const t = useT();
  const [unreal, setUnreal] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const supported = useWebglSupported();
  const retry = () => {
    resetWebglProbe();
    reportWebglLost(false);
    setAttempt((n) => n + 1);
  };
  const switchMode = (
    <Button size="sm" variant="outline" onClick={() => setUnreal(!unreal)}>
      {unreal ? <Trees aria-hidden /> : <Box aria-hidden />}
      {unreal ? t("sidebar.canopy.builtin") : "Unreal"}
    </Button>
  );
  if (unreal) return <CanopyDialog detached={detached} onClose={onClose} switchMode={switchMode} />;
  return (
    <CanopyShell detached={detached} onClose={onClose} actions={switchMode}>
      {supported && typeof WebGL2RenderingContext !== "undefined" ? (
        <ViewErrorBoundary viewName={t("sidebar.canopy.title")} resetKey={String(attempt)} onRecover={retry}>
          <Suspense fallback={<p role="status" className="m-auto">{t("common.loading")}</p>}>
            <Campus detached={Boolean(detached)} onClose={onClose} />
          </Suspense>
        </ViewErrorBoundary>
      ) : (
        <div className="m-auto flex max-w-sm flex-col items-center gap-4 p-5 text-center">
          <p role="status">{t("sidebar.canopy.graphics")}</p>
          <Button onClick={retry}>{t("common.retry")}</Button>
        </div>
      )}
    </CanopyShell>
  );
}
