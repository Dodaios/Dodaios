import { useEffect, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, GitPullRequest, LoaderCircle, Pin, RefreshCw, Search, X } from "lucide-react";
import { loadDeferredLocalePartition, useLocaleChunk, useT, useUiLanguage } from "@/i18n";
import { usePublishReviewFocus } from "@/store/reviewFocus";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/openExternal";
import { errorKey, getDetail, getInbox, keyOf, parseRef, rollup, urlOf, useSavedList, useText, type Ref, type Row } from "./api";
import { PullRequest, StatusIcon } from "./PullRequest";
import { ReviewMark } from "./ReviewMark";
import { AgentItem, AgentReview } from "./AgentReview";
import { useCards, useLabels } from "./agentWork";
import "./review.css";
import { useNavState } from "@/store/viewHistory";

function FeatureReviews({ open, onOpen }: { open: boolean; onOpen: () => void }) {
  const t = useT();
  const local = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
  const { data } = useQuery({
    queryKey: ["code-review", "preview-center"],
    queryFn: async () => {
      const result = await fetch("/api/agentic-ide/git/github/review/preview-center");
      return result.ok && (await result.json()).available === true;
    },
    enabled: local, retry: false, refetchInterval: 30000,
  });
  if (!data && !open) return null;
  return <button data-testid="feature-reviews" className="cr-group mb-2"
    aria-pressed={open} onClick={onOpen}>
    <GitPullRequest size={15}/>{t("nav.feature_reviews")}
  </button>;
}

const ReviewPane = ({ back }: { back: () => void }) => {
  const title = useT()("nav.feature_reviews");
  const lang = useUiLanguage();
  const t = useText();
  return <>
    <button className="cr-link m-2 self-start" onClick={back}>{t("back")}</button>
    <iframe title={title} src={`http://127.0.0.1:48970/#embedded/${lang}`}
      className="min-h-0 flex-1 border-0" />
  </>;
};

const scopes = ["mine", "direct", "team"] as const;
function useInbox(scope: string, search = "", enabled = true) {
  return useInfiniteQuery({
    queryKey: ["code-review", "inbox", scope, search], initialPageParam: "",
    queryFn: ({ pageParam }) => getInbox(scope, pageParam, search),
    getNextPageParam: (last) => last.next ?? undefined,
    staleTime: 30_000, retry: false, enabled, refetchOnWindowFocus: false,
  });
}

function Message({ error, retry }: { error: unknown; retry: () => void }) {
  const t = useText();
  const connect = errorKey(error) === "not_connected";
  return <div role="alert" className="space-y-3 p-4 text-sm">
    <p>{t(errorKey(error))}</p>
    {connect && <button className="cr-button" onClick={() => useEventStore.getState().setActiveSection("plugins")}>{t("connect")}</button>}
    <button className="cr-button" onClick={retry}>{t("retry")}</button>
  </div>;
}

function Item({ row, selected, pick }: { row: Row; selected: boolean; pick: (pr: Ref) => void }) {
  const t = useText();
  const lang = useUiLanguage();
  const names = row.agents?.map((a) => a.name || a.title).filter(Boolean).join(", ");
  const date = new Date(row.updatedAt);
  return <button className={cn("cr-item", selected && "bg-secondary")} onClick={() => pick(row)} aria-current={selected || undefined}>
    <span className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
      <span className="truncate">{row.repo} #{row.number}</span>
      <StatusIcon status={row.mergeable === "CONFLICTING" ? "CONFLICTING" : rollup(row)?.state} />
    </span>
    <span className="line-clamp-2 text-[13px] font-medium leading-[18px] [overflow-wrap:anywhere]">{row.title}</span>
    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
      {row.isDraft && <span>{t("draft")} ·</span>}
      <span className="truncate">{row.author?.login}</span>
      <time className="ml-auto shrink-0" dateTime={row.updatedAt} title={date.toLocaleString(lang)}>
        {date.toDateString() === new Date().toDateString() ? date.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })
          : date.toLocaleDateString(lang, { month: "short", day: "numeric" })}
      </time>
    </span>
    {names && <span className="flex items-center gap-1 text-xs text-primary" title={names}>{row.agents?.map((a) => <ReviewMark key={a.thread} label={a.name} small/>)}<span className="truncate">{names}</span></span>}
  </button>;
}

