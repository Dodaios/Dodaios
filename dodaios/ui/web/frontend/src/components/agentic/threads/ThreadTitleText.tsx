import { useEffect, useState } from "react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import { isThreadTitlePending, threadTitle } from "./threadModel";
import {
  CARET_LINGER_MS,
  observeThreadTitle,
  revealedCharCount,
  type TitleReveal,
} from "./threadTitleReveal";

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function clockNow(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

export interface ThreadTitleTextProps {
  session: Pick<AgentChatSession, "session_id" | "title" | "cli_title" | "title_pending" | "running" | "message_count">;
  className?: string;
  testId?: string;
}

/**
 * Renders a coding thread's title across all coding agents:
 * - While waiting for the agent's native title, shows a sleek rounded skeleton
 *   bar instead of raw prompt text.
 * - The moment the native `cli_title` arrives, reveals it once with a brisk,
 *   understated hand-typed effect and a slim fading caret.
 */
export function ThreadTitleText({ session, className, testId }: ThreadTitleTextProps) {
  const fullTitle = threadTitle(session);
  const pending = isThreadTitlePending(session);
  const reducedMotion = prefersReducedMotion();
  const reveal: TitleReveal | null = reducedMotion
    ? null
    : observeThreadTitle(session.session_id, session.cli_title);

  const [, setTick] = useState(0);

  useEffect(() => {
    if (!reveal) return;
    let rafId = 0;
    let active = true;
    const totalMs = reveal.durationMs + CARET_LINGER_MS;
    const step = () => {
      if (!active) return;
      const elapsed = clockNow() - reveal.startedAt;
      setTick((n) => n + 1);
      if (elapsed < totalMs) {
        rafId = window.requestAnimationFrame(step);
      }
    };
    rafId = window.requestAnimationFrame(step);
    return () => {
      active = false;
      window.cancelAnimationFrame(rafId);
    };
  }, [reveal?.startedAt, reveal?.title, reveal?.durationMs]);

  if (reveal) {
    const elapsed = Math.max(0, clockNow() - reveal.startedAt);
    const chars = Array.from(reveal.title);
    const shownCount = revealedCharCount(reveal.title, elapsed, reveal.durationMs);
    const typingDone = elapsed >= reveal.durationMs;
    const caretVisible = elapsed < reveal.durationMs + CARET_LINGER_MS;

    if (caretVisible) {
      return (
        <span
          data-testid={testId}
          title={fullTitle}
          aria-label={fullTitle}
          data-title-state="typing"
          className={cn("truncate", className)}
        >
          <span aria-hidden="true">
            {chars.slice(0, shownCount).join("")}
            <span
              className={cn("thread-title-caret", typingDone && "thread-title-caret-done")}
            />
          </span>
        </span>
      );
    }
  }

  if (pending) {
    return (
      <span
        data-testid={testId}
        title={fullTitle}
        aria-label={fullTitle}
        data-title-state="pending"
        className={cn("inline-flex min-w-0 items-center", className)}
      >
        <span aria-hidden="true" className="thread-title-skeleton" />
      </span>
    );
  }

  return (
    <span data-testid={testId} title={fullTitle} className={cn("truncate", className)}>
      {fullTitle}
    </span>
  );
}
