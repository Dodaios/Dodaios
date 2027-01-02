// The rail's resume tile and its quick list (docs/features/work-resume/spec.md,
// CONTEXT.md "Quick list"). Always present — it is the page's front door, not
// a notice — with the count of fronts not Finished as its badge. A click opens
// the four tabs (Recent, In progress, Recently finished, All); a row opens its
// front, Resume continues an Interrupted one, and the footer leads to the
// full work summary.
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { History, ListChecks, Loader2, Play } from "lucide-react";

import { QuickTooltip } from "@/components/ui/tooltip";
import { useT, fill } from "@/i18n";
import { cn } from "@/lib/utils";
import { openWorkFront } from "@/lib/workResumeNav";
import {
  fetchWorkQuick, fetchWorkTile, resumeFront, type QuickTab, type WorkFront,
} from "@/lib/workResumeApi";
import { useEventStore } from "@/store/events";
import { RAIL_BUTTON, RAIL_GLYPH } from "@/components/layout/railStyles";

const TABS: QuickTab[] = ["recent", "progress", "finished", "all"];

function ageShort(ms: number, now: number): string {
  const minutes = Math.max(0, Math.floor((now - ms) / 60_000));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

function QuickRow({ front, now, onDone }: { front: WorkFront; now: number; onDone: () => void }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  return (
    <li className="flex items-center gap-1 rounded-md px-1.5 py-1 hover:bg-secondary">
      <button
        type="button"
        onClick={() => {
          onDone();
          openWorkFront(front);
        }}
        className="flex min-w-0 flex-1 items-center gap-2 text-left focus-visible:outline-none"
      >
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-medium text-foreground">{front.title || front.key}</span>
          <span className="block truncate text-[11px] text-muted-foreground">
            {t(`work_resume.quick_kind_${front.kind}`)} · {ageShort(front.last_activity_ms, now)}
          </span>
          {front.line && (
            <span className="block truncate text-[11px] text-muted-foreground">
              {front.line.startsWith("reason:")
                ? t(`work_resume.reason_${front.line.slice("reason:".length)}`)
                : front.line}
            </span>
          )}
        </span>
      </button>
      {front.resumable && front.state === "interrupted" && (
        <button
          type="button"
          disabled={busy}
          aria-label={t("work_resume.resume")}
          onClick={async () => {
            setBusy(true);
            try {
              await resumeFront(front.key);
            } finally {
              setBusy(false);
              onDone();
            }
          }}
          className="rounded p-1 text-accent hover:bg-accent/10 disabled:opacity-50"
        >
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
        </button>
      )}
    </li>
  );
}

export function ResumeTile() {
  const t = useT();
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const [count, setCount] = useState(0);
  const [needsYou, setNeedsYou] = useState(false);
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<QuickTab>("recent");
  const [fronts, setFronts] = useState<WorkFront[]>([]);
  const [aiUnavailable, setAiUnavailable] = useState(false);
  const [aiPending, setAiPending] = useState(false);
  const [loading, setLoading] = useState(false);
  const [now] = useState(() => Date.now());
  const popRef = useRef<HTMLDivElement | null>(null);

  const refreshTile = useCallback(() => {
    fetchWorkTile()
      .then((data) => {
        setCount(data.count);
        setNeedsYou(data.needs_you);
      })
      .catch(() => undefined);
  }, []);

  const loadTab = useCallback((which: QuickTab) => {
    setLoading(true);
    fetchWorkQuick(which)
      .then((data) => {
        setFronts(data.fronts);
        setAiUnavailable(Boolean(data.ai_line_unavailable));
        setAiPending(Boolean(data.ai_line_pending));
      })
      .catch(() => {
        setFronts([]);
        setAiUnavailable(false);
        setAiPending(false);
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    refreshTile();
    const timer = window.setInterval(refreshTile, 30_000);
    return () => window.clearInterval(timer);
  }, [refreshTile]);

  useEffect(() => {
    if (open) loadTab(tab);
  }, [open, tab, loadTab]);

  useEffect(() => {
    if (!open || !aiPending) return;
    const timer = window.setInterval(() => loadTab(tab), 2000);
    return () => window.clearInterval(timer);
  }, [open, tab, aiPending, loadTab]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (
        !popRef.current?.contains(event.target as Node) &&
        !buttonRef.current?.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", onPointer, true);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onPointer, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const label = needsYou ? t("work_resume.tile_needs_you") : t("work_resume.tile");
  const aria = count > 0 ? fill(t("work_resume.tile_count"), { count }) : label;

  return (
    <>
      <QuickTooltip content={aria} side="right">
        <button
          ref={buttonRef}
          type="button"
          data-testid="work-resume-tile"
          aria-label={aria}
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={cn(RAIL_BUTTON, "relative")}
        >
          <History aria-hidden strokeWidth={1.75} className={RAIL_GLYPH} />
          {count > 0 && (
            <span
              data-testid="work-resume-tile-count"
              className={cn(
                "absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[10px] font-semibold",
                needsYou ? "bg-primary text-primary-foreground" : "bg-secondary text-foreground ring-1 ring-border",
              )}
            >
              {count > 99 ? "99+" : count}
            </span>
          )}
        </button>
      </QuickTooltip>
      {open &&
        createPortal(
          <div
            ref={popRef}
            role="dialog"
            aria-label={t("work_resume.quick_title")}
            data-testid="work-resume-quick"
            className="fixed z-[90] w-72 rounded-xl border border-border bg-popover p-2 text-popover-foreground shadow-float"
            style={{
              left: Math.min(window.innerWidth - 300, (buttonRef.current?.getBoundingClientRect().right ?? 0) + 8),
              top: Math.max(8, (buttonRef.current?.getBoundingClientRect().top ?? 0) - 8),
            }}
          >
            <div className="mb-1 flex gap-1">
              {TABS.map((which) => (
                <button
                  key={which}
                  type="button"
                  onClick={() => setTab(which)}
                  data-testid={`work-resume-tab-${which}`}
                  className={cn(
                    "rounded-md px-2 py-1 text-[11px] font-medium",
                    tab === which ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/60",
                  )}
                >
                  {t(`work_resume.tab_${which}`)}
                </button>
              ))}
            </div>
            {loading ? (
              <div className="flex justify-center py-4"><Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /></div>
            ) : fronts.length === 0 ? (
              <p className="px-2 py-3 text-xs text-muted-foreground">{t("work_resume.quick_empty")}</p>
            ) : (
              <ul className="max-h-72 overflow-y-auto">
                {fronts.map((front) => (
                  <QuickRow key={front.key} front={front} now={now} onDone={() => { refreshTile(); loadTab(tab); }} />
                ))}
              </ul>
            )}
            {aiUnavailable && (
              <p role="status" className="px-2 py-1 text-[11px] text-muted-foreground">
                {t("work_resume.ai_lines_unavailable")}
              </p>
            )}
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                useEventStore.getState().setActiveSection("work-resume");
              }}
              className="mt-1 flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-xs font-medium text-accent hover:bg-secondary"
            >
              <ListChecks className="h-3.5 w-3.5" />
              {t("work_resume.open_summary")}
            </button>
          </div>,
          document.body,
        )}
    </>
  );
}
