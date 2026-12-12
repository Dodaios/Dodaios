import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ArrowUpRight, Check, CornerDownLeft, Crosshair, History, MessageCircleQuestion, Plus, Send, Settings2, TramFront, X } from "lucide-react";

import { AgentMark } from "@/components/agentic/AgentMark";
import { fetchAgentChatCatalog, pickAgentChatFolder, type AgentChatProvider } from "@/lib/agentChatApi";
import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { cn } from "@/lib/utils";

import { clock, revisionDiff, verdictOf, type FactoryOrder } from "../data/orders";
import type { NewOrder, OrderSource, QuestionAnswer } from "../data/source";
import type { Say } from "../line/plateArt";
import type { Quality } from "../world/engine";
import { hashUnit as hueOfId } from "../world/textures";

/**
 * The handheld: the person's control of the works, wherever they stand.
 *
 * It lists the orders with their agents, shows an agent's question the moment
 * it is asked and sends the answer to that agent's thread, and starts new
 * orders with chosen agents or through the assistant. Every action names the
 * thread it goes to by its code, so the person sees where their words land.
 */

export type HandheldTab = "orders" | "ask" | "new" | "settings";

export interface FactorySettings {
  quality: Quality;
  /** Less camera motion: no head bob, no swaying, the tram is waiting at the first stop. */
  calm: boolean;
}

export interface HandheldProps {
  say: Say;
  orders: FactoryOrder[];
  source: OrderSource;
  tab: HandheldTab;
  onTab: (tab: HandheldTab) => void;
  /** The order in focus on the Orders tab. */
  selected: string | null;
  onSelect: (sessionId: string | null) => void;
  followed: string | null;
  stopOf: (sessionId: string) => number | null;
  onFollow: (sessionId: string | null) => void;
  onTram?: (stop: number) => void;
  onReplay?: (sessionId: string) => void;
  onOpenThread: (sessionId: string) => void;
  settings: FactorySettings;
  onSettings: (settings: FactorySettings) => void;
  onStartOver: () => void;
  onClose: () => void;
}

const STATE_TONE: Record<FactoryOrder["state"], string> = {
  question: "ask", working: "work", delivered: "good", failed: "bad", stopped: "idle", idle: "idle",
};

function hueStyle(order: FactoryOrder, hueOf: (id: string) => number): React.CSSProperties {
  return { ["--factory-hue" as string]: String(Math.round(hueOf(order.session_id) * 360)) };
}

function Chip({ tone, children }: { tone: string; children: ReactNode }) {
  return <span className="factory-chip" data-tone={tone}>{children}</span>;
}

function OrderRow({ order, say, active, followed, stop, onPick }: { order: FactoryOrder; say: Say; active: boolean; followed: boolean; stop: number | null; onPick: () => void }) {
  return (
    <button type="button" data-testid="factory-order-row" data-session={order.session_id} data-state={order.state}
      className={cn("factory-row", active && "is-active")} style={hueStyle(order, hueOfId)} onClick={onPick}>
      <span className="factory-row-stripe" aria-hidden />
      <AgentMark agent={order.agent} label={order.agent_label} variant="plain" size="sm" />
      <span className="min-w-0 flex-1 text-left">
        <span className="block truncate text-[13px] font-medium">{order.title || order.order?.text}</span>
        <span className="block truncate text-[11px] opacity-70">
          #{order.code} · {order.agent_label} · {stop === null ? say("handheld.no_line") : say("stop.name", { n: stop + 1 })}
        </span>
      </span>
      {followed && <Crosshair aria-hidden className="h-3.5 w-3.5 shrink-0 opacity-80" />}
      <Chip tone={STATE_TONE[order.state]}>{say(`bench.state.${order.state}`)}</Chip>
    </button>
  );
}

