import { createContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Call } from "@/components/agentchat/traceEntries";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { Elapsed } from "../Elapsed";
import "./threadCall.css";

/** When the running turn of a voice call began; null for every other turn. */
export const CallTurnSince = createContext<number | null>(null);

/** `orbit`: thinks or runs something. `square`: reads and searches. `pulse`: others work for it. */
export type Figure = "orbit" | "square" | "pulse";

export function figureOf(kind: Call["kind"] | undefined): Figure {
  return kind === "read" || kind === "search" || kind === "list" || kind === "web" || kind === "image" ? "square" : "orbit";
}

/** One figure turns into the next through a single dot in the middle. */
const THROUGH_MS = 420;

export function CallGlyph({ figure }: { figure: Figure }) {
  const [shown, setShown] = useState<Figure | "dot">("dot");
  useEffect(() => {
    setShown("dot");
    const timer = window.setTimeout(() => setShown(figure), THROUGH_MS);
    return () => window.clearTimeout(timer);
  }, [figure]);
  return <span aria-hidden className="call-glyph" data-figure={shown}><i /><i /><i /><i /></span>;
}

const still = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? true;

/** Words that change in place: the old ones leave upward, the new ones follow, and what stands behind slides along. */
export function SwapLabel({ text, live }: { text: string; live: boolean }) {
  const box = useRef<HTMLSpanElement | null>(null);
  const before = useRef({ text, width: 0 });
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const width = el.getBoundingClientRect().width;
    const last = before.current;
    before.current = { text, width };
    if (last.text === text || !last.width || !el.animate || still()) return;
    const old = document.createElement("span");
    old.textContent = last.text;
    old.className = "call-label-old";
    el.append(old);
    old.animate([{ opacity: 1 }, { opacity: 0, transform: "translateY(-2.5px)" }], { duration: 60, fill: "forwards" }).onfinish = () => old.remove();
    el.dataset.swapping = "";
    el.animate([{ width: `${last.width}px` }, { width: `${width}px` }], { duration: 180, easing: "cubic-bezier(0.2, 0, 0, 1)" }).onfinish = () => delete el.dataset.swapping;
    el.firstElementChild?.animate([{ opacity: 0, transform: "translateY(3px)" }, { opacity: 1, transform: "none" }], { duration: 130, delay: 40, fill: "backwards" });
    return () => old.remove();
  }, [text]);
  return <span ref={box} className="call-label"><span key={text} className={cn("block truncate", live && "call-shine")}>{text}</span></span>;
}

/**
 * A line of work during a call: a glyph that tells the kind of work, the step
 * in words, and the seconds of the turn. When the work is over the glyph and
 * the seconds leave and the line folds into its summary.
 */
export function CallWork({ label, figure, live, since }: { label: string; figure: Figure; live: boolean; since: number }) {
  return <span className="flex min-w-0 items-center">
    <span className="call-glyph-slot" data-live={live || undefined}><CallGlyph figure={figure} /></span>
    <SwapLabel text={label} live={live} />
    {live && <span className="ml-2 shrink-0 text-[13px]"><Elapsed since={since} /></span>}
  </span>;
}

/** The running turn of a call while its next step has no name yet. */
export function CallThinking({ since, figure = "orbit" }: { since: number; figure?: Figure }) {
  return <p className="m-0 text-[15px] leading-[21px] text-muted-foreground" data-testid="thread-call-thinking">
    <CallWork label={useT()("thread_turn.thinking")} figure={figure} live since={since} />
  </p>;
}
