import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";

import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { AlpineBase } from "@/components/alpine/AlpineBase";
import { FactoryWorld } from "@/components/factory/FactoryWorld";
import { forget } from "@/components/factory/data/memory";
import { fixtureWanted, orderSource } from "@/components/factory/data/source";
import { useFactoryStream } from "@/components/factory/data/useFactoryStream";
import { BenchViewer } from "@/components/factory/hud/BenchViewer";
import { Handheld, type FactorySettings, type HandheldTab } from "@/components/factory/hud/Handheld";
import { Hud } from "@/components/factory/hud/Hud";
import type { Say } from "@/components/factory/line/plateArt";
import type { LiveFactoryEvent, StationId } from "@/components/factory/sim/types";
import type { FactoryEngine, HudState } from "@/components/factory/world/engine";
import "@/components/factory/factory.css";
import { fill, useLocaleChunk, useT, useUiLanguage } from "@/i18n";
import { useWebglSupported } from "@/lib/graphDimension";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

/**
 * Factory: playable Precision Gigafactory where coding agents work as
 * articulated robot teams, printing real streamed words and diff lines onto
 * zero-overlap conveyors, assembling File PCBs with 6-axis IK arms, running
 * Compiler/QA laser verification, and delivering real products to Showcase.
 */

const SETTINGS_KEY = "dodaios.factory.settings.v1";
const ORDER_LIMIT = 16;

function storedSettings(): FactorySettings {
  try {
    const raw = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}") as Partial<FactorySettings>;
    const quality = raw.quality === "high" || raw.quality === "reduced" ? raw.quality : "balanced";
    return { quality, calm: raw.calm === true };
  } catch {
    return { quality: "balanced", calm: false };
  }
}

export function FactoryView() {
  const supported = typeof RTCPeerConnection !== "undefined";
  const [fjord, setFjord] = useState(supported);
  const ready = useLocaleChunk("factory");
  const t = useT();
  const say: Say = (key, vars) => fill(t(`factory.${key}`), vars ?? {});
  if (!ready) return <div className="factory-root" />;
  if (fjord) return <AlpineBase say={say} supported={supported} onOrders={() => setFjord(false)} />;
  return <>
    <OrderView showOrders={supported} />
    <button className="alpine-return" onClick={() => setFjord(true)}>{say("alpine.title")}</button>
  </>;
}

