import { useState } from "react";
import { ArrowUpRight, Pause, Send, Signpost, TriangleAlert } from "lucide-react";
import { fill, useT } from "@/i18n";
import { useAgentChat } from "../agentchat/AgentChatStoreContext";
import { openCodingThread } from "./threads/openCodingThread";
import type { Drift } from "./seniorNoticeData";

const button = "inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-border px-2.5 text-xs hover:bg-muted disabled:opacity-50";

export function DriftNoticePill({ drift, resolved }: { drift: Drift; resolved: boolean }) {
  const t = useT();
  const lead = useAgentChat(s => s.activeSessionId);
  const [steering, setSteering] = useState(false);
  const [text, setText] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "paused" | "steered" | "stale" | "error">("idle");
  const { run_id, session_id, turn_id, reason, paths, count, actions } = drift;
  const sending = state === "sending";
  const active = !resolved && !!lead && !!session_id && !["stale", "paused", "steered"].includes(state);
  const label = fill(t(`agentic_senior.drift.${reason}`), { count });

  async function send(action: "pause" | "steer") {
    if (!active || !lead || sending || (action === "steer" && !text.trim())) return;
    setState("sending");
    try {
      const session = encodeURIComponent(lead);
      const run = encodeURIComponent(run_id);
      const response = await fetch(`/api/agent-chat/sessions/${session}/delegated/${run}/intervene`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ worker_session_id: session_id, turn_id, action, text: action === "steer" ? text.trim() : "" }),
      });
      if (!response.ok) setState(response.status === 409 ? "stale" : "error");
      else if ((await response.json()).accepted === true) setState(action === "pause" ? "paused" : "steered");
      else setState("error");
    } catch (error) {
      console.warn("Could not send delegated turn intervention", error);
      setState("error");
    }
  }

  return (
    <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
      <span className="inline-flex min-w-0 items-center gap-2 rounded-2xl bg-muted/60 px-3 py-1.5">
        <TriangleAlert size={14} aria-hidden className={active ? "shrink-0 text-warning" : "shrink-0 text-muted-foreground"} />
        <span>{label}{paths.length > 0 && <code className="ml-2">{paths.join(" · ")}</code>}</span>
      </span>
      {active && <>
        {actions.includes("pause") && (
          <button type="button" className={button} disabled={sending} title={t("agentic_senior.drift.pause_help")} onClick={() => void send("pause")}>
            <Pause size={13} aria-hidden />{t("agentic_senior.drift.pause")}
          </button>
        )}
        {actions.includes("steer") && (
          <button type="button" className={button} disabled={sending} aria-expanded={steering} onClick={() => setSteering(!steering)}>
            <Signpost size={13} aria-hidden />{t("agentic_senior.drift.steer")}
          </button>
        )}
        {actions.includes("switch_model") && (
          <button type="button" className={button} onClick={() => openCodingThread(session_id)}>
            {t("agentic_senior.drift.switch_model")}<ArrowUpRight size={13} aria-hidden />
          </button>
        )}
        {steering && (
          <form className="flex w-full gap-2" onSubmit={e => { e.preventDefault(); void send("steer"); }}>
            <input autoFocus maxLength={2000} aria-label={t("agentic_senior.drift.instruction")} placeholder={t("agentic_senior.drift.instruction")}
              className="min-w-0 flex-1 rounded-lg border border-input bg-background px-2 text-sm"
              disabled={sending} value={text} onChange={e => setText(e.target.value)} />
            <button type="submit" className={button} aria-label={t("agent_chat.send")} disabled={!text.trim() || sending}>
              <Send size={14} aria-hidden />
            </button>
          </form>
        )}
      </>}
      {state !== "idle" && state !== "sending" && (
        <span role={state === "error" ? "alert" : "status"}>{t(`agentic_senior.drift.${state}`)}</span>
      )}
    </div>
  );
}
