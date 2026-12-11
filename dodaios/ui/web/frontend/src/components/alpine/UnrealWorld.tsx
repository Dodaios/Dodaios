import { useEffect, useRef, useState } from "react";
import type { PixelStreaming } from "@epicgames-ps/lib-pixelstreamingfrontend-ue5.7";
import type { WorldSite } from "./worldSite";
import type { Say } from "../factory/line/plateArt";
import { listenForFramePick } from "./streamPick";
import { WorldTag, resolveMarkers, type WorldMarker } from "./WorldTag";

export interface CameraTelemetry {
  x: number;
  y: number;
  z: number;
  yaw: number;
  distance: number;
}

interface Props {
  sites: WorldSite[];
  selectedPlotId: string;
  focus: { id: string; sequence: number } | null;
  jump?: { x: number; y: number; sequence: number } | null;
  onCamera?: (camera: CameraTelemetry) => void;
  select: (id: string) => void;
  openPiece: (id: string, output: string) => void;
  say: Say;
}

/** Project documents stay in the authenticated app. The renderer gets opaque
 * slot handles and visual state. Old handles cannot open a newer revision. */
export function UnrealWorld(props: Props) {
  const host = useRef<HTMLDivElement>(null);
  const stream = useRef<PixelStreaming>();
  const handles = useRef(new Map<string, { plotId: string; id: string }>());
  const pendingPick = useRef<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [markers, setMarkers] = useState<WorldMarker[]>([]);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(props);
  latest.current = props;
  useEffect(() => {
    let active = true;
    let client: PixelStreaming | undefined;
    async function attach() {
      const { Config, PixelStreaming } = await import("@epicgames-ps/lib-pixelstreamingfrontend-ue5.7");
      if (!active || !host.current) return;
      const config = new Config({ useUrlParams: false, initialSettings: {
        ss: "ws://127.0.0.1:8889", AutoConnect: false, AutoPlayVideo: true, StartVideoMuted: true,
        HoveringMouse: true, WaitForStreamer: false, MaxReconnectAttempts: 0,
      } });
      client = new PixelStreaming(config, { videoElementParent: host.current });
      stream.current = client;
      client.addEventListener("dataChannelOpen", () => { if (active) setConnected(true); });
      client.addEventListener("webRtcDisconnected", () => {
        if (active) {
          pendingPick.current = null;
          handles.current.clear();
          setMarkers([]);
          setConnected(false);
        }
      });
      client.addResponseEventListener("fjord", message => {
        if (!active) return;
        try {
          const value = JSON.parse(message);
          if (value?.protocol !== "fjord/1") return;
          if (Array.isArray(value.markers)) {
            setMarkers(resolveMarkers(value.markers, handles.current));
            return;
          }
          if (value.camera && typeof value.camera === "object") {
            const { x, y, z, yaw, distance } = value.camera as Record<string, unknown>;
            if (typeof x === "number" && typeof y === "number" && typeof z === "number" &&
                typeof yaw === "number" && typeof distance === "number") {
              latest.current.onCamera?.({ x, y, z, yaw, distance });
            }
            return;
          }
          if (!pendingPick.current || value.requestId !== pendingPick.current) return;
          pendingPick.current = null;
          const result = handles.current.get(value.handle);
          if (result) latest.current.openPiece(result.plotId, result.id);
          else if (!value.handle && latest.current.sites.some(site => site.plotId === value.plot)) latest.current.select(value.plot);
        } catch { /* Other Unreal components may send unrelated text responses. */ }
      });
      client.connect();
    }
    void attach().catch(() => { if (active) setConnected(false); });
    return () => {
      active = false;
      client?.removeResponseEventListener("fjord");
      client?.disconnect();
      stream.current = undefined;
      pendingPick.current = null;
      handles.current.clear();
      host.current?.replaceChildren();
    };
  }, [attempt]);
  useEffect(() => {
    if (!connected) return;
    const previous = new Map([...handles.current].map(([key, item]) => [JSON.stringify([item.plotId, item.id]), key]));
    const next = new Map<string, { plotId: string; id: string }>();
    const sites = props.sites.map(site => ({
      plot: site.plotId, stage: site.stage, workers: site.workers,
      pieces: site.pieces.map(item => {
        const key = previous.get(JSON.stringify([site.plotId, item.id])) ?? crypto.randomUUID();
        next.set(key, { plotId: site.plotId, id: item.id });
        return { handle: key, kind: item.kind, passed: item.passed };
      }),
    }));
    handles.current = next;
    stream.current?.emitUIInteraction({ protocol: "fjord/1", sites });
  }, [props.sites, connected]);
  useEffect(() => {
    if (!connected || !host.current) return;
    return listenForFramePick(host.current, point => {
      const requestId = crypto.randomUUID();
      pendingPick.current = requestId;
      stream.current?.emitUIInteraction({ protocol: "fjord/1", pick: { ...point, requestId } });
    });
  }, [connected]);
  useEffect(() => {
    if (connected && props.focus) stream.current?.emitUIInteraction({ protocol: "fjord/1", focus: props.focus.id });
  }, [connected, props.focus]);
  useEffect(() => {
    if (connected && props.jump) stream.current?.emitUIInteraction({ protocol: "fjord/1", jump: { x: props.jump.x, y: props.jump.y } });
  }, [connected, props.jump]);
  const piece = props.sites.find(site => site.plotId === props.selectedPlotId)?.pieces[0];
  const marker = markers.find(item => item.plotId === props.selectedPlotId && item.id === piece?.id);
  return <><div className="alpine-canvas" ref={host} data-testid="alpine-world" data-own-wheel-zoom />
    {connected && marker && piece?.label && <WorldTag host={host} marker={marker} label={piece.label} />}
    {!connected && <div className="alpine-stream-status" role="status">{props.say("alpine.stream_offline")}
      <button onClick={() => setAttempt(n => n + 1)}>{props.say("alpine.reconnect")}</button></div>}</>;
}