/** One open question, with its options and a field for the person's own words. */
function QuestionCard({ order, say, source, onDone }: { order: FactoryOrder; say: Say; source: OrderSource; onDone: () => void }) {
  const question = order.question;
  const [answers, setAnswers] = useState<(QuestionAnswer | null)[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!question) return null;
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
      onDone();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : say("handheld.send_failed"));
    } finally {
      setBusy(false);
    }
  };
  const single = question.prompts.length <= 1;
  const pick = (index: number, answer: QuestionAnswer) => {
    if (single) {
      void run(() => source.answer(order, [answer]));
      return;
    }
    setAnswers((known) => {
      const next = [...known];
      next[index] = answer;
      return next;
    });
  };
  const complete = question.prompts.every((_, index) => Boolean(answers[index]));
  return (
    <section data-testid="factory-question" data-session={order.session_id} className="factory-card" style={hueStyle(order, hueOfId)}>
      <header className="flex items-center gap-2">
        <AgentMark agent={order.agent} label={order.agent_label} variant="plain" size="sm" />
        <span className="min-w-0 flex-1 truncate text-[12px] font-semibold">{order.agent_label} · #{order.code}</span>
        <span className="text-[11px] opacity-60">{clock(question.asked_ms)}</span>
      </header>
      <p className="mt-1 truncate text-[11px] opacity-70">{order.title}</p>
      {question.kind === "approval" && (
        <>
          <p className="mt-2 text-[13px]">{say("handheld.approval", { tool: question.tool })}</p>
          {question.summary && <p className="factory-quote mt-1">{question.summary}</p>}
          <div className="mt-2 flex gap-2">
            <button type="button" disabled={busy} className="factory-button is-primary" onClick={() => void run(() => source.decide(order, true))}>
              <Check className="h-3.5 w-3.5" />{say("handheld.allow")}
            </button>
            <button type="button" disabled={busy} className="factory-button" onClick={() => void run(() => source.decide(order, false))}>
              <X className="h-3.5 w-3.5" />{say("handheld.decline")}
            </button>
          </div>
        </>
      )}
      {question.kind === "plan" && <p className="mt-2 text-[13px]">{say("handheld.plan_ready")}</p>}
      {question.kind === "question" && question.prompts.map((prompt, index) => (
        <div key={index} className="mt-2">
          <p className="text-[13px] leading-snug">{prompt.text}</p>
          <div className="mt-1.5 flex flex-col gap-1">
            {prompt.options.map((option, optionIndex) => {
              const chosen = answers[index];
              const on = chosen && "option" in chosen && chosen.option === optionIndex;
              return (
                <button key={optionIndex} type="button" disabled={busy} data-testid="factory-question-option"
                  className={cn("factory-option", on && "is-on")} onClick={() => pick(index, { option: optionIndex })}>
                  <span className="font-medium">{option.label}{prompt.recommended === optionIndex ? ` · ${say("handheld.recommended")}` : ""}</span>
                  {option.description && <span className="block text-[11px] opacity-70">{option.description}</span>}
                </button>
              );
            })}
          </div>
        </div>
      ))}
      {question.kind === "question" && !single && (
        <button type="button" disabled={busy || !complete} className="factory-button is-primary mt-2"
          onClick={() => void run(() => source.answer(order, answers.filter((answer): answer is QuestionAnswer => answer !== null)))}>
          <Send className="h-3.5 w-3.5" />{say("handheld.send_answers")}
        </button>
      )}
      {question.kind !== "approval" && (
        <form className="mt-2 flex gap-1.5" onSubmit={(event: FormEvent) => {
          event.preventDefault();
          const words = text.trim();
          if (!words) return;
          void run(async () => {
            if (question.kind === "question" && single) await source.answer(order, [{ text: words }]);
            else await source.send(order, words);
            setText("");
          });
        }}>
          <input value={text} onChange={(event) => setText(event.target.value)} disabled={busy} className="factory-input"
            data-testid="factory-question-reply" placeholder={say("handheld.reply_placeholder", { code: order.code })} />
          <button type="submit" disabled={busy || !text.trim()} className="factory-button is-primary" aria-label={say("handheld.send")}>
            <CornerDownLeft className="h-3.5 w-3.5" />
          </button>
        </form>
      )}
      {error && <p className="mt-1 text-[11px] text-[#ff8a72]">{error}</p>}
    </section>
  );
}

