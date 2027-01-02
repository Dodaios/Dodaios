import { Suspense, lazy, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  AlertCircle, AppWindow, ArrowDown, BookOpen, Bot, Check, ChevronRight, Cpu, Database, FileText, Globe,
  Loader2, Monitor, MousePointerClick, Phone, Plug, Settings2, ShieldCheck, Terminal, User, Wrench,
  Zap, type LucideIcon,
} from "lucide-react";

import { formatThoughtDuration } from "@/components/home/TurnSteps";
import { useSpokenCursor } from "@/components/home/useSpokenCursor";
import { ScrollArea } from "@/components/ui/scroll-area";
import { isNearEnd, scrollViewportOf, useStickToBottom } from "@/hooks/useStickToBottom";
import { fill, useT } from "@/i18n";
import type { ThinkingStep } from "@/lib/thinkingSteps";
import { describeToolStep, type ToolFamily } from "@/lib/toolStepLabel";
import { cn } from "@/lib/utils";
import type { CallActivityItem, CallItem, CallTextItem } from "./callConversationItems";

// The Markdown renderer is only needed once the assistant shows a table or code.
const ChatMarkdown = lazy(() =>
  import("@/components/agentchat/ChatMarkdown").then((module) => ({ default: module.ChatMarkdown })),
);

/** For this long after a wheel turn, a touch or a key, a move of the view is the reader's. */
const HAND_MS = 600;

const FAMILY_ICON: Record<ToolFamily, LucideIcon> = {
  wiki: BookOpen,
  wiki_write: BookOpen,
  artifact: FileText,
  skill: Zap,
  skill_create: Zap,
  web: Globe,
  screen: Monitor,
  screen_recall: Monitor,
  control: MousePointerClick,
  navigate: AppWindow,
  app: AppWindow,
  memory: Database,
  memory_update: Database,
  profile: User,
  contact: User,
  call: Phone,
  worker: Bot,
  shell: Terminal,
  model: Cpu,
  mcp_admin: Plug,
  settings: Settings2,
  verify: ShieldCheck,
  mcp: Plug,
  service: Plug,
  other: Wrench,
};

interface StepView {
  Icon: LucideIcon;
  logoUrl?: string;
  label: string;
  detail: string;
  /** The detail is a command or an address: drawn in the code face. */
  mono: boolean;
}

/** "mcp__server__tool" is how some runners name what the trace calls "server/tool". */
function toolName(raw: string): string {
  return raw.trim().replace(/^(?:functions\.|tools\.)/, "").replace(/^mcp__([^_]+)__/, "$1/").replace(/^mcp__/, "");
}

/** One step of a turn as the line the card shows for it. */
export function describeCallStep(step: ThinkingStep, t: (key: string) => string): StepView {
  // A catalogue that has not loaded yet answers with the key itself.
  const said = (key: string, fallback: string) => {
    const text = t(key);
    return text === key ? fallback : text;
  };
  if (step.kind === "tool") {
    const name = toolName(step.detail ?? "");
    if (!name) return { Icon: Wrench, label: said(step.labelKey, ""), detail: "", mono: false };
    const view = describeToolStep(name, step.args);
    return {
      Icon: FAMILY_ICON[view.family],
      logoUrl: view.brand?.logoUrl || undefined,
      label: view.labelKey ? said(view.labelKey, view.label) : view.label,
      detail: view.detail,
      mono: view.family === "shell" || view.family === "verify",
    };
  }
  if (step.kind === "computer") {
    const looking = step.labelKey.endsWith("observe") || step.labelKey.endsWith("uia");
    return { Icon: looking ? Monitor : MousePointerClick, label: said(step.labelKey, ""), detail: step.detail ?? "", mono: false };
  }
  if (step.kind === "worker") {
    return { Icon: Bot, label: said(step.labelKey, ""), detail: step.detail ?? "", mono: false };
  }
  // A note that failed: the one kind of thought or note that gets a row.
  return { Icon: Wrench, label: said(step.labelKey, ""), detail: step.detail ?? "", mono: false };
}

