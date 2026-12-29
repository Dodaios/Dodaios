import { useCallback, useEffect, useState } from "react";
import { Loader2, Square } from "lucide-react";
import { fill, useT } from "@/i18n";
import { fetchDevServers, stopDevServer, type DevServer, type DevServers } from "@/lib/devServersApi";
import { cn } from "@/lib/utils";
import { LiveClock } from "./ThreadSubagents";

/** A server starts and ends without telling anyone, so it is looked for on this beat while the card shows. */
const SERVERS_POLL_MS = 10_000;

const NONE: DevServers = { available: false, local: false, servers: [] };

/**
 * The web servers running out of the thread's folder. Read when the card
 * shows, after every step of the thread, on a slow beat, and when the window
 * comes back to the front; never while the card or the window is hidden.
 */
export function useDevServers(sessionId: string, stamp: number, onScreen: boolean): DevServers & { refresh: () => void } {
  const [reading, setReading] = useState<{ sessionId: string; found: DevServers } | null>(null);
  const [asked, ask] = useState(0);
  useEffect(() => {
    if (!sessionId || !onScreen) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const read = async () => {
      if (document.hidden) return;
      try {
        const found = await fetchDevServers(sessionId, controller.signal);
        setReading({ sessionId, found: found ?? NONE });
        // An older backend, or a thread that runs elsewhere: nothing to look for again.
        if (!found?.available) window.clearInterval(timer);
      } catch (error) {
        // The rows stay as they were; the next beat asks again.
        if (!controller.signal.aborted) console.debug("dev servers: unavailable", error);
      }
    };
    timer = window.setInterval(() => void read(), SERVERS_POLL_MS);
    const onShown = () => void read();
    document.addEventListener("visibilitychange", onShown);
    window.addEventListener("focus", onShown);
    void read();
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onShown);
      window.removeEventListener("focus", onShown);
    };
  }, [sessionId, stamp, onScreen, asked]);
  const refresh = useCallback(() => ask((n) => n + 1), []);
  // Another thread's servers are never shown as this one's.
  return { ...(reading?.sessionId === sessionId ? reading.found : NONE), refresh };
}

/** One server: a click opens it, the square at its end stops it. From another device it only says what runs. */
export function ServerRow({ server, local, onOpen, onStopped, row }: {
  server: DevServer; local: boolean; onOpen: () => void; onStopped: () => void; row: string;
}) {
  const t = useT();
  const [stopping, setStopping] = useState(false);
  const [failed, setFailed] = useState(false);
  const address = server.url.replace(/^https?:\/\//, "");
  const label = fill(t("ide_threads.overview.stop_server"), { server: server.name, port: server.port });
  const stop = async () => {
    setStopping(true);
    setFailed(false);
    try {
      setFailed(!(await stopDevServer(server.id)));
    } catch {
      setFailed(true);
    } finally {
      setStopping(false);
      onStopped();
    }
  };
  return <div data-testid="thread-overview-server" data-port={server.port}>
    <div className="flex min-w-0 items-center">
      <button type="button" disabled={!local} onClick={onOpen} className={cn(row, "flex-1 disabled:opacity-100")}
        title={local ? `${server.name}\n${fill(t("ide_threads.overview.open_server"), { address: server.url })}` : server.name}>
        <span className="flex h-4 w-4 shrink-0 items-center justify-center"><span aria-hidden className="h-2 w-2 rounded-full bg-success" /></span>
        <span className="shrink-0 tabular-nums">{address}</span>
        <span className="min-w-0 truncate text-xs text-muted-foreground">{server.name}</span>
        <span className="ml-auto shrink-0 pl-1 text-xs text-muted-foreground">
          {stopping ? t("ide_threads.overview.stopping_server") : <LiveClock since={server.since_ms} />}
        </span>
      </button>
      {local && <button type="button" disabled={stopping} onClick={() => void stop()} aria-label={label} title={label}
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        {stopping ? <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" /> : <Square aria-hidden className="h-3 w-3 fill-current" />}
      </button>}
    </div>
    {failed && <p role="alert" className="px-2 pb-1 text-xs text-destructive">
      {fill(t("ide_threads.overview.stop_server_failed"), { server: server.name, port: server.port })}
    </p>}
  </div>;
}