function Inbox({ mine }: { mine: ReturnType<typeof useInbox> }) {
  const login = mine.data?.pages[0]?.login ?? "offline";
  const l = useLabels();
  const [mode, setMode] = useNavState<"agents" | "github" | undefined>("code-review", "review-mode", undefined);
  const [agent, selectAgent] = useNavState("code-review", "review-agent", "");
  const [filter, filterAgents] = useState("");
  const { cards, list: index, waiting } = useCards(filter);
  const currentCard = cards.find((c) => c.id === agent) ?? cards[0];
  const connected = Boolean(mine.data) && errorKey(mine.error) !== "not_connected";
  const agents = !connected || mode === "agents" || (!mode && (waiting || cards.length > 0 || Boolean(filter)));
  const [limit, setLimit] = useState(30);
  const t = useText();
  const nav = useT();
  const searchLabel = !connected ? nav("quick_switch.sidebar_search") : agents ? l("search") : t("search");
  const client = useQueryClient();
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useNavState<Ref | null>("code-review", "review-pull", null);
  const [list, setList] = useState(true);
  const [reviews, setReviews] = useNavState("code-review", "review-features", false);
  const [folded, fold] = useState<string[]>(["recent"]);
  const [pins, setPins] = useSavedList("review:pins:" + login);
  const [recent, setRecent] = useSavedList("review:recent:" + login);
  const groups = { mine, direct: useInbox("direct", "", connected), team: useInbox("team", "", connected), search: useInbox("search", search, connected && Boolean(search)) };
  const sets = search ? (["search"] as const) : scopes;
  const rows = sets.flatMap((id) => groups[id].data?.pages.flatMap((page) => page.rows) ?? []);
  const current = agents ? null : selected ?? rows[0] ?? null;
  const key = current ? keyOf(current) : "";
  const detail = useQuery({
    queryKey: ["code-review", "detail", login, key],
    queryFn: () => getDetail(current!), enabled: Boolean(current), retry: false,
    refetchOnWindowFocus: false, staleTime: 30_000,
  });
  const pr = detail.data;
  // A GitHub request with multiple contributing sessions has no unique sidebar target.
  const link = pr?.agents?.length === 1 ? pr.agents[0] : null;
  const target = agents ? currentCard : link && cards.find((card) => card.thread === link.thread);
  usePublishReviewFocus(target ? {
    id: target.id, thread: target.thread, title: target.title, label: target.agent, agent: target.mark,
  } : link ? {
    id: "thread:" + link.thread, thread: link.thread, title: link.title, label: link.name, agent: "",
  } : null);
  const refresh = () => { void client.invalidateQueries({ queryKey: ["code-review"] }); };
  const pick = (row: Ref) => {
    setReviews(false);
    setMode("github");
    setSelected({ repo: row.repo, number: row.number });
    setList(false);
  };
  useEffect(() => {
    if (pr && pr.login === login) setRecent((items) => [key, ...items.filter((s) => s !== key)].slice(0, 10));
  }, [key, pr, login, setRecent]);
  const toggle = (id: string) => fold((old) => old.includes(id) ? old.filter((x) => x !== id) : [...old, id]);
  const saved = (items: string[], label: string) => items.length > 0 && !search && <div>
    <button className="cr-group" aria-expanded={!folded.includes(label)} onClick={() => toggle(label)}>
      {folded.includes(label) ? <ChevronRight size={14} /> : <ChevronDown size={14} />}{t(label)}
    </button>
    {!folded.includes(label) && items.map((item) => {
      const row = parseRef(item);
      return row && <button key={item} className="cr-saved" onClick={() => pick(row)}>
        {label === "pins" && <Pin size={12}/>}<span className="truncate">{item}</span>
      </button>;
    })}
  </div>;
  const togglePin = (id: string) => setPins((old) => old.includes(id) ? old.filter((p) => p !== id) : [id, ...old]);
  const switchMode = (next: "agents" | "github") => {
    setReviews(false);
    setMode(next); setInput(""); setSearch(""); filterAgents(""); setList(true);
  };
  const busy = index.isFetching || sets.some((s) => groups[s].isFetching) || detail.isFetching;
  return <div className={cn("cr-layout", !list && (reviews || (agents ? currentCard : current)) && "cr-detail-open")}>
    <aside className="cr-inbox" aria-label={nav("nav.code_review")}>
      <div className="flex items-center justify-between px-2 py-2">
        <h1 className="font-semibold">{nav("nav.code_review")}</h1>
        <button className="cr-icon" aria-label={t("refresh")} title={t("refresh")} disabled={busy} onClick={refresh}>
          <RefreshCw size={15} className={busy ? "animate-spin" : ""} />
        </button>
      </div>
      <FeatureReviews open={reviews} onOpen={() => { setReviews(true); setList(false); }} />
      {connected && <div className="cr-switch">
        <button aria-pressed={agents} onClick={() => switchMode("agents")}>{l("agents")}</button>
        <button aria-pressed={!agents} onClick={() => switchMode("github")}>GitHub</button>
      </div>}
      <form className="mx-1 mb-2 flex items-center gap-2 rounded-full bg-secondary/70 px-3 py-2" onSubmit={(e) => {
        e.preventDefault();
        setReviews(false);
        const ref = parseRef(input);
        if (connected && ref) { pick(ref); setSearch(""); }
        else if (agents) { filterAgents(input.trim()); selectAgent(""); setLimit(30); }
        else { setSearch(input.trim()); setSelected(null); }
      }}>
        <Search className="shrink-0 text-muted-foreground" size={15} />
        <input aria-label={searchLabel} className="min-w-0 flex-1 bg-transparent text-[13px] outline-none" placeholder={searchLabel}
          maxLength={256} value={input} onChange={(e) => { setInput(e.target.value); if (!e.target.value) { setSearch(""); filterAgents(""); } }}/>
        {input && <button type="button" className="text-muted-foreground" aria-label={t("clear")} onClick={() => { setInput(""); setSearch(""); filterAgents(""); }}><X size={14}/></button>}
      </form>
      <div className="min-h-0 flex-1 overflow-y-auto pb-5">
        {agents ? <>
          {index.isError && <Message error={index.error} retry={refresh}/>}
          {!cards.length && <div className="cr-empty">{waiting ? "…" : l("emptyAgents")}</div>}
          {cards.slice(0, limit).map((card) =>
            <AgentItem card={card} key={card.id} selected={card.id === currentCard?.id}
              link={!connected ? undefined : card.pulls[0] ?? rows.find((row) => row.agents?.some((a) => a.thread === card.thread))}
              pick={() => { setReviews(false); selectAgent(card.id); setList(false); }}/>)}
          {(cards.length > limit || index.hasNextPage) && <button className="cr-link m-3"
            onClick={() => { if (index.hasNextPage && limit >= cards.length) void index.fetchNextPage(); setLimit((n) => n + 30); }}>{t("more")}</button>}
        </> : <>
        {mine.error && <Message error={mine.error} retry={refresh}/>}
        {saved(pins, "pins")}
        {sets.map((id) => {
          const group = groups[id];
          const pages = group.data?.pages ?? [];
          const items = pages.flatMap((p) => p.rows);
          return <div key={id}>
            <button className="cr-group" aria-expanded={!folded.includes(id)} onClick={() => toggle(id)}>
              {folded.includes(id) ? <ChevronRight size={14}/> : <ChevronDown size={14}/>}{t(id)}
              <span className="ml-auto tabular-nums">{pages[0]?.total}</span>
            </button>
            {!folded.includes(id) && <>
              {group.error && <Message error={group.error} retry={() => void group.refetch()}/>}
              {group.isLoading && <LoaderCircle className="m-2 animate-spin" size={15}/>}
              {!items.length && group.isSuccess && <p className="px-3 py-1 text-xs text-muted-foreground">{t("empty")}</p>}
              {items.map((row) => <Item key={keyOf(row)} row={keyOf(row) === key && pr ? pr : row} selected={keyOf(row) === key} pick={pick}/>)}
              {group.hasNextPage && <button className="cr-link m-2" disabled={group.isFetching} onClick={() => void group.fetchNextPage()}>{t("more")}</button>}
            </>}
          </div>;
        })}
        {saved(recent, "recent")}
        </>}
      </div>
    </aside>
    <main className="cr-main">
      {reviews ? <ReviewPane back={() => { setReviews(false); setList(true); }} /> : agents ? (currentCard ? <AgentReview connected={connected} key={currentCard.id} card={currentCard} back={() => setList(true)}
        refresh={refresh} pins={pins} togglePin={togglePin} related={rows.filter((row) => row.agents?.some((a) => a.thread === currentCard.thread))}/> :
        <p className="cr-empty m-auto">{waiting ? "…" : l("emptyAgents")}</p>) : <>
      {detail.error && <div>
        <button className="cr-button m-2" onClick={() => setList(true)}>{t("back")}</button>
        <Message error={detail.error} retry={refresh}/>
        {current && <button className="cr-link mx-4" onClick={() => void openExternalUrl(urlOf(current))}>{t("github")}</button>}
      </div>}
      {!detail.error && (pr ? <PullRequest key={key + pr.headRefOid + pr.baseRefOid} pr={pr} back={() => setList(true)}
        pinned={pins.includes(key)} togglePin={() => togglePin(key)}
        refresh={refresh} /> : <div className="m-auto flex flex-col items-center gap-3 text-muted-foreground">
          {busy ? <LoaderCircle size={20} className="animate-spin"/> : <><GitPullRequest size={26}/>{t("select")}</>}
        </div>)}
      </>}
    </main>
  </div>;
}

export default function CodeReviewView() {
  const lang = useUiLanguage();
  const mine = useInbox("mine");
  const ready = useLocaleChunk("agent_reviews");
  useEffect(() => { void loadDeferredLocalePartition("ide", lang); }, [lang]);
  return <div className="cr-root" data-testid="code-review">
    {ready ? <Inbox mine={mine}/> : <LoaderCircle className="m-auto animate-spin"/>}
  </div>;
}
