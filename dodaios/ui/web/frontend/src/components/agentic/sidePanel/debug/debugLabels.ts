import { fill } from "@/i18n";
import type { DebugContextLabel, DebugSession } from "@/lib/debugApi";

type Translate = (key: string) => string;

const REASONS = new Set(["breakpoint", "exception", "step", "pause"]);
const SCOPES = new Set(["local", "module", "closure", "block"]);

/** "Paused on an exception", "Paused at a breakpoint", … */
export function pauseReasonLabel(reason: string, t: Translate): string {
  return t(`ide_side_panel.debug.reason_${REASONS.has(reason) ? reason : "pause"}`);
}

/** "Local", "Closure", …; an unknown scope keeps the runtime's own name. */
export function scopeLabel(name: string, t: Translate): string {
  return SCOPES.has(name) ? t(`ide_side_panel.debug.scope_${name}`) : name;
}

/** One line for what a session is doing right now. */
export function sessionStatusLabel(session: DebugSession, t: Translate): string {
  if (session.status === "paused") return pauseReasonLabel(session.pause?.reason ?? "pause", t);
  if (session.status === "exited") {
    // Ended by the person: the code the system gives a killed program says nothing.
    if (session.stopped) return t("ide_side_panel.debug.status_stopped");
    return session.exit_code === null || session.exit_code === 0
      ? t("ide_side_panel.debug.status_exited")
      : fill(t("ide_side_panel.debug.status_exited_code"), { code: session.exit_code });
  }
  return t(`ide_side_panel.debug.status_${session.status}`);
}

/** How the composer names one staged piece of debug data. */
export function debugAttachmentTitle(label: DebugContextLabel, t: Translate): string {
  if (label.kind === "session") {
    return fill(t("ide_side_panel.debug.item_session"), {
      program: label.program,
      reason: pauseReasonLabel(label.reason, t),
    });
  }
  if (label.kind === "scope") {
    return fill(t("ide_side_panel.debug.item_scope"), {
      program: label.program,
      scope: scopeLabel(label.scope ?? "local", t),
      frame: label.name ?? "",
    });
  }
  return fill(t("ide_side_panel.debug.item_value"), { program: label.program, item: label.name ?? "" });
}
