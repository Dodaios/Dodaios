import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowDownToDot, ArrowUpFromDot, Bug, Paperclip, Pause, Play, Redo2, Settings2, Square, Trash2, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import type { DebugAction, DebugFrame, DebugSelection, DebugSession } from "@/lib/debugApi";
import { cn } from "@/lib/utils";
import { useCodeEditorStore } from "@/store/codeEditor";
import { isDebuggablePath, isLive, NO_BREAKPOINTS, useDebugStore } from "@/store/debugSessions";
import { usePanelWorkspace } from "@/store/ideChat";
import { isOutsidePath } from "../../editor/editorApi";
import { ThreadPopover } from "../../threads/ThreadPopover";
import { resolveActiveComposerTarget } from "../browser/browserAnnotations";
import { DebugAttachMenu } from "./DebugAttachMenu";
import { attachDebugContext } from "./debugContext";
import { sessionStatusLabel } from "./debugLabels";
import { DebugVariables } from "./DebugVariables";

const LAUNCH_KEY = "jarvis.agenticIde.debug.launch.v1";

interface LaunchForm {
  program: string;
  args: string;
  runtime: string;
}
const EMPTY_FORM: LaunchForm = { program: "", args: "", runtime: "" };

function storedForms(): Record<string, LaunchForm> {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(LAUNCH_KEY) ?? "{}");
    return parsed && typeof parsed === "object" ? (parsed as Record<string, LaunchForm>) : {};
  } catch {
    return {};
  }
}

function rememberForm(workspaceId: string, form: LaunchForm): void {
  try {
    localStorage.setItem(LAUNCH_KEY, JSON.stringify({ ...storedForms(), [workspaceId]: form }));
  } catch {
    /* storage is blocked: the form lasts until the window closes */
  }
}

/** The file the editor shows, when the debugger can run it. */
function useActiveProgram(workspaceId: string | null): string {
  return useCodeEditorStore((state) => {
    const key = workspaceId ? state.active[workspaceId] : null;
    const path = key ? state.tabs.find((tab) => tab.key === key)?.path : undefined;
    return path && isDebuggablePath(path) && !isOutsidePath(path) ? path : "";
  });
}

const fileName = (path: string) => path.slice(path.replace(/\\/g, "/").lastIndexOf("/") + 1);

function Section({ title, actions, testId, children }: { title: string; actions?: ReactNode; testId: string; children: ReactNode }) {
  return (
    <section data-testid={testId} className="border-t border-border/70">
      <header className="flex items-center justify-between gap-2 px-2 pb-0.5 pt-1.5">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{title}</h3>
        {actions}
      </header>
      {children}
    </section>
  );
}

function IconButton({ label, onClick, disabled, testId, children }: { label: string; onClick: () => void; disabled?: boolean; testId?: string; children: ReactNode }) {
  return (
    <button type="button" aria-label={label} title={label} onClick={onClick} disabled={disabled} data-testid={testId}
      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-35 disabled:hover:bg-transparent">
      {children}
    </button>
  );
}

