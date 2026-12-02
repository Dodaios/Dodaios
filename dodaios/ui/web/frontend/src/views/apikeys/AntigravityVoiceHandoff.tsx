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

  function start() {
    const id = ++attempt.current;
    setStatus("checking");
    function connect(ticket?: string) {
      if (id !== attempt.current) return;
      const url = new URL("/api/voice/antigravity/call", window.location.href);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      if (ticket) url.searchParams.set("ticket", ticket);
      let ws: WebSocket;
      try {
        ws = new WebSocket(url);
      } catch {
        setStatus("unavailable");
        return;
      }
      let admitted = false;
      socket.current = ws;
      ws.onopen = () => { if (id === attempt.current) ws.send("start"); };
      ws.onmessage = ({ data }) => {
        if (id !== attempt.current || !states.some((s) => s === data)) return;
        admitted = true;
        setStatus(data as Status);
      };
      ws.onclose = async ({ code }) => {
        if (id !== attempt.current) return;
        socket.current = null;
        // WebKit can omit the UI cookie on WebSockets. Retry only the local
        // handshake, before the server has admitted a call.
        if (code === 4401 && !ticket && !admitted) {
          const once = await mintWsTicket();
          if (id !== attempt.current) return;
          if (once) { connect(once); return; }
        }
        setStatus((s) => s === "checking" || s === "active" ? "unavailable" : s);
      };
    }
    connect();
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