function OrderView({ showOrders }: { showOrders: boolean }) {
  const ready = useLocaleChunk("factory");
  const t = useT();
  const language = useUiLanguage();
  const translate = useRef(t);
  translate.current = t;
  const say = useCallback<Say>((key, vars) => fill(translate.current(`factory.${key}`), vars ?? {}), [language, ready]);
  const supported = useWebglSupported();
  const reducedMotion = useReducedMotion() ?? false;
  const [settings, setSettings] = useState<FactorySettings>(storedSettings);
  const source = useMemo(() => orderSource(fixtureWanted()), []);
  const archived = useIdeThreadsStore((state) => state.archived);

  const engine = useRef<FactoryEngine | null>(null);
  const handleLiveEvent = useCallback((ev: LiveFactoryEvent) => {
    engine.current?.ingestLiveEvent(ev);
  }, []);

  const reading = useFactoryStream(source, ORDER_LIMIT, ready, handleLiveEvent);
  const orders = useMemo(
    () => reading.orders.filter((order) => !(order.session_id in archived)),
    [reading.orders, archived],
  );

  const [hud, setHud] = useState<HudState | null>(null);
  const [handheld, setHandheld] = useState<{ open: boolean; tab: HandheldTab; selected: string | null }>({
    open: showOrders,
    tab: "orders",
    selected: null,
  });
  const [bench, setBench] = useState<string | null>(null);
  const [followed, setFollowed] = useState<string | null>(null);
  const [seenQuestions, setSeenQuestions] = useState<string[]>([]);
  const [epoch, setEpoch] = useState(0);

  const saveSettings = (next: FactorySettings) => {
    setSettings(next);
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
    } catch {
      // Setting still applies for this session.
    }
  };

  const asking =
    orders.find((order) => order.question !== null && !seenQuestions.includes(`${order.session_id}:${order.question.id}`)) ??
    null;

  const openHandheld = (tab: HandheldTab, selected: string | null = null) => {
    setSeenQuestions(orders.filter((order) => order.question !== null).map((order) => `${order.session_id}:${order.question?.id}`));
    setHandheld({ open: true, tab, selected: selected ?? handheld.selected });
  };
  const closeHandheld = () => {
    setHandheld((known) => ({ ...known, open: false }));
    document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true });
  };
  const toggle = useRef<() => void>(() => undefined);
  toggle.current = () => {
    if (handheld.open) closeHandheld();
    else openHandheld(orders.some((order) => order.question !== null) ? "ask" : "orders");
  };

  const callbacks = useMemo(
    () => ({
      onHud: (state: HudState) => setHud(state),
      onOpen: (sessionId: string) => setBench(sessionId),
      onTalk: (sessionId: string) => setHandheld({ open: true, tab: "orders", selected: sessionId }),
      onAnswer: (sessionId: string) => setHandheld({ open: true, tab: "ask", selected: sessionId }),
      onHandheld: () => toggle.current(),
    }),
    [],
  );

  useEffect(() => {
    const timer = window.setInterval(() => setFollowed(engine.current?.followedId() ?? null), 700);
    return () => window.clearInterval(timer);
  }, []);

  const exit = () => useEventStore.getState().setActiveSection("agentic-ide");
  const openThread = (sessionId: string) => openCodingThread(sessionId);
  const benchOrder = bench ? orders.find((order) => order.session_id === bench) ?? null : null;

  if (!ready) return <div className="factory-root" data-testid="factory-view" />;
  return (
    <div className="factory-root" data-testid="factory-view" data-source={source.kind}>
      {supported ? (
        <FactoryWorld
          key={`${epoch}:${settings.quality}`}
          orders={orders}
          quality={settings.quality}
          say={say}
          still={reducedMotion || settings.calm}
          inputEnabled={!handheld.open && benchOrder === null}
          callbacks={callbacks}
          engineRef={engine}
        />
      ) : (
        <div className="factory-fallback" data-testid="factory-fallback">
          <p className="text-[15px] font-semibold">{say("fallback.title")}</p>
          <p className="max-w-[52ch] text-[13px] opacity-80">{say("fallback.body")}</p>
        </div>
      )}
      <Hud
        say={say}
        hud={supported ? hud : null}
        orders={orders}
        fixture={source.kind === "fixture"}
        offline={reading.failed}
        asking={handheld.open ? null : asking}
        onHandheld={() => toggle.current()}
        onAnswer={(sessionId) => openHandheld("ask", sessionId)}
        onExit={exit}
        onCameraMode={(mode) => engine.current?.setCameraMode(mode)}
        onFocusStation={(station: StationId) => engine.current?.focusStation(station)}
        onTogglePause={() => engine.current?.togglePause()}
        onTimeScale={(scale: number) => engine.current?.setTimeScale(scale)}
        onToggleSound={() => engine.current?.setSoundEnabled(!engine.current.isSoundEnabled())}
      />
      {handheld.open && (
        <Handheld
          say={say}
          orders={orders}
          source={source}
          tab={handheld.tab}
          onTab={(tab) => setHandheld((known) => ({ ...known, tab }))}
          selected={handheld.selected}
          onSelect={(selected) => setHandheld((known) => ({ ...known, selected }))}
          followed={followed}
          stopOf={(sessionId) => engine.current?.stopOf(sessionId) ?? null}
          onFollow={(sessionId) => {
            engine.current?.setFollowed(sessionId);
            setFollowed(sessionId);
          }}
          onTram={(stop) => engine.current?.callTram(stop)}
          onReplay={(sessionId) => engine.current?.replay(sessionId)}
          onOpenThread={openThread}
          settings={settings}
          onSettings={saveSettings}
          onStartOver={() => {
            engine.current?.abandon();
            forget();
            setEpoch((value) => value + 1);
            closeHandheld();
          }}
          onClose={closeHandheld}
        />
      )}
      {benchOrder && (
        <BenchViewer
          order={benchOrder}
          say={say}
          canOpenThread={source.kind === "live"}
          onOpenThread={openThread}
          onClose={() => {
            setBench(null);
            document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true });
          }}
        />
      )}
    </div>
  );
}
