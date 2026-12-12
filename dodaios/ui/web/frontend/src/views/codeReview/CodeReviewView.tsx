import { useEffect, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, ChevronDown, ChevronRight, GitPullRequest, LoaderCircle, Pin, RefreshCw, Search, X } from "lucide-react";
import { loadDeferredLocalePartition, useT, useUiLanguage } from "@/i18n";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/openExternal";
import { errorKey, getDetail, getInbox, keyOf, parseRef, rollup, urlOf, useSavedList, useText, type Ref, type Row } from "./api";
import { PullRequest, StatusIcon } from "./PullRequest";
import "./review.css";

const scopes = ["mine", "direct", "team"] as const;
function useInbox(scope: string, search = "", enabled = true) {
  return useInfiniteQuery({
    queryKey: ["code-review", "inbox", scope, search], initialPageParam: "",
    queryFn: ({ pageParam }) => getInbox(scope, pageParam, search),
    getNextPageParam: (last) => last.next ?? undefined,
    staleTime: 30_000, retry: false, enabled, refetchOnWindowFocus: false,
  });
}

// A bundle can update while an earlier desktop server is still hosting active chats.
function EarlierInbox({ refresh }: { refresh: () => void }) {
  const t = useText();
  const nav = useT();
  type Entry = Ref & { title: string };
  type Legacy = { connected: boolean; reason: string; mine: Entry[]; review_requested: Entry[] };
  const existing = useQuery({
    queryKey: ["code-review", "earlier"],
    queryFn: async () => {
      const response = await fetch("/api/agentic-ide/git/github/pull-requests");
      if (!response.ok) throw new Error("failed");
      return await response.json() as Legacy;
    }, retry: false,
  });
  return <div className="mx-auto w-full max-w-3xl overflow-auto p-6">
    <div className="mb-4 flex items-center justify-between">
      <h1 className="text-xl font-semibold">{nav("nav.code_review")}</h1>
      <button className="cr-button" onClick={() => { refresh(); void existing.refetch(); }}>{t("refresh")}</button>
    </div>
    {existing.isLoading ? <LoaderCircle size={16} className="animate-spin"/> :
      existing.data?.connected && !existing.data.reason ? <>
        <p className="mb-4 text-sm text-muted-foreground">{t("legacy")}</p>
        {(["mine", "review_requested"] as const).map((id) => <section key={id}>
          <h2 className="my-3 font-semibold">{t(id === "mine" ? id : "direct")}</h2>
          {existing.data[id].length === 0 && <p>{t("empty")}</p>}
          {existing.data[id].map((row) => <button key={keyOf(row)} className="cr-item border-b border-border" onClick={() => void openExternalUrl(urlOf(row))}>
            <span className="text-xs text-muted-foreground">{keyOf(row)}</span>{row.title}
          </button>)}
        </section>)}
      </> : <Message error={existing.data?.connected === false ? new Error("not_connected") : existing.error} retry={refresh}/>}
  </div>;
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
    {names && <span className="flex items-center gap-1 text-xs text-primary" title={names}><Bot size={14}/><span className="truncate">{names}</span></span>}
  </button>;
}