function CallStepRow({ step }: { step: ThinkingStep }) {
  const t = useT();
  const view = describeCallStep(step, t);
  const active = step.status === "active";
  const failed = step.status === "error";
  const why = failed ? step.error : undefined;
  const full = [view.label, view.detail].filter(Boolean).join(" · ");
  return (
    <div
      className="call-step"
      data-testid="call-step"
      data-kind={step.kind}
      data-status={step.status}
      title={why ? `${full}\n${why}` : full}
    >
      <span className="call-step-icon" aria-hidden>
        {view.logoUrl ? <img src={view.logoUrl} alt="" className="h-3.5 w-3.5 rounded-[3px]" /> : <view.Icon className="h-3.5 w-3.5" />}
      </span>
      <span className={cn("call-step-text", active && "live-tool-shine")}>
        <span className="call-step-label">{view.label}</span>
        {view.detail && (
          <>
            <span aria-hidden> · </span>
            <span className={cn("call-step-detail", view.mono && "font-mono text-[12px]")}>{view.detail}</span>
          </>
        )}
      </span>
      <span className="call-step-state">
        {active ? (
          <Loader2 className="call-accent-ink h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
        ) : failed ? (
          <>
            <AlertCircle className="h-3.5 w-3.5" aria-hidden />
            <span>{t(step.denied ? "home.call.step_denied" : "home.call.step_failed")}</span>
          </>
        ) : (
          <Check className="h-3.5 w-3.5" aria-hidden />
        )}
      </span>
    </div>
  );
}

/** The assistant is thinking: three dots and the word, where the next row will stand. */
function CallThinkingRow() {
  const t = useT();
  return (
    <div className="call-step call-thinking" data-testid="call-thinking" role="status">
      <span className="call-think-dots" aria-hidden>
        <span />
        <span />
        <span />
      </span>
      <span className="thinking-shimmer">{t("home.hint_thinking")}</span>
    </div>
  );
}

/**
 * What the assistant did between two sentences, on one line.
 *
 * The card is a few lines tall and belongs to the conversation, so work never
 * stacks in it. While the turn runs there is exactly one line and it changes
 * in place: the step that runs now, the thinking between two steps, or the
 * step just finished while the assistant says something. Once the work is
 * over, one step stays as its line and several become one summary line; a
 * click on that line opens the steps for whoever wants to read them.
 */
function CallActivity({ item }: { item: CallActivityItem }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const total = item.steps.length;

  if (item.live) {
    let running: ThinkingStep | undefined;
    for (let i = total - 1; i >= 0 && !running; i--) {
      if (item.steps[i].status === "active") running = item.steps[i];
    }
    const step = running ?? (item.thinking ? undefined : item.steps[total - 1]);
    return (
      <div className="call-activity" data-testid="call-activity" data-live="true">
        {step ? <CallStepRow key={step.id} step={step} /> : <CallThinkingRow />}
      </div>
    );
  }

  const several = total > 1;
  const failed = item.steps.some((step) => step.status === "error");
  const summary = [
    fill(t("home.call.steps"), { count: total }),
    item.durationMs >= 1000 ? formatThoughtDuration(item.durationMs) : "",
  ].filter(Boolean).join(" · ");
  return (
    <div className="call-activity" data-testid="call-activity" data-live="false">
      {several && (
        <button
          type="button"
          onClick={() => setOpen((shown) => !shown)}
          aria-expanded={open}
          aria-label={`${summary}: ${t(open ? "home.call.steps_hide" : "home.call.steps_show")}`}
          title={t(open ? "home.call.steps_hide" : "home.call.steps_show")}
          data-testid="call-activity-toggle"
          className="call-activity-toggle"
        >
          <ChevronRight className={cn("h-3 w-3 shrink-0 transition-transform duration-150", open && "rotate-90")} aria-hidden />
          <span className="truncate">{summary}</span>
          {failed && <AlertCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden />}
        </button>
      )}
      {(!several || open) && item.steps.map((step) => <CallStepRow key={step.id} step={step} />)}
    </div>
  );
}