function OrderDetail({ order, props }: { order: FactoryOrder; props: HandheldProps }) {
  const { say, source } = props;
  const [text, setText] = useState("");
  const [sent, setSent] = useState<"" | "busy" | "sent" | "failed">("");
  const stop = props.stopOf(order.session_id);
  const diff = order.revision ? revisionDiff(order.revision) : null;
  const following = props.followed === order.session_id;
  const send = (event: FormEvent) => {
    event.preventDefault();
    const words = text.trim();
    if (!words) return;
    setSent("busy");
    source.send(order, words).then(() => { setText(""); setSent("sent"); }, () => setSent("failed"));
  };
  return (
    <section data-testid="factory-order-detail" className="factory-card" style={hueStyle(order, hueOfId)}>
      <p className="text-[13px] leading-snug">{order.order?.text || order.title}</p>
      <dl className="factory-facts mt-2">
        <dt>{say("handheld.fact.order")}</dt>
        <dd>{order.order ? say("handheld.fact.order_value", { n: order.order.number, time: clock(order.order.started_ms) }) : "–"}</dd>
        <dt>{say("handheld.fact.output")}</dt>
        <dd>{diff ? `${diff.name} · +${diff.added} −${diff.removed} · ${say("plate.revision", { n: order.revisions, files: order.files })}` : say("console.press.no_change")}</dd>
        <dt>{say("handheld.fact.check")}</dt>
        <dd>{order.check ? `${say(`plate.check_${verdictOf(order.check)}`)} · ${order.check.summary || order.check.command}` : say("bench.no_check")}</dd>
        <dt>{say("handheld.fact.where")}</dt>
        <dd>{stop === null ? say("handheld.no_line") : say("stop.name", { n: stop + 1 })}</dd>
      </dl>
      <div className="mt-2 flex flex-wrap gap-1.5">
        <button type="button" data-testid="factory-follow" className={cn("factory-button", following && "is-on")}
          onClick={() => props.onFollow(following ? null : order.session_id)}>
          <Crosshair className="h-3.5 w-3.5" />{say(following ? "handheld.following" : "handheld.follow")}
        </button>
        {stop !== null && (
          <button type="button" className="factory-button" onClick={() => props.onTram?.(stop)}>
            <TramFront className="h-3.5 w-3.5" />{say("handheld.tram_to", { n: stop + 1 })}
          </button>
        )}
        {stop !== null && (
          <button type="button" className="factory-button" onClick={() => props.onReplay?.(order.session_id)}>
            <History className="h-3.5 w-3.5" />{say("handheld.replay")}
          </button>
        )}
        {source.kind === "live" && (
          <button type="button" className="factory-button" onClick={() => props.onOpenThread(order.session_id)}>
            <ArrowUpRight className="h-3.5 w-3.5" />{say("handheld.open_thread")}
          </button>
        )}
      </div>
      <form className="mt-2 flex gap-1.5" onSubmit={send}>
        <input value={text} onChange={(event) => { setText(event.target.value); setSent(""); }} className="factory-input"
          data-testid="factory-order-message" placeholder={say("handheld.message_placeholder", { code: order.code })} />
        <button type="submit" disabled={sent === "busy" || !text.trim()} className="factory-button is-primary" aria-label={say("handheld.send")}>
          <Send className="h-3.5 w-3.5" />
        </button>
      </form>
      {sent === "sent" && <p className="mt-1 text-[11px] opacity-70">{say("handheld.sent_to", { code: order.code })}</p>}
      {sent === "failed" && <p className="mt-1 text-[11px] text-[#ff8a72]">{say("handheld.send_failed")}</p>}
    </section>
  );
}

interface Folder {
  id: string;
  name: string;
  path: string;
}

