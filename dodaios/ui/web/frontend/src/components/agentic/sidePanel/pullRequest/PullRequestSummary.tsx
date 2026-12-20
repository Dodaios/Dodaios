import { useEffect, useState } from "react";
import { ArrowDownUp, Bot, Check, ListFilter, Pencil, Plus, Tag, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { Markdown } from "@/views/codeReview/PullRequest";
import { urlOf, type Detail } from "@/views/codeReview/api";
import {
  canWrite, conversation, ordered, reviewers, showsItem,
  type CommentFilter, type ConversationItem, type PullRequestCheck, type ReviewOutcome,
} from "./pullRequestModel";
import {
  Avatar, CheckIcon, DecisionGlyph, GHOST_XS, ICON_XS, LabelChip, MetaRow, POPUP, Section, useAgo, usePopover, usePrText,
} from "./pullRequestParts";
import type { RunDecision } from "./PullRequestActions";

const FILTER_KEY = "dodaios.agenticIde.pullRequest.comments.v2";
/** Conversations drawn before "show older". */
export const COMMENT_PAGE = 10;

function storedFilter(): CommentFilter {
  try {
    const raw = JSON.parse(localStorage.getItem(FILTER_KEY) ?? "null") as Partial<CommentFilter> | null;
    return { bots: raw?.bots === true, settled: raw?.settled === true };
  } catch {
    return { bots: false, settled: false };
  }
}

/** Sections stay folded the way the reader left them while the panel lives. */
const folded = new Map<string, boolean>();
function useFold(key: string, initial: boolean): [boolean, () => void] {
  const [open, setOpen] = useState(() => folded.get(key) ?? initial);
  return [open, () => { folded.set(key, !open); setOpen(!open); }];
}

const RING: Record<ReviewOutcome, string> = {
  approved: "ring-success", "changes-requested": "ring-amber-500", commented: "ring-border", dismissed: "ring-border",
};

function ReviewerPicker({ run }: { run: RunDecision }) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const [login, setLogin] = useState("");
  const send = async () => {
    if (login.trim() && await run({ action: "REVIEWER", text: login.trim() })) { setLogin(""); setOpen(false); }
  };
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-add-reviewer" aria-label={t("add_reviewer")} title={t("add_reviewer")}
      className={ICON_XS} onClick={() => setOpen(!open)}><Plus className="h-3.5 w-3.5" /></button>
    {open && <form className={cn(POPUP, "absolute left-0 top-full mt-1 w-56 p-2")} onSubmit={(event) => { event.preventDefault(); void send(); }}>
      <input autoFocus aria-label={t("reviewer_login")} placeholder={t("reviewer_login")} value={login} maxLength={100}
        onChange={(event) => setLogin(event.target.value)} data-testid="pr-reviewer-input"
        className="h-7 w-full rounded-md border border-border bg-background px-2 text-xs outline-none focus:border-muted-foreground" />
    </form>}
  </div>;
}

function LabelPicker({ pr, run }: { pr: Detail; run: RunDecision }) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const [filter, setFilter] = useState("");
  const applied = new Set(pr.labels.nodes.map((label) => label.name));
  const choices = (pr.repository.labels?.nodes ?? []).filter((label) => label.name.toLowerCase().includes(filter.toLowerCase()));
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-add-label" aria-label={t("edit_labels")} title={t("edit_labels")}
      className={ICON_XS} onClick={() => setOpen(!open)}><Tag className="h-3.5 w-3.5" /></button>
    {open && <div className={cn(POPUP, "absolute left-0 top-full mt-1 w-60")}>
      <input autoFocus aria-label={t("filter_labels")} placeholder={t("filter_labels")} value={filter}
        onChange={(event) => setFilter(event.target.value)}
        className="mb-1 h-7 w-full rounded-md border border-border bg-background px-2 text-xs outline-none focus:border-muted-foreground" />
      <div className="max-h-60 overflow-y-auto">
        {choices.length === 0 && <p className="px-2 py-1.5 text-xs text-muted-foreground">{t("no_labels")}</p>}
        {choices.map((label) => {
          const on = applied.has(label.name);
          return <button key={label.name} type="button" role="menuitemcheckbox" aria-checked={on} data-testid="pr-label-choice"
            onClick={() => void run({ action: on ? "REMOVE_LABEL" : "ADD_LABEL", text: label.name })}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary">
            <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">{on && <Check className="h-3.5 w-3.5" />}</span>
            <LabelChip name={label.name} color={label.color} />
          </button>;
        })}
      </div>
    </div>}
  </div>;
}

