import { useEffect, useRef, type MutableRefObject } from "react";

import { useCanvasAwake } from "@/hooks/useCanvasAwake";
import { useWebglSurface } from "@/hooks/useWebglSurface";

import type { FactoryOrder } from "./data/orders";
import type { Say } from "./line/plateArt";
import { FactoryEngine, type EngineCallbacks, type Quality } from "./world/engine";

/**
 * The element the Factory's world is drawn into, and its life cycle.
 *
 * The world is one WebGL scene. It is built when this mounts, rebuilt when
 * the browser took the context away, and torn down when the person leaves the
 * section: `useWebglSurface` then hands the context back, so coming and going
 * does not use up the page's contexts. A change of the graphics level mounts
 * this component anew (its key in `FactoryView`); the engine must never be
 * rebuilt under a live guard, which would read the released context as a loss.
 */

export interface FactoryWorldProps {
  orders: FactoryOrder[];
  quality: Quality;
  say: Say;
  /** Reduced motion. */
  still: boolean;
  /** False while an overlay (the handheld, the bench) has the keyboard. */
  inputEnabled: boolean;
  callbacks: EngineCallbacks;
  engineRef: MutableRefObject<FactoryEngine | null>;
}

/** The engine on its element, for checks driven from outside the page. */
type FactoryHost = HTMLDivElement & { factoryEngine?: FactoryEngine | null };

export function FactoryWorld({ orders, quality, say, still, inputEnabled, callbacks, engineRef }: FactoryWorldProps) {
  const host = useRef<FactoryHost>(null);
  const { generation } = useWebglSurface(host);
  const awake = useCanvasAwake(host);
  // The newest values, for an engine that is built once per graphics level.
  const latest = useRef({ orders, say, still, inputEnabled, callbacks });
  latest.current = { orders, say, still, inputEnabled, callbacks };

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const now = latest.current;
    const engine = new FactoryEngine(element, {
      quality,
      say: (key, vars) => latest.current.say(key, vars),
      still: now.still,
      callbacks: {
        onHud: (state) => latest.current.callbacks.onHud(state),
        onOpen: (sessionId) => latest.current.callbacks.onOpen(sessionId),
        onTalk: (sessionId) => latest.current.callbacks.onTalk(sessionId),
        onAnswer: (sessionId) => latest.current.callbacks.onAnswer?.(sessionId),
        onHandheld: () => latest.current.callbacks.onHandheld(),
      },
    });
    engine.setOrders(now.orders);
    engine.setInputEnabled(now.inputEnabled);
    engineRef.current = engine;
    element.factoryEngine = engine;
    return () => {
      engine.dispose();
      if (engineRef.current === engine) engineRef.current = null;
      element.factoryEngine = null;
    };
    // `quality` is fixed for the life of this component: see above.
  }, [generation, engineRef]);

  useEffect(() => { engineRef.current?.setOrders(orders); }, [orders, engineRef]);
  useEffect(() => { engineRef.current?.setSay(say); }, [say, engineRef]);
  useEffect(() => { engineRef.current?.setStill(still); }, [still, engineRef]);
  useEffect(() => { engineRef.current?.setAwake(awake); }, [awake, engineRef]);
  useEffect(() => { engineRef.current?.setInputEnabled(inputEnabled); }, [inputEnabled, engineRef]);

  return (
    <div ref={host} data-testid="factory-world" data-keyboard-capture="true" data-own-wheel-zoom
      className="factory-world absolute inset-0 overflow-hidden outline-none" />
  );
}