const offered = (known: string[], path: string) => (known.includes(path) ? known : [path, ...known]);

const AGENTS_RETRY_MS = 4000;

/** Choose agents, name a folder, say what is wanted: one new order per agent. */
function NewOrderForm({ say, source, onPlaced }: { say: Say; source: OrderSource; onPlaced: (sessionId: string) => void }) {
  const [agents, setAgents] = useState<AgentChatProvider[]>([]);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [cwd, setCwd] = useState("");
  const [others, setOthers] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [state, setState] = useState<"" | "busy" | "failed" | "placed" | "asked">("");
  const [listed, setListed] = useState(false);
  useEffect(() => {
    let live = true;
    let again = 0;
    // The agent list can take seconds right after the app starts, and a read
    // that failed is tried again: "none set up" is said only of a list that was read.
    const readAgents = () => {
      void fetchAgentChatCatalog("agent").then((catalog) => {
        if (!live) return;
        const coding = catalog.providers.filter((provider) => Boolean((provider as AgentChatProvider & { agent?: string }).agent));
        setAgents(coding);
        setListed(true);
        setCwd((known) => known || catalog.default_cwd || "");
        if (catalog.default_cwd) setOthers((known) => offered(known, catalog.default_cwd));
      }, () => { if (live) again = window.setTimeout(readAgents, AGENTS_RETRY_MS); });
    };
    readAgents();
    // Without the project list the default folder and the folder dialog remain.
    void fetchIdeProjects().then((reply) => {
      if (!live) return;
      setFolders(reply.projects.filter((project) => Boolean(project.path) && !project.archived).map((project) => ({ id: project.id, name: project.name, path: project.path })));
    }, () => undefined);
    return () => { live = false; window.clearTimeout(again); };
  }, []);
  const agentOf = (provider: AgentChatProvider) => (provider as AgentChatProvider & { agent?: string }).agent ?? "";
  // A folder that is no project (the default one, or one picked from the disk) stays on offer under its own name, newest first.
  const choices: Folder[] = [
    ...others.filter((path) => !folders.some((folder) => folder.path === path))
      .map((path) => ({ id: path, name: path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path, path })),
    ...folders,
  ];
  const place = async (event: FormEvent) => {
    event.preventDefault();
    const words = text.trim();
    if (!words || picked.length === 0) return;
    setState("busy");
    try {
      let last = "";
      for (const id of picked) {
        const provider = agents.find((entry) => entry.id === id);
        if (!provider) continue;
        const order: NewOrder = { provider: provider.id, agent: agentOf(provider), agentLabel: provider.label, cwd, text: words };
        last = await source.dispatch(order);
      }
      setText("");
      setState("placed");
      if (last) onPlaced(last);
    } catch {
      setState("failed");
    }
  };
  const ask = async () => {
    const words = text.trim();
    if (!words) return;
    setState("busy");
    try {
      await source.askAssistant(words);
      setText("");
      setState("asked");
    } catch {
      setState("failed");
    }
  };
  return (
    <form className="factory-card" data-testid="factory-new-order" onSubmit={(event) => void place(event)}>
      <p className="text-[12px] font-semibold">{say("handheld.new.agents")}</p>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {agents.map((provider) => {
          const on = picked.includes(provider.id);
          return (
            <button key={provider.id} type="button" data-testid="factory-agent-choice" data-agent={agentOf(provider)}
              className={cn("factory-option is-agent", on && "is-on")}
              onClick={() => setPicked((known) => (on ? known.filter((id) => id !== provider.id) : [...known, provider.id]))}>
              <AgentMark agent={agentOf(provider)} label={provider.label} variant="plain" size="sm" />
              <span>{provider.label}</span>
            </button>
          );
        })}
        {agents.length === 0 && <span className="text-[11px] opacity-60" data-testid="factory-agents-note">{say(listed ? "handheld.new.no_agents" : "handheld.new.agents_loading")}</span>}
      </div>
      <p id="factory-folder-label" className="mt-2 text-[12px] font-semibold">{say("handheld.new.folder")}</p>
      <div className="mt-1 flex max-h-[150px] flex-wrap gap-1.5 overflow-y-auto" role="radiogroup" aria-labelledby="factory-folder-label">
        {choices.map((folder) => (
          <button key={folder.id} type="button" role="radio" aria-checked={folder.path === cwd} title={folder.path}
            data-testid="factory-folder-choice" className={cn("factory-option", folder.path === cwd && "is-on")}
            onClick={() => setCwd(folder.path)}>
            {folder.name}
          </button>
        ))}
      </div>
      {/* Outside the list, so a long list of projects never scrolls it out of sight. */}
      {source.kind === "live" && (
        <button type="button" className="factory-button mt-1.5" data-testid="factory-pick-folder"
          onClick={() => { void pickAgentChatFolder(cwd || undefined).then((picked) => { if (picked) { setCwd(picked); setOthers((known) => offered(known, picked)); } }, () => undefined); }}>
          {say("handheld.new.other_folder")}
        </button>
      )}
      <label className="mt-2 block text-[12px] font-semibold" htmlFor="factory-request">{say("handheld.new.request")}</label>
      <textarea id="factory-request" value={text} onChange={(event) => { setText(event.target.value); setState(""); }} rows={4}
        data-testid="factory-new-text" className="factory-input mt-1 resize-none" placeholder={say("handheld.new.placeholder")} />
      <div className="mt-2 flex flex-wrap gap-1.5">
        <button type="submit" disabled={state === "busy" || !text.trim() || picked.length === 0 || !cwd} className="factory-button is-primary" data-testid="factory-place-order">
          <Plus className="h-3.5 w-3.5" />{say("handheld.new.place", { n: picked.length })}
        </button>
        <button type="button" disabled={state === "busy" || !text.trim()} className="factory-button" data-testid="factory-ask-assistant" onClick={() => void ask()}>
          <MessageCircleQuestion className="h-3.5 w-3.5" />{say("handheld.new.ask_assistant")}
        </button>
      </div>
      {state === "placed" && <p className="mt-1 text-[11px] opacity-70">{say("handheld.new.placed")}</p>}
      {state === "asked" && <p className="mt-1 text-[11px] opacity-70">{say("handheld.new.asked")}</p>}
      {state === "failed" && <p className="mt-1 text-[11px] text-[#ff8a72]">{say("handheld.send_failed")}</p>}
      <p className="mt-2 text-[11px] leading-snug opacity-60">{say(source.kind === "fixture" ? "handheld.new.note_fixture" : "handheld.new.note")}</p>
    </form>
  );
}

