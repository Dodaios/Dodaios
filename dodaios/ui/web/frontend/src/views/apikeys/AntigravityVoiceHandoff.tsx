import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { mintWsTicket } from "@/lib/ws";
import { SettingsGroup, SettingsRow } from "./settingsUi";

const states = [
  "checking", "active", "ended", "busy", "sign_in", "plan_required",
  "quota_exhausted", "unavailable", "update_cli", "missing_cli", "audio_unavailable", "local_only",
] as const;
type Status = (typeof states)[number] | "idle";

/** Audio belongs to the official client. Closing this view closes its call. */
export function AntigravityVoiceHandoff() {
  const t = useT();
  const [status, setStatus] = useState<Status>("idle");
  const attempt = useRef(0);
  const socket = useRef<WebSocket | null>(null);
  const running = status === "checking" || status === "active";

  function close() {
    attempt.current++;
    socket.current?.close();
    socket.current = null;
  }
  useEffect(() => close, []);

  async function start() {
    const id = ++attempt.current;
    setStatus("checking");
    try {
      const ticket = await mintWsTicket();
      if (id !== attempt.current) return;
      const url = new URL("/api/voice/antigravity/call", window.location.href);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      if (ticket) url.searchParams.set("ticket", ticket);
      const ws = new WebSocket(url);
      socket.current = ws;
      ws.onopen = () => { if (id === attempt.current) ws.send("start"); };
      ws.onmessage = ({ data }) => {
        if (id === attempt.current && states.some((s) => s === data)) setStatus(data as Status);
      };
      ws.onclose = () => {
        if (id !== attempt.current) return;
        socket.current = null;
        setStatus((s) => s === "checking" || s === "active" ? "unavailable" : s);
      };
    } catch {
      if (id === attempt.current) setStatus("unavailable");
    }
  }

  return (
    <SettingsGroup>
      <SettingsRow
        title={t("antigravity_voice.title")}
        description={t("antigravity_voice.description")}
        status={status !== "idle" && <span role="status">{t(`antigravity_voice.${status}`)}</span>}
        control={
          <Button variant="outline" onClick={running ? () => { close(); setStatus("ended"); } : start}>
            {t(running ? "antigravity_voice.stop" : "antigravity_voice.start")}
          </Button>
        }
      >
        {(status === "missing_cli" || status === "update_cli") && (
          <a className="text-sm underline" href="https://antigravity.google/download" target="_blank" rel="noreferrer">
            {t("antigravity_voice.download")}
          </a>
        )}
      </SettingsRow>
    </SettingsGroup>
  );
}
