import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "framer-motion";

import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { FactoryWorld } from "@/components/factory/FactoryWorld";
import { forget } from "@/components/factory/data/memory";
import { fixtureWanted, orderSource } from "@/components/factory/data/source";
import { useFactoryOrders } from "@/components/factory/data/useFactoryOrders";
import { BenchViewer } from "@/components/factory/hud/BenchViewer";
import { Handheld, type FactorySettings, type HandheldTab } from "@/components/factory/hud/Handheld";
import { Hud } from "@/components/factory/hud/Hud";
import type { Say } from "@/components/factory/line/plateArt";
import type { FactoryEngine, HudState } from "@/components/factory/world/engine";
import "@/components/factory/factory.css";
import { fill, useLocaleChunk, useT, useUiLanguage } from "@/i18n";
import { useWebglSupported } from "@/lib/graphDimension";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

/**
 * Factory: a walkable works in a deep shaft where every coding thread's
 * current order is a piece on a production line.
 *
 * The person arrives by tram, gets off at a line, follows one order's piece
 * from machine to machine and opens its real result at the bench at the top.
 * This view holds the orders, the handheld and the bench's viewer; the world
 * itself is `FactoryWorld`.
 */

const SETTINGS_KEY = "dodaios.factory.settings.v1";
/** Threads the Factory reads: enough for every line and a few in waiting. */
const ORDER_LIMIT = 16;

function storedSettings(): FactorySettings {
  try {
    const raw = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}") as Partial<FactorySettings>;
    const quality = raw.quality === "high" || raw.quality === "reduced" ? raw.quality : "balanced";
    return { quality, calm: raw.calm === true };
  } catch {
    // No stored choice: the balanced level, full motion.
    return { quality: "balanced", calm: false };
  }
}

export function FactoryView() {
  const ready = useLocaleChunk("factory");
  const t = useT();
  const language = useUiLanguage();
  const translate = useRef(t);
  translate.current = t;
  // One function per language, so the world repaints its signs only when the words change.
  const say = useCallback<Say>((key, vars) => fill(translate.current(`factory.${key}`), vars ?? {}), [language, ready]);
  const supported = useWebglSupported();
  const reducedMotion = useReducedMotion() ?? false;
  const [settings, setSettings] = useState<FactorySettings>(storedSettings);
  const source = useMemo(() => orderSource(fixtureWanted()), []);
  const archived = useIdeThreadsStore((state) => state.archived);
  const reading = useFactoryOrders(source, ORDER_LIMIT, ready);
  const orders = useMemo(() => reading.orders.filter((order) => !(order.session_id in archived)), [reading.orders, archived]);

  const engine = useRef<FactoryEngine | null>(null);
  const [hud, setHud] = useState<HudState | null>(null);
  const [handheld, setHandheld] = useState<{ open: boolean; tab: HandheldTab; selected: string | null }>({ open: false, tab: "orders", selected: null });
  const [bench, setBench] = useState<string | null>(null);
  const [followed, setFollowed] = useState<string | null>(null);
  const [seenQuestions, setSeenQuestions] = useState<string[]>([]);
  const [epoch, setEpoch] = useState(0);

  const saveSettings = (next: FactorySettings) => {
    setSettings(next);
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
    } catch {
      // The choice then holds for this visit.
    }
  };

  const asking = orders.find((order) => order.question !== null && !seenQuestions.includes(`${order.session_id}:${order.question.id}`)) ?? null;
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

  const callbacks = useMemo(() => ({
    onHud: (state: HudState) => setHud(state),
    onOpen: (sessionId: string) => setBench(sessionId),
    onTalk: (sessionId: string) => setHandheld({ open: true, tab: "orders", selected: sessionId }),
    onAnswer: (sessionId: string) => setHandheld({ open: true, tab: "ask", selected: sessionId }),
    onHandheld: () => toggle.current(),
  }), []);

  // The marker follows what the world follows: stepping off at a stop picks that stop's order.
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
        // A new graphics level is a new world on a new element: the app's WebGL guard then sees an
        // unmount, not a context that was lost, and keeps trusting this page's 3D graphics.
        <FactoryWorld key={`${epoch}:${settings.quality}`} orders={orders} quality={settings.quality} say={say} still={reducedMotion || settings.calm}
          inputEnabled={!handheld.open && benchOrder === null} callbacks={callbacks} engineRef={engine} />
      ) : (
        <div className="factory-fallback" data-testid="factory-fallback">
          <p className="text-[15px] font-semibold">{say("fallback.title")}</p>
          <p className="max-w-[52ch] text-[13px] opacity-80">{say("fallback.body")}</p>
        </div>
      )}
      <Hud say={say} hud={supported ? hud : null} orders={orders} fixture={source.kind === "fixture"} offline={reading.failed}
        asking={handheld.open ? null : asking} onHandheld={() => toggle.current()} onAnswer={(sessionId) => openHandheld("ask", sessionId)} onExit={exit}
        onCameraMode={(mode) => engine.current?.setCameraMode(mode)}
        onFocusWorkshop={(id) => engine.current?.focusWorkshop(id)}
        onToggleSound={() => engine.current?.setSoundEnabled(!engine.current.isSoundEnabled())}
        onToggleView={() => engine.current?.toggleView()} />
      {handheld.open && (
        <Handheld say={say} orders={orders} source={source} tab={handheld.tab} onTab={(tab) => setHandheld((known) => ({ ...known, tab }))}
          selected={handheld.selected} onSelect={(selected) => setHandheld((known) => ({ ...known, selected }))}
          followed={followed} stopOf={(sessionId) => engine.current?.stopOf(sessionId) ?? null}
          onFollow={(sessionId) => { engine.current?.setFollowed(sessionId); setFollowed(sessionId); }}
          onTram={(stop) => engine.current?.callTram(stop)} onReplay={(sessionId) => engine.current?.replay(sessionId)}
          onOpenThread={openThread} settings={settings} onSettings={saveSettings}
          onStartOver={() => { engine.current?.abandon(); forget(); setEpoch((value) => value + 1); closeHandheld(); }} onClose={closeHandheld} />
      )}
      {benchOrder && (
        <BenchViewer order={benchOrder} say={say} canOpenThread={source.kind === "live"} onOpenThread={openThread}
          onClose={() => { setBench(null); document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true }); }} />
      )}
    </div>
  );
}
