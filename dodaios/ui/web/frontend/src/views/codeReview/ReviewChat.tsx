import { BrandedSelect } from "@/components/ui/select";
import { useEffect, useMemo, useState } from "react";
import { ArrowUp, Bot, ChevronDown, MessageSquare, Settings2, Square } from "lucide-react";
import { createAgentChatStore } from "@/store/agentChat";
import { AgentChatStoreProvider } from "@/components/agentchat/AgentChatStoreContext";
import { AgentTimeline } from "@/components/agentchat/AgentTimeline";
import { runningTurn } from "@/components/agentchat/reduce";
import { withOutbox } from "@/components/agentchat/outbox";
import { useStickToBottom } from "@/hooks/useStickToBottom";
import { keyOf, urlOf, useText, type Detail } from "./api";

const conversations = new Map<string, string>();

export function ReviewChat({ pr }: { pr: Detail }) {
  const t = useText();
  const id = pr.login + ":" + keyOf(pr);
  const [expanded, expand] = useState(false);
  const [settings, configure] = useState(false);
  const [value, setValue] = useState("");
  const [criteria, setCriteria] = useState(() => {
    try { return localStorage.getItem("review:criteria:" + pr.login) ?? ""; }
    catch (error) { console.warn("Review preferences unavailable", error); return ""; }
  });
  const [store] = useState(() => createAgentChatStore("agent", "pr-review", { voice: false }));
  const timeline = store((s) => s.timeline);
  const outbox = store((s) => s.outbox);
  const busy = store((s) => s.busy);
  const error = store((s) => s.lastError || s.catalogError);
  const session = store((s) => s.activeSessionId);
  const draft = store((s) => s.draft);
  const catalog = store((s) => s.catalog);
  const connections = store((s) => s.connections);
  const options = useMemo(() => store.getState().providerOptions(), [store, catalog, connections]);
  const provider = options.find((x) => x.id === draft.provider);
  const running = Boolean(runningTurn(timeline)) || busy;
  const scroll = useStickToBottom();
  useEffect(() => {
    const saved = conversations.get(id);
    if (saved) store.getState().openSession(saved);
    return () => store.getState().disconnect();
  }, [store, id]);
  const prepare = () => {
    if (!expanded) {
      expand(true);
      void store.getState().loadCatalog();
    }
  };
  const submit = async () => {
    if (running || !value.trim() || !provider || !provider.connected) return;
    if (!session) {
      const mode = ["plan", "ask", "default"].find((m) => provider.permission_modes.some((p) => p.id === m));
      if (mode) await store.getState().setDraft({ permissionMode: mode });
    }
    const question = value.trim();
    setValue("");
    const context = urlOf(pr) + " · " + pr.headRefOid;
    const prompt = context + "\n" + t("readOnly") + "\n\n" + question;
    const result = await store.getState().send(prompt, [], [], (s) => conversations.set(id, s.session_id));
    if (result === "failed") setValue((typed) => [question, typed].filter(Boolean).join("\n"));
  };
  return <AgentChatStoreProvider store={store}>
    <section className="cr-chat">
      {expanded && <div className="mb-2 min-h-0 overflow-auto">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
          <Bot size={16}/>
          {session ? <span>{provider?.label} · {draft.model}</span> :
            <BrandedSelect className="min-w-0 max-w-48 bg-background" ariaLabel={t("agent")}
              value={draft.provider} onValueChange={provider => void store.getState().setDraft({ provider })}
              options={options.map(p => ({ value: p.id, label: p.label, disabled: !p.connected }))} />}
          <button className="cr-link" onClick={() => setValue([value, criteria.trim() || t("criteria")].filter(Boolean).join("\n"))}>{t("ai")}</button>
          <button className="cr-icon" aria-label={t("criteriaLabel")} onClick={() => configure(!settings)}><Settings2 size={15}/></button>
          <button className="cr-icon ml-auto" aria-label={t("less")} onClick={() => expand(false)}><ChevronDown size={16}/></button>
        </div>
        {settings && <div className="mb-2 space-y-2 text-xs text-muted-foreground">
          <p>{t("readOnly")}</p>
          <textarea aria-label={t("criteriaLabel")} className="cr-input" value={criteria} placeholder={t("criteria")} onChange={(e) => setCriteria(e.target.value)}/>
          <button className="cr-button" onClick={() => {
            try { localStorage.setItem("review:criteria:" + pr.login, criteria.trim()); }
            catch (error) { console.warn("Cannot save review preferences", error); }
            configure(false);
          }}>{t("criteriaSave")}</button>
        </div>}
        {catalog && !provider?.connected && !session && <p role="status">{t("noAgent")}</p>}
        <div className="max-h-[34vh] overflow-y-auto" ref={scroll.rootRef}>
          <div className="space-y-3" ref={scroll.contentRef}>
            <AgentTimeline items={withOutbox(timeline.items, outbox, session)} assistantName={provider?.label || t("agent")} providerLabel={(id) => store.getState().providerById(id)?.label || id} modelLabel={(_, model) => model} onDecide={store.getState().decide}/>
          </div>
        </div>
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
      </div>}
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <button type="button" className="cr-icon" aria-label={t("ask")} onClick={prepare}><MessageSquare size={16}/></button>
        <textarea className="min-w-0 flex-1 resize-none bg-transparent py-1 text-[13px] outline-none" rows={expanded ? 3 : 1}
          aria-label={t("ask")} placeholder={t("ask")} value={value} onFocus={prepare} onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit(); } }}/>
        {running ? <button className="cr-icon" type="button" aria-label={t("stop")} onClick={() => void store.getState().cancel()}><Square size={15}/></button> :
          <button className="cr-icon cr-primary" aria-label={t("send")} type="submit" disabled={!value.trim() || !provider?.connected}><ArrowUp size={16}/></button>}
      </form>
    </section>
  </AgentChatStoreProvider>;
}
