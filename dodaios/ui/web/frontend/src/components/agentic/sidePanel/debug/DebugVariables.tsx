import { useEffect, useState, type FormEvent } from "react";
import { ChevronRight, Loader2, Paperclip } from "lucide-react";

import { fill, useT } from "@/i18n";
import {
  evaluateDebugExpression,
  expandDebugVariable,
  type DebugFrame,
  type DebugSelection,
  type DebugSession,
  type DebugVariable,
} from "@/lib/debugApi";
import { cn } from "@/lib/utils";
import { scopeLabel } from "./debugLabels";

const INDENT_PX = 12;

/** One variable; a click on the arrow reads what is inside it from the paused program. */
function VariableRow({ session, item, depth, onAttach }: {
  session: DebugSession;
  item: DebugVariable;
  depth: number;
  /** Present on a scope's own variables: give this one to the agent. */
  onAttach?: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [children, setChildren] = useState<DebugVariable[] | null>(null);
  const [problem, setProblem] = useState("");
  const expandable = item.ref > 0;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (!next || children !== null) return;
    expandDebugVariable(session.id, item.ref).then(setChildren, (error: unknown) => {
      setProblem(error instanceof Error ? error.message : String(error));
    });
  };

  return (
    <li data-testid="debug-variable" data-name={item.name}>
      <div className="group flex min-w-0 items-start gap-1 py-0.5 pr-1 hover:bg-secondary/40" style={{ paddingLeft: depth * INDENT_PX }}>
        {expandable ? (
          <button type="button" onClick={toggle} aria-expanded={open}
            aria-label={fill(t(open ? "ide_side_panel.debug.collapse" : "ide_side_panel.debug.expand"), { item: item.name })}
            className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <ChevronRight aria-hidden className={cn("h-3 w-3 transition-transform", open && "rotate-90")} />
          </button>
        ) : (
          <span aria-hidden className="h-4 w-4 shrink-0" />
        )}
        <span className="min-w-0 flex-1 font-mono text-[11.5px] leading-5 [overflow-wrap:anywhere]">
          <span className={cn("text-foreground", item.kind !== "data" && "text-muted-foreground")}>{item.name}</span>
          {item.type && <span className="text-muted-foreground">: {item.type}</span>}
          <span className="text-muted-foreground"> = </span>
          <span className="text-foreground-strong">{item.value}</span>
        </span>
        {onAttach && (
          <button type="button" onClick={onAttach} data-testid="debug-attach-variable"
            aria-label={fill(t("ide_side_panel.debug.attach_variable"), { item: item.name })}
            title={fill(t("ide_side_panel.debug.attach_variable"), { item: item.name })}
            className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded text-muted-foreground opacity-0 hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100">
            <Paperclip aria-hidden className="h-3 w-3" />
          </button>
        )}
      </div>
      {open && problem && <p role="alert" className="py-0.5 text-[11px] text-destructive" style={{ paddingLeft: (depth + 1) * INDENT_PX + 16 }}>{problem}</p>}
      {open && !problem && children === null && (
        <p className="flex items-center py-0.5 text-muted-foreground" style={{ paddingLeft: (depth + 1) * INDENT_PX + 16 }}>
          <Loader2 aria-hidden className="h-3 w-3 animate-spin" />
        </p>
      )}
      {open && children && children.length > 0 && (
        <ul>
          {children.map((child, index) => (
            <VariableRow key={`${child.name}:${index}`} session={session} item={child} depth={depth + 1} />
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * The variables of one frame of a paused program, scope by scope, with a field
 * that evaluates an expression in that frame.
 */
export function DebugVariables({ session, frame, onAttach }: {
  session: DebugSession;
  frame: DebugFrame;
  onAttach: (selection: DebugSelection) => void;
}) {
  const t = useT();
  const [expression, setExpression] = useState("");
  const [result, setResult] = useState<DebugVariable | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  // A new pause or another frame: the last answer no longer describes what is shown.
  const place = `${session.id}:${frame.id}:${frame.path}:${frame.line}`;
  useEffect(() => {
    setResult(null);
    setProblem("");
  }, [place]);

  const evaluate = (event: FormEvent) => {
    event.preventDefault();
    const typed = expression.trim();
    if (!typed || busy) return;
    setBusy(true);
    setProblem("");
    evaluateDebugExpression(session.id, frame.id, typed)
      .then(setResult, (error: unknown) => {
        setResult(null);
        setProblem(error instanceof Error ? error.message : String(error));
      })
      .finally(() => setBusy(false));
  };

  const empty = frame.scopes.every((scope) => scope.variables.length === 0);
  return (
    <div data-testid="debug-variables">
      {empty && <p className="px-2 py-1 text-xs text-muted-foreground">{t("ide_side_panel.debug.no_variables")}</p>}
      {frame.scopes.map((scope, index) =>
        scope.variables.length === 0 ? null : (
          <div key={`${scope.name}:${index}`} data-testid="debug-scope" data-scope={scope.name}>
            <p className="px-2 pb-0.5 pt-1 text-[11px] font-medium text-muted-foreground">{scopeLabel(scope.name, t)}</p>
            {/* Keyed by the pause, so a row opened at one stop is closed again at the next. */}
            <ul key={place} className="px-1">
              {scope.variables.map((item) => (
                <VariableRow key={item.name} session={session} item={item} depth={0}
                  onAttach={() => onAttach({ kind: "variable", frame: frame.id, scope: index, name: item.name })} />
              ))}
            </ul>
            {scope.more > 0 && (
              <p className="px-2 py-0.5 text-[11px] text-muted-foreground">{fill(t("ide_side_panel.debug.more_variables"), { count: scope.more })}</p>
            )}
          </div>
        ),
      )}
      <form onSubmit={evaluate} className="flex items-center gap-1 px-2 pb-1 pt-1.5">
        <input value={expression} onChange={(event) => setExpression(event.target.value)} data-testid="debug-expression"
          placeholder={t("ide_side_panel.debug.expression_placeholder")} aria-label={t("ide_side_panel.debug.expression_placeholder")}
          className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-2 font-mono text-[11.5px] text-foreground outline-none placeholder:font-sans placeholder:text-muted-foreground focus:border-border-strong" />
        <button type="submit" disabled={busy || expression.trim().length === 0}
          className="h-7 shrink-0 rounded-md border border-border px-2 text-xs text-foreground transition-colors hover:bg-secondary disabled:opacity-45">
          {t("ide_side_panel.debug.evaluate")}
        </button>
      </form>
      {problem && <p role="alert" className="px-2 pb-1 font-mono text-[11.5px] text-destructive [overflow-wrap:anywhere]">{problem}</p>}
      {result && (
        <ul className="px-1 pb-1" data-testid="debug-expression-result">
          <VariableRow key={`${place}:${result.name}:${result.value}`} session={session} item={result} depth={0}
            onAttach={() => onAttach({ kind: "expression", frame: frame.id, expression: result.name })} />
        </ul>
      )}
    </div>
  );
}
