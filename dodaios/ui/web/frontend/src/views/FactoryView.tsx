import { useCallback, useMemo, useRef, useState } from "react";

import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { AlpineBase } from "@/components/alpine/AlpineBase";
import { forget } from "@/components/factory/data/memory";
import { fixtureWanted, orderSource } from "@/components/factory/data/source";
import { useFactoryOrders } from "@/components/factory/data/useFactoryOrders";
import { Handheld, type FactorySettings, type HandheldTab } from "@/components/factory/hud/Handheld";
import { Hud } from "@/components/factory/hud/Hud";
import type { Say } from "@/components/factory/line/plateArt";
import "@/components/factory/factory.css";
import { fill, useLocaleChunk, useT, useUiLanguage } from "@/i18n";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

/** Native Unreal stream and the accessible project/order surface. */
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
  const supported = typeof RTCPeerConnection !== "undefined";
  const [ordersOpen, setOrdersOpen] = useState(false);
  const ready = useLocaleChunk("factory");
  const t = useT();
  const say: Say = (key, vars) => fill(t(`factory.${key}`), vars ?? {});
  const [flatBase, setFlatBase] = useState(false);
  if (!ready) return <div className="factory-root" />;
  if (!supported && !flatBase) return <><OrderView />
    <button className="alpine-return" onClick={() => setFlatBase(true)}>{say("alpine.title")}</button>
  </>;
  return <><AlpineBase say={say} supported={supported} onOrders={() => setOrdersOpen(true)} />
    {ordersOpen && <OrderView onReturn={() => setOrdersOpen(false)} />}
  </>;
}

function OrderView({ onReturn }: { onReturn?: () => void }) {
  const ready = useLocaleChunk("factory");
  const t = useT();
  const language = useUiLanguage();
  const translate = useRef(t);
  translate.current = t;
  // One function per language, so the world repaints its signs only when the words change.
  const say = useCallback<Say>((key, vars) => fill(translate.current(`factory.${key}`), vars ?? {}), [language, ready]);
  const [settings, setSettings] = useState<FactorySettings>(storedSettings);
  const source = useMemo(() => orderSource(fixtureWanted()), []);
  const archived = useIdeThreadsStore((state) => state.archived);
  const reading = useFactoryOrders(source, ORDER_LIMIT, ready);
  const orders = useMemo(() => reading.orders.filter((order) => !(order.session_id in archived)), [reading.orders, archived]);

  const [handheld, setHandheld] = useState<{ open: boolean; tab: HandheldTab; selected: string | null }>({ open: !!onReturn, tab: "orders", selected: null });
  const [followed, setFollowed] = useState<string | null>(null);
  const [seenQuestions, setSeenQuestions] = useState<string[]>([]);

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
    if (onReturn) { onReturn(); return; }
    setHandheld((known) => ({ ...known, open: false }));
    document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true });
  };
  const toggle = useRef<() => void>(() => undefined);
  toggle.current = () => {
    if (handheld.open) closeHandheld();
    else openHandheld(orders.some((order) => order.question !== null) ? "ask" : "orders");
  };

  const exit = () => useEventStore.getState().setActiveSection("agentic-ide");
  const openThread = (sessionId: string) => openCodingThread(sessionId);

  if (!ready) return <div className="factory-root" data-testid="factory-view" />;
  return (
    <div className="factory-root" data-testid="factory-view" data-source={source.kind}>
      {!onReturn && (
        <div className="factory-fallback" data-testid="factory-fallback">
          <p className="text-[15px] font-semibold">{say("fallback.title")}</p>
          <p className="max-w-[52ch] text-[13px] opacity-80">{say("fallback.body")}</p>
        </div>
      )}
      <Hud say={say} hud={null} orders={orders} fixture={source.kind === "fixture"} offline={reading.failed}
        asking={handheld.open ? null : asking} onHandheld={() => toggle.current()} onAnswer={(sessionId) => openHandheld("ask", sessionId)} onExit={exit}
       />
      {handheld.open && (
        <Handheld say={say} orders={orders} source={source} tab={handheld.tab} onTab={(tab) => setHandheld((known) => ({ ...known, tab }))}
          selected={handheld.selected} onSelect={(selected) => setHandheld((known) => ({ ...known, selected }))}
          followed={followed} stopOf={() => null}
          onFollow={setFollowed}

          onOpenThread={openThread} settings={settings} onSettings={saveSettings}
          onStartOver={() => { forget(); closeHandheld(); }} onClose={closeHandheld} />
      )}

    </div>
  );
}
