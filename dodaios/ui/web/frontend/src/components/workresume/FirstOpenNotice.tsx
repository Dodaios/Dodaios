// The first-open notice: once per app start AND once per calendar day the
// summary's counts, nothing else (spec AC-03). The backend owns the marker —
// a second window of the same start on the same day gets show:false — so this
// component just asks once per mount and shows a dismissible card.
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { History, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import { fetchWorkNotice, type FrontState } from "@/lib/workResumeApi";
import { useEventStore } from "@/store/events";

const ORDER: FrontState[] = ["needs_you", "interrupted", "running", "open"];

export function FirstOpenNotice() {
  const t = useT();
  const [counts, setCounts] = useState<Partial<Record<FrontState, number>> | null>(null);
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    let live = true;
    fetchWorkNotice()
      .then((data) => {
        if (live && data.show) setCounts(data.counts);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  if (!counts || dismissed) return null;
  const parts = ORDER.filter((state) => (counts[state] ?? 0) > 0).map((state) =>
    fill(t(`work_resume.notice_${state}`), { count: counts[state] ?? 0 }),
  );
  if (parts.length === 0) return null;

  return createPortal(
    <div
      role="status"
      data-testid="work-resume-notice"
      className="fixed left-1/2 top-4 z-[95] flex w-80 -translate-x-1/2 items-start gap-3 rounded-xl border border-border bg-popover p-3 text-popover-foreground shadow-float"
    >
      <History className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{t("work_resume.notice_title")}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{parts.join(" · ")}</p>
        <button
          type="button"
          onClick={() => {
            setDismissed(true);
            useEventStore.getState().setActiveSection("work-resume");
          }}
          className="mt-1.5 rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-secondary"
        >
          {t("work_resume.open_summary")}
        </button>
      </div>
      <button
        type="button"
        aria-label={t("common.close")}
        onClick={() => setDismissed(true)}
        className="rounded p-1 text-muted-foreground hover:bg-secondary"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>,
    document.body,
  );
}