/**
 * One thing that was said. The speaker's name stands in its own column on the
 * first line of their turn, so every line of text starts at the same edge.
 * While the voice reads the newest answer, the words already said are in full
 * ink and the rest wait in grey.
 */
function CallLine({ who, item }: { who: string; item: CallTextItem }) {
  const isUser = item.speaker === "user";
  const spoken = useSpokenCursor(item.text, !isUser && item.playbackEligible, item.id) ?? item.estimatedSpokenChars ?? null;
  const reading = !isUser && !item.markdown && spoken !== null;
  const label = item.lead ? (
    <span className="call-line-who" data-who={item.speaker} aria-hidden>
      {who}
    </span>
  ) : null;

  if (item.markdown) {
    return (
      <>
        {label}
        <div className="call-line call-shown" data-testid="transcript-shown" data-who="assistant" data-lead={item.lead ? "true" : undefined}>
          <span className="sr-only">{who}: </span>
          {item.text && <div className="mb-1 text-[13px] font-medium text-foreground">{item.text}</div>}
          <Suspense fallback={<pre className="m-0 whitespace-pre-wrap text-[13px]">{item.markdown}</pre>}>
            <ChatMarkdown text={item.markdown} className="prose prose-sm max-w-none overflow-x-auto dark:prose-invert" />
          </Suspense>
        </div>
      </>
    );
  }

  return (
    <>
      {label}
      <p
        data-testid={item.live ? (isUser ? "transcript-live" : "transcript-live-answer") : "transcript-line"}
        data-who={item.speaker}
        data-lead={item.lead ? "true" : undefined}
        className={cn(
          "call-line m-0 whitespace-pre-wrap [overflow-wrap:anywhere]",
          isUser ? "text-foreground-secondary" : "text-foreground",
          item.live && !reading && "opacity-85",
        )}
      >
        <span className="sr-only">{who}: </span>
        {reading ? (
          <>
            <span className="text-foreground" data-testid="spoken-part">
              {item.text.slice(0, spoken)}
            </span>
            {item.current && spoken < item.text.length && (
              <span data-spoken-caret="true" className="inline-block h-[1em] w-0 align-baseline" aria-hidden />
            )}
            <span className="text-muted-foreground/55 transition-colors duration-150" data-testid="unspoken-part">
              {item.text.slice(spoken)}
            </span>
          </>
        ) : (
          item.text
        )}
        {item.live && !reading && (
          <span
            className="call-accent-ink ml-1 inline-block h-[0.95em] w-0.5 translate-y-0.5 animate-pulse bg-current motion-reduce:animate-none"
            aria-hidden
          />
        )}
      </p>
    </>
  );
}

/**
 * The call card's body: the whole conversation of the call in a card that
 * keeps its size. The newest line stands at the bottom and what came before
 * leaves through the top edge; scrolling up brings it back.
 *
 * Three rules decide where the view stands:
 *   - a new row takes the view to the end, as in any conversation;
 *   - while the voice reads a long answer, the view keeps the word being said
 *     in sight instead of the end of the text;
 *   - a reader who moved the view by hand keeps their place, and a button
 *     takes them back to the newest line.
 */
