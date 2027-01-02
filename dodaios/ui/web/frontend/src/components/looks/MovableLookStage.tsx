/**
 * Host-managed movable & mouse-wheel-resizable stage container for an active
 * Community Look on `VoiceStage`.
 *
 * When the built-in orb (`VoiceGlow`) is active, this renders `children`
 * untouched. When a Community Look is active, Dodaios wraps its sandboxed
 * `<LookFrame>` in a container the user can freely drag and resize with the
 * mouse wheel, while keeping the rest of the stage clickable/scrollable and
 * keeping the look iframe itself `pointer-events-none`.
 */
import {
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type WheelEvent as ReactWheelEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { RotateCcw } from "lucide-react";
import { LookFrame } from "@/components/looks/LookFrame";
import { LookSettingsPopover } from "@/components/looks/LookSettingsPanel";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { VoiceState } from "@/store/events";
import { useActiveLook, useLooksStore } from "@/store/looks";

const STORAGE_KEY = "dodaios.voiceStageLookPlacement";
export const DEFAULT_STAGE_LOOK_SIZE = 280;
export const MIN_STAGE_LOOK_SIZE = 120;
export const MAX_STAGE_LOOK_SIZE = 560;
const WHEEL_STEP_PX = 16;
const MIN_VISIBLE_PX = 64;

export interface StageLookPlacement {
  /** Horizontal offset from the stage's left edge, or null for centered. */
  x: number | null;
  /** Vertical offset from the stage's top edge, or null for bottom-anchored. */
  y: number | null;
  size: number;
}

function clampSize(size: number, stageWidth?: number, stageHeight?: number): number {
  const bound =
    stageWidth && stageHeight
      ? Math.max(MIN_STAGE_LOOK_SIZE, Math.min(MAX_STAGE_LOOK_SIZE, stageWidth - 24, stageHeight - 24))
      : MAX_STAGE_LOOK_SIZE;
  return Math.round(Math.min(Math.max(size, MIN_STAGE_LOOK_SIZE), bound));
}

function clampPosition(
  x: number,
  y: number,
  size: number,
  stageWidth: number,
  stageHeight: number,
): { x: number; y: number } {
  const minX = MIN_VISIBLE_PX - size;
  const maxX = Math.max(minX, stageWidth - MIN_VISIBLE_PX);
  const minY = 0;
  const maxY = Math.max(minY, stageHeight - MIN_VISIBLE_PX);
  return {
    x: Math.round(Math.min(Math.max(x, minX), maxX)),
    y: Math.round(Math.min(Math.max(y, minY), maxY)),
  };
}

function readPlacement(): StageLookPlacement {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { x: null, y: null, size: DEFAULT_STAGE_LOOK_SIZE };
    const parsed = JSON.parse(raw) as Partial<StageLookPlacement>;
    const size =
      typeof parsed.size === "number" && Number.isFinite(parsed.size)
        ? clampSize(parsed.size)
        : DEFAULT_STAGE_LOOK_SIZE;
    const x = typeof parsed.x === "number" && Number.isFinite(parsed.x) ? parsed.x : null;
    const y = typeof parsed.y === "number" && Number.isFinite(parsed.y) ? parsed.y : null;
    return { x, y, size };
  } catch {
    return { x: null, y: null, size: DEFAULT_STAGE_LOOK_SIZE };
  }
}

function writePlacement(placement: StageLookPlacement): void {
  try {
    if (
      placement.x === null &&
      placement.y === null &&
      placement.size === DEFAULT_STAGE_LOOK_SIZE
    ) {
      window.localStorage.removeItem(STORAGE_KEY);
    } else {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(placement));
    }
  } catch {
    /* private mode — placement simply resets on reload */
  }
}