/** Choose a program and start it under the debugger. */
function LaunchBar({ workspaceId, onProblem }: { workspaceId: string; onProblem: (message: string) => void }) {
  const t = useT();
  const active = useActiveProgram(workspaceId);
  const [form, setForm] = useState<LaunchForm>(() => storedForms()[workspaceId] ?? EMPTY_FORM);
  const [options, setOptions] = useState(false);
  const [starting, setStarting] = useState(false);
  useEffect(() => setForm(storedForms()[workspaceId] ?? EMPTY_FORM), [workspaceId]);

  const typed = form.program.trim();
  const target = typed || active;
  const change = (patch: Partial<LaunchForm>) => setForm((current) => ({ ...current, ...patch }));

  const start = (event: FormEvent) => {
    event.preventDefault();
    if (!target || starting) return;
    const module = /^-m\s+\S/.test(target);
    setStarting(true);
    onProblem("");
    rememberForm(workspaceId, form);
    useDebugStore
      .getState()
      .start({ workspaceId, program: module ? target.replace(/^-m\s+/, "") : target, args: form.args, module, runtime: form.runtime })
      .catch((error: unknown) => onProblem(error instanceof Error ? error.message : String(error)))
      .finally(() => setStarting(false));
  };

  return (
    <form onSubmit={start} className="flex flex-col gap-1.5 px-2 py-2" data-testid="debug-launch">
      <div className="flex items-center gap-1.5">
        <button type="submit" disabled={!target || starting} data-testid="debug-start"
          className="inline-flex h-8 min-w-0 items-center gap-1.5 rounded-md bg-accent px-2.5 text-xs font-medium text-accent-foreground transition-opacity hover:opacity-95 disabled:opacity-45">
          <Play aria-hidden className="h-3.5 w-3.5 shrink-0 fill-current" />
          <span className="truncate">
            {target ? fill(t("ide_side_panel.debug.start_file"), { file: fileName(target) }) : t("ide_side_panel.debug.start")}
          </span>
        </button>
        <span className="flex-1" />
        <IconButton label={t("ide_side_panel.debug.more")} onClick={() => setOptions((value) => !value)} testId="debug-options">
          <Settings2 aria-hidden className={cn("h-3.5 w-3.5", options && "text-accent")} />
        </IconButton>
      </div>
      {options && (
        <div className="flex flex-col gap-1.5">
          {([
            ["program", active || t("ide_side_panel.debug.program_placeholder")],
            ["args", t("ide_side_panel.debug.arguments_placeholder")],
            ["runtime", t("ide_side_panel.debug.runtime_placeholder")],
          ] as const).map(([field, placeholder]) => (
            <label key={field} className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
              {t(`ide_side_panel.debug.${field === "args" ? "arguments" : field}`)}
              <input value={form[field]} onChange={(event) => change({ [field]: event.target.value })} placeholder={placeholder}
                data-testid={`debug-${field}`} spellCheck={false}
                className="h-7 rounded-md border border-border bg-background px-2 font-mono text-[11.5px] text-foreground outline-none placeholder:font-sans placeholder:text-muted-foreground focus:border-border-strong" />
            </label>
          ))}
        </div>
      )}
    </form>
  );
}