export function CallConversation({ items, you, name }: { items: CallItem[]; you: string; name: string }) {
  const t = useT();
  const { rootRef, contentRef, follow, snapToEnd, jumpToEnd } = useStickToBottom();
  const scrollRootRef = useRef<HTMLElement | null>(null);
  const attachScrollRoot = useCallback(
    (node: HTMLElement | null) => {
      scrollRootRef.current = node;
      rootRef(node);
    },
    [rootRef],
  );

  // The reader is reading further up. Only a move made by hand counts: the
  // view also leaves the end by itself while it follows the word being said.
  const awayRef = useRef(false);
  const [away, setAway] = useState(false);
  useEffect(() => {
    const root = scrollRootRef.current;
    const viewport = scrollViewportOf(root);
    if (!root || !viewport) return;
    let handAt = Number.NEGATIVE_INFINITY;
    let held = false;
    const byHand = () => {
      handAt = performance.now();
    };
    const press = () => {
      held = true;
      byHand();
    };
    const lift = () => {
      held = false;
    };
    const onScroll = () => {
      const near = isNearEnd(viewport.scrollTop, viewport.scrollHeight, viewport.clientHeight);
      const next = !near && (awayRef.current || held || performance.now() - handAt < HAND_MS);
      if (next === awayRef.current) return;
      awayRef.current = next;
      setAway(next);
    };
    const handEvents = ["wheel", "touchmove", "keydown"] as const;
    for (const event of handEvents) root.addEventListener(event, byHand, { passive: true });
    root.addEventListener("pointerdown", press, { passive: true });
    window.addEventListener("pointerup", lift, { passive: true });
    window.addEventListener("pointercancel", lift, { passive: true });
    viewport.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      for (const event of handEvents) root.removeEventListener(event, byHand);
      root.removeEventListener("pointerdown", press);
      window.removeEventListener("pointerup", lift);
      window.removeEventListener("pointercancel", lift);
      viewport.removeEventListener("scroll", onScroll);
    };
  }, []);

  const tailId = items[items.length - 1]?.id ?? "";
  useLayoutEffect(() => {
    if (!awayRef.current) snapToEnd();
  }, [tailId, snapToEnd]);

  useLayoutEffect(() => {
    if (awayRef.current) return;
    const root = scrollRootRef.current;
    const caret = root?.querySelector("[data-spoken-caret='true']") as HTMLElement | null;
    const viewport = scrollViewportOf(root);
    if (caret && viewport && viewport.scrollHeight > viewport.clientHeight + 2) {
      const viewRect = viewport.getBoundingClientRect();
      const caretRect = caret.getBoundingClientRect();
      const relTop = caretRect.top - viewRect.top;
      const relBottom = caretRect.bottom - viewRect.top;
      const topMargin = 24;
      const bottomMargin = Math.min(48, viewport.clientHeight * 0.35);
      if (relTop < topMargin || relBottom > viewport.clientHeight - bottomMargin) {
        const targetTop = viewport.scrollTop + relTop - viewport.clientHeight * 0.38;
        viewport.scrollTop = Math.max(0, Math.min(viewport.scrollHeight - viewport.clientHeight, targetTop));
      }
      return;
    }
    follow();
  }, [follow, items]);

  const toNewest = () => {
    awayRef.current = false;
    setAway(false);
    jumpToEnd();
  };

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <ScrollArea ref={attachScrollRoot} className="call-transcript-scroll relative min-h-0 flex-1" data-testid="call-transcript">
        <div ref={contentRef} className="call-conversation" role="log" aria-live="polite">
          {/* Both names, unseen: the name column is as wide as the longer one
              from the first line on, so the text never shifts sideways when
              the other speaker joins. */}
          <span className="call-who-sizer" aria-hidden>
            <span>{you}</span>
            <span>{name}</span>
          </span>
          {items.map((item) =>
            item.kind === "text" ? (
              <CallLine key={item.id} who={item.speaker === "user" ? you : name} item={item} />
            ) : (
              <CallActivity key={item.id} item={item} />
            ),
          )}
        </div>
      </ScrollArea>
      {away && (
        <button
          type="button"
          onClick={toNewest}
          data-testid="call-scroll-end"
          aria-label={t("home.transcript_to_end")}
          title={t("home.transcript_to_end")}
          className="call-jump"
        >
          <ArrowDown className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}
