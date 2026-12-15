import { useState, type FormEvent } from "react";
import { Braces, Bug, CornerDownLeft, Variable as VariableIcon } from "lucide-react";

import { fill, useT } from "@/i18n";
import type { DebugSelection, DebugSession } from "@/lib/debugApi";
import { ThreadMenuHeading, ThreadMenuItem } from "../../threads/ThreadPopover";
import { pauseReasonLabel, scopeLabel } from "./debugLabels";

/** Variables offered one by one before the list would push the rest out of reach. */
const VARIABLES_SHOWN = 8;

/**
 * What of one paused session can be given to an agent: all of it, one scope's
 * variables, one variable, or the value of an expression. Rows for a popover.
 */
export function DebugAttachMenu({
  session,
  onPick,
  disabled = false,
}: {
  session: DebugSession;
  onPick: (selection: DebugSelection) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const [expression, setExpression] = useState<string | null>(null);
  const pause = session.pause;
  if (session.status !== "paused" || !pause) return null;
  const top = pause.frames[0];
  const scopes = (top?.scopes ?? [])
    .map((scope, index) => ({ scope, index, data: scope.variables.filter((item) => item.kind === "data") }))
    .filter((entry) => entry.data.length > 0);
  const first = scopes[0];

  const submitExpression = (event: FormEvent) => {
    event.preventDefault();
    const typed = (expression ?? "").trim();
    if (typed && top) onPick({ kind: "expression", frame: top.id, expression: typed });
  };

  return (
    <div role="menu" data-testid="debug-attach-menu" data-session={session.id}>
      <ThreadMenuHeading>
        {session.label} · {pauseReasonLabel(pause.reason, t)}
      </ThreadMenuHeading>
      <ThreadMenuItem
        icon={<Bug className="h-3.5 w-3.5" />}
        label={t("ide_side_panel.debug.attach_session")}
        hint={t("ide_side_panel.debug.attach_session_hint")}
        disabled={disabled}
        onSelect={() => onPick({ kind: "session" })}
      />
      {top && expression === null && (
        <ThreadMenuItem
          icon={<CornerDownLeft className="h-3.5 w-3.5" />}
          label={t("ide_side_panel.debug.attach_expression")}
          disabled={disabled}
          onSelect={() => setExpression("")}
        />
      )}
      {top && expression !== null && (
        <form onSubmit={submitExpression} className="px-1 py-1">
          <input
            autoFocus
            value={expression}
            disabled={disabled}
            onChange={(event) => setExpression(event.target.value)}
            placeholder={t("ide_side_panel.debug.expression_placeholder")}
            aria-label={t("ide_side_panel.debug.expression_placeholder")}
            data-testid="debug-attach-expression"
            className="h-8 w-full rounded-md border border-border bg-background px-2 font-mono text-xs text-foreground outline-none placeholder:font-sans placeholder:text-muted-foreground focus:border-border-strong"
          />
        </form>
      )}
      {top &&
        scopes.map(({ scope, index }) => (
          <ThreadMenuItem
            key={`scope-${index}`}
            icon={<Braces className="h-3.5 w-3.5" />}
            label={fill(t("ide_side_panel.debug.attach_scope"), { scope: scopeLabel(scope.name, t), frame: top.name })}
            disabled={disabled}
            onSelect={() => onPick({ kind: "scope", frame: top.id, scope: index })}
          />
        ))}
      {top &&
        first?.data.slice(0, VARIABLES_SHOWN).map((item) => (
          <ThreadMenuItem
            key={`var-${item.name}`}
            icon={<VariableIcon className="h-3.5 w-3.5" />}
            label={<span className="font-mono text-xs">{item.name}</span>}
            hint={<span className="block max-w-[150px] truncate font-mono">{item.value}</span>}
            disabled={disabled}
            onSelect={() => onPick({ kind: "variable", frame: top.id, scope: first.index, name: item.name })}
          />
        ))}
    </div>
  );
}
