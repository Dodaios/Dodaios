/** The operator's arrow. The hand on the physical mouse follows the same moves. */
import { useEffect, useRef } from "react";
import type { LiveDesk, Move } from "./contract";
import { elapsed, liveUntil, pageAt, studioTime, travel } from "./playback";
import { spots } from "./spots";

const PLACES = [
  '[data-testid="code-editor-surface"]',
  "[data-shell-input]",
  "[data-search-input]",
  "[data-opened-file]",
];
type Point = { x: number; y: number };

function target(live: LiveDesk, move: Move, ms: number): Point | null {
  const [, , place, block, offset] = move;
  const edit = live.edit;
  if (place === 0 && edit && !live.step && spots.locate && edit.start === live.start) {
    // Blocks above this one may already have a different length.
    const page = pageAt(edit, [], ms);
    let start = 0;
    for (let i = 0; i < block; i++) {
      const hunk = edit.hunks[i];
      const done = edit.keys.some(([at, index]) => index === i && at <= ms);
      if (done && hunk.drop) continue;
      start += (done ? hunk.old.length - hunk.remove + hunk.text.length : hunk.old.length) + 1;
    }
    const at = spots.locate(Math.min(page.source.length, start + offset));
    if (at) return at;
  }
  const box = document.querySelector(PLACES[place])?.getBoundingClientRect();
  if (!box) return null;
  const inset = place === 0 ? 0.42 : 0.3;
  return { x: box.left + box.width * inset, y: box.top + box.height * (place === 0 ? 0.35 : 0.55) };
}

export function Pointer({ live }: { live: LiveDesk }) {
  const arrow = useRef<HTMLDivElement>(null);
  // The arrow rests where the last step left it, in unscaled desk pixels.
  const rest = useRef<Point>({ x: 1500, y: 420 });
  useEffect(() => {
    let frame = 0;
    let index = -1;
    let from = rest.current;
    const until = liveUntil(live);
    const place = (point: Point, down: boolean) => {
      rest.current = point;
      if (arrow.current)
        arrow.current.style.transform =
          `translate(${point.x.toFixed(1)}px,${point.y.toFixed(1)}px)` + (down ? " scale(.86)" : "");
    };
    const tick = () => {
      const root = document.getElementById("desk")?.getBoundingClientRect();
      const scale = root && root.width ? root.width / 2480 : 1;
      const ms = elapsed(live.start ?? 0);
      let current = -1;
      live.moves.forEach((move, i) => {
        if (ms >= move[0]) current = i;
      });
      if (current >= 0) {
        const move = live.moves[current];
        if (current !== index) {
          index = current;
          from = rest.current;
        }
        const goal = target(live, move, ms);
        const share = travel(move, ms);
        if (goal && share > 0 && (share < 1 || ms - move[1] < 240)) {
          const x = (goal.x - (root?.left ?? 0)) / scale;
          const y = (goal.y - (root?.top ?? 0)) / scale;
          const down =
            move[5] === 1 ? ms > move[1] + 50 && ms < move[1] + 140 : move[5] === 3 && share < 1;
          place({ x: from.x + (x - from.x) * share, y: from.y + (y - from.y) * share }, down);
        }
      }
      if (studioTime() < until) frame = requestAnimationFrame(tick);
    };
    place(rest.current, false);
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [live]);
  return (
    <div ref={arrow} data-pointer="" aria-hidden="true">
      <svg viewBox="0 0 18 26" width="18" height="26">
        <path
          d="M1 1v19.5l4.6-4.4 2.9 6.9 3.2-1.4-2.9-6.7h6.4Z"
          fill="#fff"
          stroke="#111"
          strokeWidth="1.3"
        />
      </svg>
    </div>
  );
}
