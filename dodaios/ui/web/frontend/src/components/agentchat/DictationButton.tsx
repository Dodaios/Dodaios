/**
 * Composer microphone dictation controls:
 *
 * - `DictationButton`: idle microphone icon, or compact inline control for
 *   narrow composers.
 * - `DictationBar`: full-width inline dictation toolbar that replaces the
 *   composer's bottom pickers while recording:
 *
 *     [ × ]  ·············|||ı|ı|||······||ı||||  [ ■ ]
 *
 *   Cancel (`×`) on the left discards the recording and restores the
 *   pre-dictation text; the scrolling canvas waveform in the center fills the
 *   entire available width and glides right-to-left in lockstep with the live
 *   30 Hz microphone level; Stop (`■`) on the right
 *   commits the dictated text cleanly into the input.
 */
import { memo, useEffect, useRef } from "react";
import { Loader2, Mic, Square, X } from "lucide-react";

import { useT } from "@/i18n";
import { readDictationLevel, sampleDictationHistory } from "@/lib/dictationLevel";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";

/** Width of each vertical bar in CSS px. */
const BAR_WIDTH = 2;
/** Gap between bars in CSS px. */
const BAR_GAP = 2.5;
/** One horizontal scroll step (bar + gap) in CSS px. */
const PITCH_PX = BAR_WIDTH + BAR_GAP;
/** Native 512-sample block duration at 16 kHz. */
const STEP_MS = 32;
/** Resting dot height in CSS px when silent. */
const DOT_HEIGHT = 2;

/** "0:07", "1:42" — mm:ss helper kept for callers/tests. */
export function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

/**
 * Full-width or fixed-width scrolling live audio waveform rendered on a
 * DPR-scaled `<canvas>` in a single `requestAnimationFrame` loop.
 *
 * Zero React re-renders while recording. Silent moments draw a crisp dotted
 * baseline across the entire bar; as soon as the user speaks, symmetric
 * vertical bars enter on the right and glide smoothly to the left.
 */