export function Handheld(props: HandheldProps) {
  const { say, orders, tab, onTab, settings } = props;
  const body = useRef<HTMLDivElement>(null);
  const asking = orders.filter((order) => order.question !== null);
  const selected = orders.find((order) => order.session_id === props.selected) ?? null;
  useEffect(() => { body.current?.focus({ preventScroll: true }); }, []);
  const tabs: { id: HandheldTab; label: string; icon: ReactNode; count?: number }[] = [
    { id: "orders", label: say("handheld.tab.orders"), icon: <TramFront className="h-3.5 w-3.5" />, count: orders.length },
    { id: "ask", label: say("handheld.tab.ask"), icon: <MessageCircleQuestion className="h-3.5 w-3.5" />, count: asking.length },
    { id: "new", label: say("handheld.tab.new"), icon: <Plus className="h-3.5 w-3.5" /> },
    { id: "settings", label: say("handheld.tab.settings"), icon: <Settings2 className="h-3.5 w-3.5" /> },
  ];
  return (
    <aside data-testid="factory-handheld" role="dialog" aria-label={say("handheld.title")} className="factory-handheld"
      onKeyDown={(event) => {
        if (event.key === "Escape" || (event.key === "Tab" && !(event.target as HTMLElement).closest("input, textarea, select"))) {
          event.preventDefault();
          event.stopPropagation();
          props.onClose();
        }
      }}>
      <div className="factory-handheld-antenna" aria-hidden />
      <header className="factory-handheld-head">
        <span className="factory-handheld-led" data-on={asking.length > 0 ? "1" : "0"} aria-hidden />
        <span className="flex-1 text-[12px] font-semibold uppercase tracking-[0.14em]">{say("handheld.title")}</span>
        {props.source.kind === "fixture" && <Chip tone="ask">{say("hud.fixture")}</Chip>}
        <button type="button" className="factory-icon-button" aria-label={say("handheld.close")} onClick={props.onClose}><X className="h-4 w-4" /></button>
      </header>
      <nav className="factory-tabs" role="tablist">
        {tabs.map((entry) => (
          <button key={entry.id} type="button" role="tab" aria-selected={tab === entry.id} data-testid={`factory-tab-${entry.id}`}
            className={cn("factory-tab", tab === entry.id && "is-on")} onClick={() => onTab(entry.id)}>
            {entry.icon}<span>{entry.label}</span>
            {entry.count ? <span className="factory-tab-count" data-alert={entry.id === "ask" ? "1" : "0"}>{entry.count}</span> : null}
          </button>
        ))}
      </nav>
      <div ref={body} tabIndex={-1} className="factory-handheld-body outline-none">
        {tab === "orders" && (
          <>
            {orders.length === 0 && <p className="factory-empty">{say("handheld.no_orders")}</p>}
            {orders.map((order) => (
              <div key={order.session_id}>
                <OrderRow order={order} say={say} active={selected?.session_id === order.session_id} followed={props.followed === order.session_id}
                  stop={props.stopOf(order.session_id)} onPick={() => props.onSelect(selected?.session_id === order.session_id ? null : order.session_id)} />
                {selected?.session_id === order.session_id && <OrderDetail order={order} props={props} />}
              </div>
            ))}
          </>
        )}
        {tab === "ask" && (
          <>
            {asking.length === 0 && <p className="factory-empty">{say("handheld.no_questions")}</p>}
            {asking.map((order) => <QuestionCard key={`${order.session_id}:${order.question?.id}`} order={order} say={say} source={props.source} onDone={() => undefined} />)}
          </>
        )}
        {tab === "new" && <NewOrderForm say={say} source={props.source} onPlaced={(sessionId) => { props.onSelect(sessionId); props.onFollow(sessionId); }} />}
        {tab === "settings" && (
          <section className="factory-card" data-testid="factory-settings">
            <p className="text-[12px] font-semibold">{say("settings.graphics")}</p>
            <div className="mt-1.5 flex gap-1.5">
              {(["high", "balanced", "reduced"] as const).map((quality) => (
                <button key={quality} type="button" data-testid={`factory-quality-${quality}`}
                  className={cn("factory-option flex-1 text-center", settings.quality === quality && "is-on")}
                  onClick={() => props.onSettings({ ...settings, quality })}>
                  {say(`settings.quality.${quality}`)}
                </button>
              ))}
            </div>
            <p className="mt-1 text-[11px] opacity-60">{say(`settings.quality_note.${settings.quality}`)}</p>
            <label className="mt-3 flex items-center gap-2 text-[13px]">
              <input type="checkbox" checked={settings.calm} data-testid="factory-calm"
                onChange={(event) => props.onSettings({ ...settings, calm: event.target.checked })} />
              {say("settings.calm")}
            </label>
            <p className="mt-1 text-[11px] opacity-60">{say("settings.calm_note")}</p>
            <p className="mt-3 text-[11px] opacity-60">{say("settings.sound_note")}</p>
            <button type="button" className="factory-button mt-3" onClick={props.onStartOver}>
              <History className="h-3.5 w-3.5" />{say("settings.start_over")}
            </button>
          </section>
        )}
      </div>
      <footer className="factory-handheld-foot">{say("handheld.foot")}</footer>
    </aside>
  );
}