export function MovableLookStage({
  state,
  children,
}: {
  state: VoiceState;
  children: ReactNode;
}) {
  const t = useT();
  const look = useActiveLook();
  const markFailed = useLooksStore((s) => s.markFailed);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [placement, setPlacement] = useState<StageLookPlacement>(() => readPlacement());
  const [dragging, setDragging] = useState(false);

  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
  } | null>(null);

  const stageRect = useCallback(() => {
    const el = stageRef.current?.parentElement;
    if (!el) return { width: window.innerWidth, height: window.innerHeight };
    const rect = el.getBoundingClientRect();
    return {
      width: rect.width || window.innerWidth,
      height: rect.height || window.innerHeight,
    };
  }, []);

  useEffect(() => {
    if (!look) return;
    writePlacement(placement);
  }, [look, placement]);

  useEffect(() => {
    if (!look) return;
    const onResize = () => {
      const { width, height } = stageRect();
      setPlacement((prev) => {
        const size = clampSize(prev.size, width, height);
        if (prev.x === null || prev.y === null) {
          return size === prev.size ? prev : { ...prev, size };
        }
        const clamped = clampPosition(prev.x, prev.y, size, width, height);
        return { x: clamped.x, y: clamped.y, size };
      });
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [look, stageRect]);

  const resetPlacement = useCallback(() => {
    setPlacement({ x: null, y: null, size: DEFAULT_STAGE_LOOK_SIZE });
  }, []);

  const handlePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      if ((event.target as HTMLElement).closest("[data-no-drag]")) return;
      const { width, height } = stageRect();
      const originX =
        placement.x !== null ? placement.x : Math.round((width - placement.size) / 2);
      const originY =
        placement.y !== null ? placement.y : Math.max(0, Math.round(height - placement.size - 24));
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        originX,
        originY,
      };
      setDragging(true);
      event.currentTarget.setPointerCapture?.(event.pointerId);
    },
    [placement, stageRect],
  );

  const handlePointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      if (!drag || event.pointerId !== drag.pointerId) return;
      const { width, height } = stageRect();
      const next = clampPosition(
        drag.originX + (event.clientX - drag.startX),
        drag.originY + (event.clientY - drag.startY),
        placement.size,
        width,
        height,
      );
      setPlacement((prev) => ({ ...prev, x: next.x, y: next.y }));
    },
    [placement.size, stageRect],
  );

  const handlePointerEnd = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || event.pointerId !== drag.pointerId) return;
    dragRef.current = null;
    setDragging(false);
  }, []);

  const handleWheel = useCallback(
    (event: ReactWheelEvent<HTMLDivElement>) => {
      if ((event.target as HTMLElement).closest("[data-no-drag]")) return;
      if (event.deltaY === 0) return;
      event.preventDefault();
      event.stopPropagation();
      const delta = event.deltaY < 0 ? WHEEL_STEP_PX : -WHEEL_STEP_PX;
      const { width, height } = stageRect();
      setPlacement((prev) => {
        const nextSize = clampSize(prev.size + delta, width, height);
        if (nextSize === prev.size) return prev;
        if (prev.x === null || prev.y === null) return { ...prev, size: nextSize };
        // Keep the visual centered around its previous midpoint while resizing.
        const shift = (prev.size - nextSize) / 2;
        const clamped = clampPosition(prev.x + shift, prev.y + shift, nextSize, width, height);
        return { x: clamped.x, y: clamped.y, size: nextSize };
      });
    },
    [stageRect],
  );

  if (!look) return <>{children}</>;

  const isCustomPlacement =
    placement.x !== null || placement.y !== null || placement.size !== DEFAULT_STAGE_LOOK_SIZE;
  const hasSettings = (look.settings ?? []).length > 0;
  const positionStyle =
    placement.x !== null && placement.y !== null
      ? { left: placement.x, top: placement.y, width: placement.size, height: placement.size }
      : {
          left: "50%",
          bottom: 24,
          transform: "translateX(-50%)",
          width: placement.size,
          height: placement.size,
        };

  return (
    <div
      ref={stageRef}
      data-testid="movable-look-stage"
      title={t("settings_view.look.drag_resize_hint")}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerEnd}
      onPointerCancel={handlePointerEnd}
      onWheel={handleWheel}
      style={positionStyle}
      className={cn(
        "group pointer-events-auto absolute z-20 select-none touch-none",
        dragging ? "cursor-grabbing" : "cursor-grab",
      )}
    >
      <LookFrame
        key={look.id}
        look={look}
        state={state}
        onFail={() => markFailed(look.id)}
        className="h-full w-full"
      />
      {(hasSettings || isCustomPlacement) && (
        <div
          data-no-drag
          className={cn(
            "pointer-events-auto absolute right-1 top-1 flex items-center gap-1 rounded-full",
            "border border-border/70 bg-card/85 p-1 backdrop-blur-md transition-opacity",
            "opacity-0 group-hover:opacity-100 focus-within:opacity-100",
          )}
        >
          {isCustomPlacement && (
            <button
              type="button"
              data-no-drag
              data-testid="look-stage-reset"
              onClick={resetPlacement}
              title={t("settings_view.look.reset_placement")}
              aria-label={t("settings_view.look.reset_placement")}
              className="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
          {hasSettings && (
            <LookSettingsPopover
              look={look}
              canResetPlacement={isCustomPlacement}
              onResetPlacement={resetPlacement}
              buttonClassName="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              panelClassName="right-0 top-full mt-2"
            />
          )}
        </div>
      )}
    </div>
  );
}