export const ScrollingWaveform = memo(function ScrollingWaveform({
  className,
}: {
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;
    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      ctx = null;
    }
    if (!ctx) return;

    let width = Math.max(48, container.clientWidth || 160);
    let height = Math.max(16, container.clientHeight || 24);
    let dpr = Math.min(3, window.devicePixelRatio || 1);
    let barSlots = Math.max(8, Math.ceil(width / PITCH_PX) + 2);
    let history = new Float32Array(barSlots);

    const syncSize = () => {
      const nextW = Math.max(48, container.clientWidth || width);
      const nextH = Math.max(16, container.clientHeight || height);
      const nextDpr = Math.min(3, window.devicePixelRatio || 1);
      if (
        nextW === width &&
        nextH === height &&
        nextDpr === dpr &&
        canvas.width === Math.round(nextW * nextDpr)
      ) {
        return;
      }
      width = nextW;
      height = nextH;
      dpr = nextDpr;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      const nextSlots = Math.max(8, Math.ceil(width / PITCH_PX) + 2);
      if (nextSlots !== barSlots) {
        const resized = new Float32Array(nextSlots);
        const copyCount = Math.min(barSlots, nextSlots);
        resized.set(
          history.subarray(barSlots - copyCount),
          nextSlots - copyCount,
        );
        history = resized;
        barSlots = nextSlots;
      }
    };

    syncSize();
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(syncSize) : null;
    ro?.observe(container);

    // Resolve theme-aware ink color once and refresh periodically if theme changes.
    let dotColor = "rgba(148, 163, 184, 0.35)";
    let barColor = "rgba(226, 232, 240, 0.85)";
    const refreshColors = () => {
      const styles = window.getComputedStyle(container);
      const fg = styles.color || "rgb(226, 232, 240)";
      barColor = fg;
      dotColor = fg;
    };
    refreshColors();

    let rafId = 0;
    let stepStart = performance.now();
    let lastFrame = stepStart - STEP_MS;
    let peak = 0;
    let live = 0;
    let colorTick = 0;

    const draw = (offsetFrac: number) => {
      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, width, height);

      const midY = height / 2;
      const maxBarH = Math.max(DOT_HEIGHT + 2, height - 4);
      const shiftX = offsetFrac * PITCH_PX;
      const count = history.length;

      for (let i = 0; i < count; i += 1) {
        // Rightmost slot sits just inside the right edge and glides left.
        const fromRight = count - 1 - i;
        const val = i === count - 1 ? live : (history[i] ?? 0);
        const active = val > 0.025;
        // Silent dots stay still. Only measured peaks scroll into history.
        const x = width - BAR_WIDTH - fromRight * PITCH_PX - (active ? shiftX : 0);
        if (x + BAR_WIDTH < -PITCH_PX || x > width + PITCH_PX) continue;
        const barH = active
          ? Math.max(DOT_HEIGHT + 2, DOT_HEIGHT + (maxBarH - DOT_HEIGHT) * Math.pow(val, 0.85))
          : DOT_HEIGHT;
        const y = midY - barH / 2;
        const r = BAR_WIDTH / 2;

        ctx.globalAlpha = active ? Math.min(0.92, 0.45 + val * 0.5) : 0.28;
        ctx.fillStyle = active ? barColor : dotColor;
        ctx.beginPath();
        if (typeof ctx.roundRect === "function") {
          ctx.roundRect(x, y, BAR_WIDTH, barH, r);
        } else {
          ctx.rect(x, y, BAR_WIDTH, barH);
        }
        ctx.fill();
      }
      ctx.restore();
    };

    const tick = (now: number) => {
      if (!ro) syncSize();
      if (now - lastFrame < 28) {
        rafId = window.requestAnimationFrame(tick);
        return;
      }
      const dt = Math.min(80, Math.max(0, now - lastFrame));
      lastFrame = now;
      colorTick += dt;
      if (colorTick >= 1000) {
        colorTick = 0;
        refreshColors();
      }

      if (sampleDictationHistory(history, now)) {
        live = history[history.length - 1] ?? 0;
        stepStart = now;
        peak = 0;
        draw(0);
        rafId = window.requestAnimationFrame(tick);
        return;
      }
      const level = readDictationLevel(now);
      peak = Math.max(peak, level);

      // Instant attack on the very first syllable, smooth natural release.
      const rate = peak > live ? 0.65 : 0.22;
      live += (peak - live) * (1 - Math.pow(1 - rate, dt / 16.7));
      if (peak === 0 && live < 0.015) live = 0;

      if (now - stepStart > 1000) stepStart = now - STEP_MS;
      while (now - stepStart >= STEP_MS) {
        stepStart += STEP_MS;
        history.copyWithin(0, 1);
        history[history.length - 1] = live;
        peak = level;
      }

      draw((now - stepStart) / STEP_MS);
      rafId = window.requestAnimationFrame(tick);
    };

    draw(0);
    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
    };
  }, []);

  return (
    <div
      ref={containerRef}
      aria-hidden
      data-testid="dictation-waveform"
      className={cn("relative h-6 min-w-0 flex-1 overflow-hidden text-foreground", className)}
      style={{
        maskImage: "linear-gradient(to right, transparent, #000 3%)",
        WebkitMaskImage: "linear-gradient(to right, transparent, #000 3%)",
      }}
    >
      <canvas ref={canvasRef} className="block h-full w-full" />
    </div>
  );
});

function DictationSignal({ compact = false }: { compact?: boolean }) {
  const t = useT();
  const starting = useEventStore((state) => state.dictationCapture === "starting");
  if (starting) {
    return (
      <span data-testid="dictation-starting" className="flex min-w-0 flex-1 items-center gap-2 text-xs">
        <Loader2 className="h-3.5 w-3.5 shrink-0 motion-safe:animate-spin" aria-hidden />
        <span className={compact ? "sr-only" : "truncate"}>{t("chats_view.dictation_starting")}</span>
      </span>
    );
  }
  return (
    <>
      <span className="sr-only">{t("chats_view.dictation_listening")}</span>
      <ScrollingWaveform className={compact ? "h-5 w-24 flex-none" : undefined} />
    </>
  );
}

export interface DictationBarProps {
  dictating: boolean;
  transcribing?: boolean;
  sendQueued?: boolean;
  onStop: () => void;
  onCancel: () => void;
  stopLabel: string;
  className?: string;
}

/**
 * Full-width inline dictation bar for composers (Dodaios + Agentic IDE).
 *
 * Replaces the composer's bottom picker row while recording:
 *   `×` (cancel) | full-width scrolling live waveform | `■` (stop)
 */