function Reply({ thread, run, pending }: { thread: string; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const [text, setText] = useState<string | null>(null);
  if (text === null) {
    return <button type="button" data-testid="pr-thread-reply" className={GHOST_XS} onClick={() => setText("")}>{t("reply")}</button>;
  }
  const send = async () => { if (text.trim() && await run({ action: "REPLY", thread, text })) setText(null); };
  return <form className="mt-2 w-full" onSubmit={(event) => { event.preventDefault(); void send(); }}>
    <textarea autoFocus rows={2} aria-label={t("reply")} placeholder={t("reply_placeholder")} value={text} maxLength={65536}
      onChange={(event) => setText(event.target.value)} data-testid="pr-thread-reply-input"
      onKeyDown={(event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); void send(); } }}
      className="block w-full resize-y rounded-md border border-border bg-background p-2 text-xs outline-none focus:border-muted-foreground" />
    <div className="mt-1.5 flex justify-end gap-1">
      <button type="button" className={GHOST_XS} onClick={() => setText(null)}>{t("cancel")}</button>
      <button type="submit" data-testid="pr-thread-reply-send" disabled={!text.trim() || pending !== null}
        className="inline-flex h-6 items-center rounded-md bg-secondary px-2 text-xs font-medium hover:bg-surface-raised disabled:opacity-50">
        {pending === "REPLY" ? t("sending") : t("reply")}
      </button>
    </div>
  </form>;
}

function ConversationCard({ item, run, pending }: { item: ConversationItem; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const ago = useAgo();
  const [first, ...replies] = item.notes;
  const verdict = item.state && item.state !== "COMMENTED" ? t(`review_state.${item.state}`) : "";
  const thread = item.thread;
  return <article data-testid="pr-comment" className={cn("rounded-lg border border-border/60", item.settled && "opacity-75")}>
    <div className="px-3 py-2.5">
      <h3 className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
        <span className="inline-flex min-w-0 items-center gap-1.5 self-center font-medium text-foreground">
          <Avatar actor={item.author} />
          <span className="truncate">{item.author?.login ?? t("ghost")}</span>
          {item.bot && <Bot className="h-3 w-3 shrink-0 text-muted-foreground" aria-label={t("bot")} />}
        </span>
        {verdict && <span className={cn(item.state === "APPROVED" && "text-success", item.state === "CHANGES_REQUESTED" && "text-amber-600 dark:text-amber-400")}>{verdict}</span>}
        <button type="button" className="text-muted-foreground hover:text-foreground hover:underline" disabled={!item.url}
          title={new Date(item.createdAt).toLocaleString()} onClick={() => void openWebLink(item.url)}>
          <time dateTime={item.createdAt}>{ago(item.createdAt)}</time>
        </button>
        {item.settled && <span className="text-muted-foreground">{t(item.kind === "review" ? "dismissed" : "resolved")}</span>}
      </h3>
      {item.path && <div className="mt-2 flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
        <span className="truncate font-mono" title={item.path}>{item.path}</span>
        {item.outdated && <span className="shrink-0">{t("outdated")}</span>}
      </div>}
      {first && <div className="mt-2 text-xs [&_.cr-prose]:text-xs"><Markdown text={first.body} /></div>}
    </div>
    {replies.length > 0 && <div className="space-y-3 border-t border-border/60 px-3 py-2.5">
      {replies.map((note) => <div key={note.url || note.createdAt}>
        <div className="flex items-baseline gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 self-center font-medium"><Avatar actor={note.author} size={14} />{note.author?.login ?? t("ghost")}</span>
          <button type="button" className="text-muted-foreground hover:text-foreground hover:underline" onClick={() => void openWebLink(note.url)}>{ago(note.createdAt)}</button>
        </div>
        <div className="mt-1 text-xs [&_.cr-prose]:text-xs"><Markdown text={note.body} /></div>
      </div>)}
    </div>}
    {thread && (thread.canReply || thread.canResolve || thread.canUnresolve || thread.more > 0) &&
      <div className="flex flex-wrap items-center gap-1 border-t border-border/60 px-2 py-1.5">
        {thread.more > 0 && <button type="button" className={GHOST_XS} onClick={() => void openWebLink(item.url)}>{t("more_replies", { count: thread.more })}</button>}
        {thread.canReply && <Reply thread={thread.id} run={run} pending={pending} />}
        <span className="flex-1" />
        {item.settled ? thread.canUnresolve && <button type="button" data-testid="pr-thread-unresolve" disabled={pending !== null}
          className={GHOST_XS} onClick={() => void run({ action: "UNRESOLVE", thread: thread.id })}>{t("unresolve")}</button>
          : thread.canResolve && <button type="button" data-testid="pr-thread-resolve" disabled={pending !== null}
            className={GHOST_XS} onClick={() => void run({ action: "RESOLVE", thread: thread.id })}>
            <Check className="h-3 w-3" />{t("resolve_thread")}
          </button>}
      </div>}
  </article>;
}

function FilterMenu({ filter, setFilter, hidden }: { filter: CommentFilter; setFilter: (next: CommentFilter) => void; hidden: number }) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const option = (key: keyof CommentFilter, label: string) =>
    <button type="button" role="menuitemcheckbox" aria-checked={filter[key]} data-testid={`pr-filter-${key}`}
      onClick={() => setFilter({ ...filter, [key]: !filter[key] })}
      className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-secondary">
      <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">{filter[key] && <Check className="h-3.5 w-3.5" />}</span>{label}
    </button>;
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-comment-filter" aria-label={t("filter_comments")} aria-expanded={open}
      onClick={() => setOpen(!open)} className={GHOST_XS}>
      <ListFilter aria-hidden className="h-3 w-3" />{hidden > 0 ? t("hidden", { count: hidden }) : t("filter")}
    </button>
    {open && <div role="menu" className={cn(POPUP, "absolute right-0 top-full mt-1 w-52")}>
      <p className="px-2 py-1 text-[11px] font-medium text-muted-foreground">{t("show")}</p>
      {option("bots", t("filter_bots"))}
      {option("settled", t("filter_settled"))}
    </div>}
  </div>;
}

