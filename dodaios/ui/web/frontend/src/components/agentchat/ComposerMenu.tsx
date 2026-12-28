import { useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import {
  Activity, ArrowRightLeft, BookOpen, Bot, Brain, CalendarClock, ChartNoAxesColumn, CircleHelp, CodeXml,
  Cpu, Eraser, FolderGit2, Gauge, GitCommitHorizontal, GitCompare, History, ListChecks,
  MessageCircle, MessagesSquare, Minimize2, PencilLine, Play, Rocket, ScanSearch, Search,
  ShieldCheck, Sparkles, Square, Target, Terminal, TextQuote, Zap, type LucideIcon,
} from "lucide-react";
import { ToolChoiceIcon } from "./ToolChoiceChips";
import { toolIdentityStyle } from "./toolIdentity";
import type { ToolChoice } from "./toolChoices";
import "./composerMenu.css";

// A heading, nine pointer rows and the panel insets fit without clipping the next icon.
const MAX_MENU_HEIGHT = 372;

const glyphs = new Map<string, LucideIcon>([
  ["clear", Eraser], ["handover", ArrowRightLeft], ["model", Cpu], ["effort", Gauge],
  ["plan", ListChecks], ["permissions", ShieldCheck], ["rename", PencilLine], ["status", Activity],
  ["diff", GitCompare], ["compact", Minimize2], ["review", ScanSearch], ["init", FolderGit2],
  ["usage", ChartNoAxesColumn], ["goal", Target], ["btw", MessageCircle], ["ask", MessageCircle], ["help", CircleHelp],
  ["build", CodeXml], ["history", History], ["stop", Square], ["continue", Play],
  ["recap", TextQuote], ["find", Search], ["remember", Brain], ["message", MessagesSquare],
  ["routines", CalendarClock], ["project", FolderGit2], ["agents", Bot], ["skills", BookOpen],
  ["commit", GitCommitHorizontal], ["ship", Rocket], ["effort ultracode", Zap], ["fast", Zap],
]);

export function CommandMark({ name, kind }: { name: string; kind?: string }) {
  const Icon = glyphs.get(name) ?? (kind === "skill" ? Sparkles : kind === "agent" ? Bot : Terminal);
  const colour = Icon === Rocket || Icon === ListChecks ? "text-[hsl(var(--node-motion))]"
    : Icon === ShieldCheck ? "text-success" : Icon === Gauge || Icon === Zap ? "text-[hsl(var(--node-slides))]"
    : Icon === Cpu || Icon === ScanSearch ? "text-[hsl(var(--node-docs))]" : undefined;
  return <Icon className={colour} size={19} strokeWidth={1.7} aria-hidden />;
}

export function ToolMark({ row }: { row: ToolChoice }) {
  return <span className="tool-identity inline-flex" style={toolIdentityStyle(row)}>
    <ToolChoiceIcon row={row} size={18} />
  </span>;
}

export function MenuHeading({ children }: { children: ReactNode }) {
  return <div className="composer-menu-heading" aria-hidden>{children}</div>;
}

/** All composer menus share the same icon column and one inline, ellipsized description. */
export function MenuLine({ icon, name, hint }: { icon: ReactNode; name: string; hint?: string }) {
  return <>
    <span className="composer-menu-icon" aria-hidden>{icon}</span>
    <span className="composer-menu-name">{name}</span>
    {hint && <span className="composer-menu-hint">{hint}</span>}
  </>;
}

/** Keep keyboard focus in the composer while suggestions float outside its scrolling history. */
export function ComposerMenu({ anchorRef, activeIndex, label, testId, trigger, usage, children }: {
  anchorRef: RefObject<HTMLElement | null>;
  activeIndex: number;
  label: string;
  testId: string;
  trigger: string;
  usage?: string;
  children: ReactNode;
}) {
  const id = useId();
  const list = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<CSSProperties | null>(null);

  useLayoutEffect(() => {
    const anchor = anchorRef.current;
    if (!anchor) return;
    const measure = () => {
      const rect = anchor.getBoundingClientRect();
      const width = Math.min(Math.max(rect.width, 300), window.innerWidth - 16);
      const above = rect.top - 16;
      const below = window.innerHeight - rect.bottom - 16;
      const flip = above < 160 && below > above;
      setPosition({
        width,
        left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
        maxHeight: Math.max(64, Math.min(MAX_MENU_HEIGHT, flip ? below : above)),
        ...(flip ? { top: rect.bottom + 8 } : { bottom: window.innerHeight - rect.top + 8 }),
      });
    };
    const onScroll = (event: Event) => {
      if (event.target !== list.current) measure();
    };
    measure();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    observer?.observe(anchor);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", measure);
    };
  }, [anchorRef]);

  useLayoutEffect(() => {
    const panel = list.current;
    if (!panel) return;
    if (activeIndex === 0) panel.scrollTop = 0;
    else panel.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" });
  }, [activeIndex, trigger, position, usage]);

  if (!position) return null;
  return createPortal(
    <div role="listbox" id={id} aria-label={label} data-combobox-panel=""
      aria-describedby={usage ? id + "-usage" : undefined}
      data-trigger={trigger} data-testid={testId} style={position}
      onMouseDown={(event) => event.preventDefault()}
      className="composer-menu pointer-events-auto fixed z-[70] flex flex-col overflow-hidden shadow-float">
      <div ref={list} className="composer-menu-list min-h-0 overflow-y-auto overscroll-contain scrollbar-jarvis">
        {children}
      </div>
      {usage && <div id={id + "-usage"} data-testid={testId + "-usage"}
        className="max-h-16 shrink-0 overflow-y-auto border-t border-border-strong px-4 py-2 font-mono text-sm text-muted-foreground [overflow-wrap:anywhere]">
        {usage}
      </div>}
    </div>,
    anchorRef.current?.closest<HTMLElement>('[role="dialog"]') ?? document.body,
  );
}