export function DictationBar({
  dictating,
  transcribing = false,
  sendQueued = false,
  onStop,
  onCancel,
  stopLabel,
  className,
}: DictationBarProps) {
  const t = useT();
  const cancelLabel = t("chats_view.dictation_cancel");

  if (!dictating && transcribing) {
    return (
      <div
        role="status"
        aria-live="polite"
        data-testid="dictation-transcribing"
        className={cn(
          "flex min-w-0 flex-1 select-none items-center justify-between gap-2",
          "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:duration-150",
          className,
        )}
      >
        <div className="flex items-center gap-2 pl-1 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 shrink-0 motion-safe:animate-spin" aria-hidden />
          <span>
            {t(
              sendQueued
                ? "chats_view.dictation_send_queued"
                : "chats_view.dictation_transcribing",
            )}
          </span>
        </div>
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="dictation-status"
      className={cn(
        "flex min-w-0 flex-1 select-none items-center gap-2.5",
        "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:duration-150",
        className,
      )}
    >
      <button
        type="button"
        data-jarvis-dictation-trigger
        data-testid="dictation-cancel"
        onClick={onCancel}
        aria-label={cancelLabel}
        title={cancelLabel}
        className={cn(
          "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors",
          "hover:bg-secondary hover:text-foreground",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong",
        )}
      >
        <X className="h-4 w-4" aria-hidden />
      </button>

      <DictationSignal />

      <button
        type="button"
        data-jarvis-dictation-trigger
        data-testid="dictation-stop"
        onClick={onStop}
        aria-label={stopLabel}
        title={stopLabel}
        className={cn(
          "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-border-strong/60 bg-secondary text-foreground transition-colors",
          "hover:bg-secondary/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong",
        )}
      >
        <Square className="h-2.5 w-2.5 fill-current" aria-hidden />
      </button>
    </div>
  );
}

export interface DictationButtonProps {
  dictating: boolean;
  /** The microphone is closed and the recording is being transcribed. */
  transcribing?: boolean;
  /** Send was pressed meanwhile: the message goes out when the text is here. */
  sendQueued?: boolean;
  onToggle: () => void;
  /** Optional cancel handler for compact inline recording pills. */
  onCancel?: () => void;
  disabled?: boolean;
  /** Label of the idle button (differs per surface: "Dictate" / "Record"). */
  startLabel: string;
  stopLabel: string;
  /** Corner shape of the idle button, to match its neighbours. */
  shape?: "round" | "square";
  className?: string;
  /**
   * Classes for the idle button only: a size that fits the microphone glyph
   * would crush the wider active control.
   */
  idleClassName?: string;
}

export function DictationButton({
  dictating,
  transcribing = false,
  sendQueued = false,
  onToggle,
  onCancel,
  disabled,
  startLabel,
  stopLabel,
  shape = "square",
  className,
  idleClassName,
}: DictationButtonProps) {
  const t = useT();

  if (!dictating && transcribing) {
    return (
      <div
        role="status"
        aria-live="polite"
        data-testid="dictation-transcribing"
        className={cn(
          "inline-flex h-8 shrink-0 select-none items-center gap-2 whitespace-nowrap rounded-full border border-border bg-secondary px-3 text-xs text-foreground/80",
          "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:duration-150",
          className,
        )}
      >
        <Loader2 className="h-3.5 w-3.5 shrink-0 motion-safe:animate-spin" aria-hidden />
        <span>
          {t(sendQueued ? "chats_view.dictation_send_queued" : "chats_view.dictation_transcribing")}
        </span>
      </div>
    );
  }

  if (!dictating) {
    return (
      <button
        type="button"
        data-jarvis-dictation-trigger
        data-testid="dictation-button"
        onClick={onToggle}
        disabled={disabled}
        aria-label={startLabel}
        title={startLabel}
        className={cn(
          "inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground transition-colors",
          "hover:bg-secondary hover:text-foreground disabled:opacity-50",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong",
          shape === "round" ? "rounded-full" : "rounded-lg",
          className,
          idleClassName,
        )}
      >
        <Mic className="h-4 w-4" aria-hidden />
      </button>
    );
  }

  const cancelLabel = t("chats_view.dictation_cancel");

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="dictation-status"
      className={cn(
        "inline-flex h-8 shrink-0 select-none items-center gap-1.5 rounded-full border border-border-strong/70 bg-secondary/70 px-1.5",
        "motion-safe:animate-in motion-safe:fade-in-0 motion-safe:zoom-in-95 motion-safe:duration-150",
        className,
      )}
    >
      {onCancel && (
        <button
          type="button"
          data-jarvis-dictation-trigger
          data-testid="dictation-cancel"
          onClick={onCancel}
          aria-label={cancelLabel}
          title={cancelLabel}
          className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
      <DictationSignal compact />
      <button
        type="button"
        data-jarvis-dictation-trigger
        data-testid="dictation-stop"
        onClick={onToggle}
        aria-label={stopLabel}
        title={stopLabel}
        className={cn(
          "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-foreground/15 text-foreground transition-colors",
          "hover:bg-foreground/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong",
        )}
      >
        <Square className="h-2.5 w-2.5 fill-current" aria-hidden />
      </button>
    </div>
  );
}