function Description({ pr, run, pending }: { pr: Detail; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const [open, toggle] = useFold("description", true);
  const [editing, setEditing] = useState<string | null>(null);
  const save = async () => { if (editing !== null && await run({ action: "BODY", text: editing })) setEditing(null); };
  const editable = pr.viewerCanUpdate && pr.state === "OPEN";
  return <Section testId="pr-description" title={t("description")} open={open} toggle={toggle}>
    {editing !== null ? <div>
      <textarea autoFocus aria-label={t("description")} placeholder={t("describe")} rows={8} value={editing} maxLength={65536}
        onChange={(event) => setEditing(event.target.value)}
        className="block w-full resize-y rounded-md border border-border bg-background p-2 font-mono text-xs outline-none focus:border-muted-foreground" />
      <div className="mt-1.5 flex justify-end gap-1">
        <button type="button" className={GHOST_XS} onClick={() => setEditing(null)}>{t("cancel")}</button>
        <button type="button" data-testid="pr-save-description" disabled={pending !== null} onClick={() => void save()}
          className="inline-flex h-6 items-center rounded-md bg-accent px-2 text-xs font-medium text-accent-foreground hover:bg-accent/90 disabled:opacity-50">
          {pending === "BODY" ? t("saving") : t("save")}
        </button>
      </div>
    </div> : <div className="group flex items-start gap-1">
      <div className="min-w-0 flex-1 text-xs [&_.cr-prose]:text-[13px]">
        {pr.body?.trim() ? <Markdown text={pr.body} /> : <p className="italic text-muted-foreground">{t("no_description")}</p>}
      </div>
      {editable && <button type="button" aria-label={t("edit_description")} data-testid="pr-edit-description"
        className={cn(ICON_XS, "opacity-0 group-hover:opacity-100 focus-visible:opacity-100")} onClick={() => setEditing(pr.body ?? "")}>
        <Pencil className="h-3.5 w-3.5" />
      </button>}
    </div>}
  </Section>;
}

/** Reviewers and labels, then the description, the checks and the conversation. */
export function PullRequestSummary({ pr, checks, run, pending }: {
  pr: Detail; checks: PullRequestCheck[]; run: RunDecision; pending: string | null;
}) {
  const t = usePrText();
  const [checksOpen, toggleChecks] = useFold("checks", false);
  const [commentsOpen, toggleComments] = useFold("comments", true);
  const [filter, setFilter] = useState(storedFilter);
  const [order, setOrder] = useState<"newest" | "oldest">("newest");
  const [shown, setShown] = useState(COMMENT_PAGE);
  useEffect(() => {
    try {
      localStorage.setItem(FILTER_KEY, JSON.stringify(filter));
    } catch {
      /* a convenience only */
    }
  }, [filter]);
  const isOpen = pr.state === "OPEN";
  const manage = isOpen && (canWrite(pr) || pr.repository.viewerPermission === "TRIAGE");
  const people = reviewers(pr);
  const items = conversation(pr);
  const visible = items.filter((item) => showsItem(item, filter));
  // The newest conversations are the ones kept when the list is long.
  const recent = ordered(visible, "newest").slice(0, shown);
  const list = order === "newest" ? recent : [...recent].reverse();
  const count = pr.comments.totalCount + pr.reviewThreads.nodes.reduce((sum, thread) => sum + thread.comments.totalCount, 0)
    + pr.reviews.nodes.filter((review) => review.body.trim()).length;
  return <div data-testid="pr-summary">
    <section className="space-y-2 px-4 pb-1 pt-2.5">
      <MetaRow icon={<Users />} label={t("reviewers")}>
        <span className="flex min-w-0 flex-wrap items-center gap-1.5">
          {people.length === 0 && !pr.reviewDecision && <span className="text-muted-foreground">{t("none")}</span>}
          {people.length > 0 && <span className="flex items-center -space-x-1" data-testid="pr-reviewers">
            {people.map((entry) => <span key={entry.login} title={entry.outcome ? `${entry.login}: ${t(`outcome.${entry.outcome}`)}` : entry.login}
              className={cn("relative rounded-full hover:z-10", entry.outcome && "ring-2 ring-offset-1 ring-offset-background", entry.outcome && RING[entry.outcome], entry.stale && "opacity-60")}>
              <Avatar actor={entry} size={18} />
              <span className="sr-only">{entry.login}{entry.outcome ? `: ${t(`outcome.${entry.outcome}`)}` : ""}</span>
            </span>)}
          </span>}
          {pr.reviewDecision && <DecisionGlyph decision={pr.reviewDecision} labeled />}
          {isOpen && (manage || pr.viewerDidAuthor) && <ReviewerPicker run={run} />}
        </span>
      </MetaRow>
      {(pr.labels.nodes.length > 0 || manage) && <MetaRow icon={<Tag />} label={t("labels")}>
        <span className="flex min-w-0 flex-wrap items-center gap-1">
          {pr.labels.nodes.length === 0 && <span className="text-muted-foreground">{t("none")}</span>}
          {pr.labels.nodes.map((label) => <LabelChip key={label.name} name={label.name} color={label.color} />)}
          {manage && <LabelPicker pr={pr} run={run} />}
        </span>
      </MetaRow>}
    </section>
    <Description pr={pr} run={run} pending={pending} />
    <Section testId="pr-checks" title={t("checks")} open={checksOpen} toggle={toggleChecks}>
      {checks.length === 0 ? <p className="text-xs text-muted-foreground">{t("checks_none_reported")}</p>
        : checks.map((check, index) => <button key={`${index}:${check.name}`} type="button" data-testid="pr-check" disabled={!check.url}
          onClick={() => void openWebLink(check.url)}
          className="flex w-full min-w-0 items-start gap-2 rounded-md px-2 py-2 text-left text-xs leading-5 hover:bg-secondary/60 disabled:hover:bg-transparent [&>svg]:mt-0.5">
          <CheckIcon status={check.status} />
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{check.name}</span>
          <span className="shrink-0 text-muted-foreground">{t(`check.${check.status}`)}</span>
        </button>)}
    </Section>
    <Section testId="pr-comments" title={t("comments", { count })} open={commentsOpen} toggle={toggleComments}
      actions={<div className="flex shrink-0 items-center gap-1">
        <FilterMenu filter={filter} setFilter={setFilter} hidden={items.length - visible.length} />
        <button type="button" data-testid="pr-comment-order" className={GHOST_XS}
          aria-label={t(order === "newest" ? "show_oldest_first" : "show_newest_first")}
          onClick={() => setOrder(order === "newest" ? "oldest" : "newest")}>
          <ArrowDownUp aria-hidden className="h-3 w-3" />{t(order === "newest" ? "newest_first" : "oldest_first")}
        </button>
      </div>}>
      {items.length === 0 ? <p className="py-2 text-xs text-muted-foreground">{t("no_comments")}</p>
        : visible.length === 0 ? <p className="py-2 text-xs text-muted-foreground">
          {items.length === 1 ? t("only_hidden") : t("all_hidden", { count: items.length })}
        </p> : <div className="space-y-3">
          {list.map((item) => <ConversationCard key={item.key} item={item} run={run} pending={pending} />)}
          {visible.length > shown && <button type="button" data-testid="pr-comments-older" className={cn(GHOST_XS, "w-full justify-center")}
            onClick={() => setShown(shown + COMMENT_PAGE)}>{t("show_older", { count: visible.length - shown })}</button>}
          {count > items.reduce((sum, item) => sum + item.notes.length, 0) &&
            <button type="button" className={cn(GHOST_XS, "w-full justify-center")} onClick={() => void openWebLink(urlOf(pr))}>{t("more_on_github")}</button>}
        </div>}
    </Section>
  </div>;
}