/** A running or ended program: what it does, the buttons that steer it, and "Attach to chat". */
function SessionBar({ session, onAttach, onProblem }: { session: DebugSession; onAttach: (selection: DebugSelection) => void; onProblem: (message: string) => void }) {
  const t = useT();
  const anchor = useRef<HTMLButtonElement | null>(null);
  const [menu, setMenu] = useState(false);
  const paused = session.status === "paused";
  const fail = (error: unknown) => onProblem(error instanceof Error ? error.message : String(error));
  const act = (action: DebugAction) => {
    onProblem("");
    void useDebugStore.getState().act(session.id, action).catch(fail);
  };
  const steps: [DebugAction, string, ReactNode][] = [
    ["continue", t("ide_side_panel.debug.continue"), <Play key="c" aria-hidden className="h-3.5 w-3.5" />],
    ["next", t("ide_side_panel.debug.step_over"), <Redo2 key="n" aria-hidden className="h-3.5 w-3.5" />],
    ["step", t("ide_side_panel.debug.step_into"), <ArrowDownToDot key="s" aria-hidden className="h-3.5 w-3.5" />],
    ["out", t("ide_side_panel.debug.step_out"), <ArrowUpFromDot key="o" aria-hidden className="h-3.5 w-3.5" />],
  ];
  return (
    <div className="flex flex-col gap-1 border-t border-border/70 px-2 py-1.5" data-testid="debug-session" data-status={session.status}>
      <div className="flex min-w-0 items-center gap-1.5 text-xs">
        <span aria-hidden className={cn("h-2 w-2 shrink-0 rounded-full",
          paused ? "bg-amber-500" : session.status === "exited" ? "bg-muted-foreground/50" : "bg-emerald-500")} />
        <span className="min-w-0 flex-1 truncate font-medium text-foreground" title={session.label}>{session.label}</span>
        {session.runtime && <span className="shrink-0 text-[11px] text-muted-foreground">{session.runtime}</span>}
      </div>
      {/* On its own line: a long program path must never push the state out of sight. */}
      <p className="pl-3.5 text-xs text-muted-foreground" data-testid="debug-status">{sessionStatusLabel(session, t)}</p>
      {session.pause?.exception && (
        <p className="font-mono text-[11.5px] text-destructive [overflow-wrap:anywhere]" data-testid="debug-exception">
          {session.pause.exception.type}: {session.pause.exception.message}
        </p>
      )}
      {session.error && <p role="alert" className="text-xs text-destructive [overflow-wrap:anywhere]">{session.error}</p>}
      <div className="flex items-center gap-0.5">
        {steps.map(([action, label, icon]) => (
          <IconButton key={action} label={label} disabled={!paused} onClick={() => act(action)} testId={`debug-${action}`}>{icon}</IconButton>
        ))}
        <IconButton label={t("ide_side_panel.debug.pause")} disabled={session.status !== "running"} onClick={() => act("pause")} testId="debug-pause">
          <Pause aria-hidden className="h-3.5 w-3.5" />
        </IconButton>
        {isLive(session) ? (
          <IconButton label={t("ide_side_panel.debug.stop")} testId="debug-stop"
            onClick={() => void useDebugStore.getState().stop(session.id).catch(fail)}>
            <Square aria-hidden className="h-3 w-3 fill-current text-destructive" />
          </IconButton>
        ) : (
          <IconButton label={t("ide_side_panel.debug.dismiss")} testId="debug-dismiss"
            onClick={() => void useDebugStore.getState().dismiss(session.id).catch(fail)}>
            <X aria-hidden className="h-3.5 w-3.5" />
          </IconButton>
        )}
        <span className="flex-1" />
        <button ref={anchor} type="button" disabled={!paused} aria-haspopup="menu" aria-expanded={menu} data-testid="debug-attach"
          title={t("ide_side_panel.debug.attach_title")} onClick={() => setMenu((value) => !value)}
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-border px-2 text-xs text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40 disabled:hover:bg-transparent">
          <Paperclip aria-hidden className="h-3.5 w-3.5" />
          {t("ide_side_panel.debug.attach")}
        </button>
        <ThreadPopover anchor={anchor} open={menu && paused} onClose={() => setMenu(false)} align="end" width={320}
          label={t("ide_side_panel.debug.attach_menu")}>
          <DebugAttachMenu session={session} onPick={(selection) => { setMenu(false); onAttach(selection); }} />
        </ThreadPopover>
      </div>
    </div>
  );
}

