import {
  Columns2,
  FilePlus,
  Files,
  FolderOpen,
  FolderPlus,
  Maximize2,
  Minus,
  Plus,
  RefreshCw,
  Search,
  SquareTerminal,
  X,
  Box,
  Image,
  Check,
  OctagonX,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { useT, fill, useDesk } from "./i18n";

const control =
  "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground";
const fileRow = "flex h-7 min-w-0 items-center gap-1.5 pr-3 text-[13px]";
function DeskTerminal() {
  const d = useDesk(),
    t = useT(),
    words = d.words;
  const title = fill(t("ide_threads.terminal_n"), { number: 1 });
  const command = d.shell === "Shell" ? "" : d.shell;
  const history = d.terminal?.length
    ? d.terminal.slice(-6)
    : command
      ? [{ label: command, state: d.shellState, stamp: "", exit: undefined }]
      : [];
  const busy = history.some((entry) => entry.state === "running");
  // This is the visible part of a terminal. No protocol to launch a process,
  // send input, echo an argument, project the environment or replay stdout.
  return (
    <section
      aria-label={t("ide_threads.terminal")}
      data-testid="thread-terminal-drawer"
      className="relative flex h-[280px] shrink-0 flex-col border-t border-border bg-background"
    >
      <div className="flex h-9 shrink-0 items-center gap-1 border-b border-border px-2">
        <div role="tablist" className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
          <div className="group/tab flex h-7 shrink-0 items-center gap-1.5 rounded-md bg-secondary pl-2 pr-1 text-xs text-foreground">
            <button className="flex items-center gap-1.5">
              <SquareTerminal className="h-3.5 w-3.5" />
              <span className="max-w-[160px] truncate">{title}</span>
            </button>
            <button className="rounded p-0.5 opacity-60">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <button className={control}>
            <Plus className="h-4 w-4" />
          </button>
        </div>
      </div>
      <div className="relative min-h-0 flex-1 overflow-hidden p-2.5 font-mono text-[13px] leading-5 text-foreground">
        {history.map((entry, i) => (
          <div className="flex min-w-0 items-center gap-2 leading-6" key={i}>
            <span className="max-w-[30%] truncate text-accent">{d.project}</span>
            <span className="text-muted-foreground">&gt;</span>
            <span className="min-w-0 truncate">{entry.label}</span>
            {entry.state === "running" && <span className="h-[17px] w-[7px] bg-foreground/75" />}
            <span className="ml-auto flex shrink-0 items-center gap-2 text-[11px] text-muted-foreground">
              {entry.exit !== undefined && <span>exit {entry.exit}</span>}
              {entry.state === "error" ? (
                <OctagonX className="h-3.5 w-3.5 text-destructive" />
              ) : entry.state === "done" ? (
                <Check className="h-3.5 w-3.5 text-success" />
              ) : (
                <span>{words[entry.state]}</span>
              )}
              {entry.stamp && <time>{entry.stamp}</time>}
            </span>
          </div>
        ))}
        {(d.passed > 0 || d.failed > 0) && (
          <div className="mt-1 flex items-center gap-3 text-muted-foreground">
            <span>{words.checks}</span>
            <span className="text-success">
              {d.passed} {words.done}
            </span>
            {d.failed > 0 && (
              <span className="text-destructive">
                {d.failed} {words.error}
              </span>
            )}
          </div>
        )}
        {!busy && (
          <div data-testid="terminal-prompt" className="mt-2 flex items-center gap-2">
            <span className="max-w-[45%] truncate text-accent">{d.project}</span>
            <span className="text-muted-foreground">&gt;</span>
            <span className="h-4 w-[7px] bg-foreground/80" />
          </div>
        )}
      </div>
    </section>
  );
}

export function Inspector() {
  const d = useDesk(),
    t = useT(),
    output = d.product;
  const Tab = output ? (output.paper ? Image : Box) : Files;
  const name = output
    ? output.paper
      ? d.words.artwork
      : d.words.viewport
    : t("ide_side_panel.tabs.files");
  const paths = d.edit?.paths ?? [];
  return (
    <div
      data-testid="ide-side-panel"
      className="flex h-full min-h-0 flex-col overflow-hidden border-l border-border bg-card/40"
    >
      <div className="flex h-11 shrink-0 items-center gap-1 border-b border-border/60 px-2">
        <div role="tablist" className="flex min-w-0 items-center gap-1">
          <div className="group/tab flex h-8 min-w-0 shrink-0 touch-none select-none items-center gap-1 rounded-lg bg-secondary pl-2.5 pr-1 text-sm text-foreground">
            <button className="flex min-w-0 items-center gap-1.5">
              <Tab className="h-4 w-4 shrink-0" />
              <span className="truncate font-medium">{name}</span>
            </button>
            <button className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted-foreground">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
        <button className={control}>
          <Plus className="h-4 w-4" />
        </button>
        <div className="ml-auto flex items-center gap-1 text-muted-foreground">
          {[Columns2, Maximize2, Minus].map((Icon, i) => (
            <button key={i} className={control}>
              <Icon className="h-4 w-4" />
            </button>
          ))}
        </div>
      </div>
      {d.vacant ? (
        <p data-testid="no-workspace" className="px-4 py-3 text-sm text-muted-foreground">
          {t("ide_side_panel.explorer.no_workspace")}
        </p>
      ) : output ? (
        <div className="relative min-h-0 flex-1 bg-background">
          {/* A 560 x 315 native GPU inset at logical (20, 92) on this display. */}
          <div
            data-workpiece=""
            className="absolute bg-background"
            style={{ left: 19, top: 16, width: 560, height: 315 }}
          />
          <div
            className="absolute flex items-center justify-between font-mono text-xs text-muted-foreground"
            style={{ left: 19, right: 20, top: 341 }}
          >
            <span>{output.format}</span>
            <span>
              {output.paper
                ? output.width + " × " + output.height + " px"
                : new Intl.NumberFormat(d.lang).format(output.triangles) + " " + d.words.triangles}
            </span>
          </div>
        </div>
      ) : (
        <section data-testid="ide-explorer" className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="shrink-0 space-y-2 border-b border-border/60 px-3 pb-2.5 pt-3">
            <div className="flex items-center gap-1.5">
              <FolderOpen className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 truncate text-sm font-semibold text-foreground">
                {d.project}
              </span>
              <span className="ml-auto flex shrink-0 items-center">
                {[FilePlus, FolderPlus, RefreshCw].map((Icon, i) => (
                  <button key={i} className={control}>
                    <Icon className="h-3.5 w-3.5" />
                  </button>
                ))}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <label className="flex h-8 min-w-0 flex-1 items-center gap-2 rounded-lg border border-border/60 bg-background/50 px-2.5">
                <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 bg-transparent text-xs text-muted-foreground">
                  {t("ide_side_panel.explorer.filter")}
                </span>
              </label>
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-hidden py-1" role="tree">
            {paths.map((path) => (
              <div
                key={path}
                role="treeitem"
                className={cn(
                  fileRow,
                  "pl-[30px]",
                  d.edit?.name === path
                    ? "bg-accent/15 text-foreground-strong"
                    : "text-foreground-secondary",
                )}
              >
                <FileTypeIcon path={path} />
                <span className="truncate">{path}</span>
              </div>
            ))}
          </div>
        </section>
      )}
      {!d.vacant && <DeskTerminal />}
    </div>
  );
}