function Inbox({ mine }: { mine: ReturnType<typeof useInbox> }) {
  const login = mine.data!.pages[0].login;
  const t = useText();
  const nav = useT();
  const client = useQueryClient();
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Ref | null>(null);
  const [list, setList] = useState(true);
  const [folded, fold] = useState<string[]>(["recent"]);
  const [pins, setPins] = useSavedList("review:pins:" + login);
  const [recent, setRecent] = useSavedList("review:recent:" + login);
  const groups = { mine, direct: useInbox("direct"), team: useInbox("team"), search: useInbox("search", search, Boolean(search)) };
  const sets = search ? (["search"] as const) : scopes;
  const rows = sets.flatMap((id) => groups[id].data?.pages.flatMap((page) => page.rows) ?? []);
  const current = selected ?? rows[0] ?? null;
  const key = current ? keyOf(current) : "";
  const detail = useQuery({
    queryKey: ["code-review", "detail", login, key],
    queryFn: () => getDetail(current!), enabled: Boolean(current), retry: false,
    refetchOnWindowFocus: false, staleTime: 30_000,
  });
  const pr = detail.data;
  const refresh = () => { void client.invalidateQueries({ queryKey: ["code-review"] }); };
  const pick = (row: Ref) => {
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
  const busy = sets.some((s) => groups[s].isFetching) || detail.isFetching;
  return <div className={cn("cr-layout", !list && current && "cr-detail-open")}>
    <aside className="cr-inbox" aria-label={nav("nav.code_review")}>
      <div className="flex items-center justify-between px-2 py-2">
        <h1 className="font-semibold">{nav("nav.code_review")}</h1>
        <button className="cr-icon" aria-label={t("refresh")} title={t("refresh")} disabled={busy} onClick={refresh}>
          <RefreshCw size={15} className={busy ? "animate-spin" : ""} />
        </button>
      </div>
      <form className="mx-1 mb-2 flex items-center gap-2 rounded-full bg-secondary/70 px-3 py-2" onSubmit={(e) => {
        e.preventDefault();
        const ref = parseRef(input);
        if (ref) { pick(ref); setSearch(""); }
        else { setSearch(input.trim()); setSelected(null); }
      }}>
        <Search className="shrink-0 text-muted-foreground" size={15} />
        <input aria-label={t("search")} className="min-w-0 flex-1 bg-transparent text-[13px] outline-none" placeholder={t("search")}
          maxLength={256} value={input} onChange={(e) => { setInput(e.target.value); if (!e.target.value) setSearch(""); }}/>
        {input && <button type="button" className="text-muted-foreground" aria-label={t("clear")} onClick={() => { setInput(""); setSearch(""); }}><X size={14}/></button>}
      </form>
      <div className="min-h-0 flex-1 overflow-y-auto pb-5">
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
      </div>
    </aside>
    <main className="cr-main">
      {detail.error && <div>
        <button className="cr-button m-2" onClick={() => setList(true)}>{t("back")}</button>
        <Message error={detail.error} retry={refresh}/>
        {current && <button className="cr-link mx-4" onClick={() => void openExternalUrl(urlOf(current))}>{t("github")}</button>}
      </div>}
      {!detail.error && (pr ? <PullRequest key={key + pr.headRefOid + pr.baseRefOid} pr={pr} back={() => setList(true)}
        pinned={pins.includes(key)} togglePin={() => setPins((old) => old.includes(key) ? old.filter((p) => p !== key) : [key, ...old])}
        refresh={refresh} /> : <div className="m-auto flex flex-col items-center gap-3 text-muted-foreground">
          {busy ? <LoaderCircle size={20} className="animate-spin"/> : <><GitPullRequest size={26}/>{t("select")}</>}
        </div>)}
    </main>
  </div>;
}

export default function CodeReviewView() {
  const lang = useUiLanguage();
  const mine = useInbox("mine");
  const t = useT();
  useEffect(() => { void loadDeferredLocalePartition("ide", lang); }, [lang]);
  return <div className="cr-root" data-testid="code-review">
    {errorKey(mine.error) === "unavailable" ? <EarlierInbox refresh={() => void mine.refetch()}/> : mine.data ? <Inbox mine={mine} key={mine.data.pages[0].login}/> :
      <div className="m-auto flex max-w-sm flex-col items-center text-center">
        <GitPullRequest className="mb-3 text-muted-foreground" size={28}/>
        <h1 className="font-semibold">{t("nav.code_review")}</h1>
        {mine.error ? <Message error={mine.error} retry={() => void mine.refetch()}/> : <LoaderCircle size={18} className="mt-3 animate-spin"/>}
      </div>}
  </div>;
}