function CallStack({ session, frames, selected, onSelect }: { session: DebugSession; frames: DebugFrame[]; selected: number; onSelect: (id: number) => void }) {
  const t = useT();
  const open = (frame: DebugFrame) => {
    onSelect(frame.id);
    if (isOutsidePath(frame.path) || frame.path.startsWith("<")) return;
    useCodeEditorStore.getState().openFile(session.workspace_id, frame.path, { line: frame.line, preview: false });
  };
  return (
    <Section title={t("ide_side_panel.debug.call_stack")} testId="debug-call-stack">
      <ul className="px-1 pb-1">
        {frames.map((frame) => (
          <li key={frame.id}>
            <button type="button" onClick={() => open(frame)} aria-current={frame.id === selected} data-testid="debug-frame"
              className={cn("flex w-full min-w-0 items-baseline gap-2 rounded px-1.5 py-0.5 text-left font-mono text-[11.5px] transition-colors hover:bg-secondary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                frame.id === selected && "bg-secondary text-foreground-strong")}>
              <span className="min-w-0 truncate text-foreground">{frame.name}</span>
              <span className="min-w-0 flex-1 truncate text-right text-muted-foreground" title={frame.path}>{fileName(frame.path)}:{frame.line}</span>
            </button>
          </li>
        ))}
      </ul>
      {(session.pause?.more_frames ?? 0) > 0 && (
        <p className="px-2 pb-1 text-[11px] text-muted-foreground">{fill(t("ide_side_panel.debug.more_frames"), { count: session.pause?.more_frames ?? 0 })}</p>
      )}
    </Section>
  );
}

function Breakpoints({ workspaceId }: { workspaceId: string }) {
  const t = useT();
  const items = useDebugStore((state) => state.breakpoints[workspaceId] ?? NO_BREAKPOINTS);
  const store = useDebugStore.getState();
  return (
    <Section title={t("ide_side_panel.debug.breakpoints")} testId="debug-breakpoints"
      actions={items.length > 0 && (
        <IconButton label={t("ide_side_panel.debug.clear_breakpoints")} onClick={() => store.clearBreakpoints(workspaceId)} testId="debug-clear-breakpoints">
          <Trash2 aria-hidden className="h-3.5 w-3.5" />
        </IconButton>
      )}>
      {items.length === 0 && <p className="px-2 pb-1.5 text-xs text-muted-foreground">{t("ide_side_panel.debug.no_breakpoints")}</p>}
      <ul className="px-1 pb-1">
        {items.map((item) => (
          <li key={`${item.path}:${item.line}`} className="group flex min-w-0 items-center gap-1.5 rounded px-1.5 py-0.5 hover:bg-secondary/40" data-testid="debug-breakpoint">
            <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-destructive" />
            <button type="button" title={item.path}
              onClick={() => useCodeEditorStore.getState().openFile(workspaceId, item.path, { line: item.line, preview: false })}
              className="min-w-0 flex-1 truncate text-left font-mono text-[11.5px] text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {fileName(item.path)}:{item.line}
            </button>
            <button type="button" aria-label={t("ide_side_panel.debug.remove_breakpoint")} title={t("ide_side_panel.debug.remove_breakpoint")}
              onClick={() => store.removeBreakpoint(workspaceId, item.path, item.line)}
              className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground opacity-0 hover:bg-secondary hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100">
              <X aria-hidden className="h-3 w-3" />
            </button>
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** What the program wrote; stays at the newest line unless the reader scrolled up. */
function Output({ session }: { session: DebugSession }) {
  const t = useT();
  const box = useRef<HTMLDivElement | null>(null);
  const pinned = useRef(true);
  const total = session.output.length + session.output_dropped;
  useEffect(() => {
    if (pinned.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [total]);
  return (
    <Section title={t("ide_side_panel.debug.output")} testId="debug-output">
      <div ref={box} onScroll={(event) => { const el = event.currentTarget; pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24; }}
        className="max-h-56 overflow-y-auto px-2 pb-2 font-mono text-[11.5px] leading-[1.45] scrollbar-jarvis">
        {session.output.length === 0 && <p className="font-sans text-xs text-muted-foreground">{t("ide_side_panel.debug.no_output")}</p>}
        {session.output_dropped > 0 && (
          <p className="font-sans text-[11px] text-muted-foreground">{fill(t("ide_side_panel.debug.output_dropped"), { count: session.output_dropped })}</p>
        )}
        {session.output.map((line, index) => (
          <div key={session.output_dropped + index} className={cn("whitespace-pre-wrap [overflow-wrap:anywhere]", line.stream === "stderr" ? "text-destructive" : "text-foreground")}>
            {line.text || " "}
          </div>
        ))}
      </div>
    </Section>
  );
}

/**
 * The side panel's Debug tab: start a Python or Node.js program of the panel's
 * workspace, stop on breakpoints and on errors nothing caught, read the call
 * stack and the variables, and give that state to the coding agent of the open
 * thread ("Attach to chat").
 */
export function DebugTab() {
  const t = useT();
  const workspace = usePanelWorkspace();
  const workspaceId = workspace?.id ?? null;
  // Every session, also one started while the panel showed another workspace:
  // a paused program must not wait out of sight.
  const sessions = useDebugStore((state) => state.sessions);
  const pollError = useDebugStore((state) => state.error);
  const [chosen, setChosen] = useState<string | null>(null);
  const [frameId, setFrameId] = useState(0);
  const [problem, setProblem] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => void useDebugStore.getState().refresh(), []);

  // The chosen one; else the newest running program of this workspace, of any workspace, then the newest run.
  const session = useMemo(() => {
    const newestFirst = [...sessions].reverse();
    return (
      sessions.find((item) => item.id === chosen) ??
      newestFirst.find((item) => isLive(item) && item.workspace_id === workspaceId) ??
      newestFirst.find(isLive) ??
      newestFirst[0] ??
      null
    );
  }, [sessions, chosen, workspaceId]);
  const frames = session?.pause?.frames ?? [];
  const frame = frames.find((item) => item.id === frameId) ?? frames[0] ?? null;
  // Every new stop starts at the innermost frame again.
  const stop = session ? `${session.id}:${session.pause?.seq ?? 0}` : "";
  useEffect(() => setFrameId(0), [stop]);
  useEffect(() => {
    if (!note) return;
    const timer = window.setTimeout(() => setNote(""), 2500);
    return () => window.clearTimeout(timer);
  }, [note]);

  if (!workspaceId) {
    return <p className="p-4 text-sm text-muted-foreground" data-testid="debug-tab">{t("ide_side_panel.debug.no_workspace")}</p>;
  }

  const attach = (selection: DebugSelection) => {
    if (!session) return;
    const target = resolveActiveComposerTarget();
    if (!target) {
      setProblem(t("ide_side_panel.debug.no_composer"));
      return;
    }
    setProblem("");
    attachDebugContext(target, session, selection).then(
      () => setNote(t("ide_side_panel.debug.attached")),
      (error: unknown) => setProblem(error instanceof Error ? error.message : String(error)),
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto text-sm scrollbar-jarvis" data-testid="debug-tab">
      <LaunchBar workspaceId={workspaceId} onProblem={setProblem} />
      {(problem || pollError) && (
        <p role="alert" className="px-2 pb-1.5 text-xs text-destructive [overflow-wrap:anywhere]" data-testid="debug-problem">
          {problem || fill(t("ide_side_panel.debug.poll_failed"), { error: pollError })}
        </p>
      )}
      <p aria-live="polite" className={cn("px-2 text-xs text-emerald-600 dark:text-emerald-400", note ? "pb-1.5" : "h-0 overflow-hidden")} data-testid="debug-note">{note}</p>
      {sessions.length > 1 && (
        <div role="tablist" aria-label={t("ide_side_panel.debug.sessions")} className="flex flex-wrap gap-1 border-t border-border/70 px-2 py-1.5">
          {sessions.map((item) => (
            <button key={item.id} type="button" role="tab" aria-selected={item.id === session?.id} onClick={() => setChosen(item.id)}
              className={cn("inline-flex max-w-full items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] transition-colors",
                item.id === session?.id ? "border-foreground/50 bg-secondary text-foreground" : "border-border text-muted-foreground hover:bg-secondary/60")}>
              <Bug aria-hidden className="h-3 w-3 shrink-0" />
              <span className="truncate">{item.label}</span>
            </button>
          ))}
        </div>
      )}
      {!session && <p className="border-t border-border/70 px-2 py-2 text-xs text-muted-foreground" data-testid="debug-empty">{t("ide_side_panel.debug.empty")}</p>}
      {session && <SessionBar session={session} onAttach={attach} onProblem={setProblem} />}
      {session && frames.length > 0 && <CallStack session={session} frames={frames} selected={frame?.id ?? 0} onSelect={setFrameId} />}
      {session && frame && (
        <Section title={t("ide_side_panel.debug.variables")} testId="debug-variables-section">
          <DebugVariables session={session} frame={frame} onAttach={attach} />
        </Section>
      )}
      <Breakpoints workspaceId={workspaceId} />
      {session && <Output session={session} />}
    </div>
  );
}
