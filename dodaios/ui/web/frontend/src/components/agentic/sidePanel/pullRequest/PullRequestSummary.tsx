import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowDownUp, Bot, CheckCircle2, ChevronDown, ChevronRight, CircleDashed, CircleMinus, ListFilter, MessageSquare,
  Pencil, Plus, Tag, Users, X, XCircle,
} from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useRunLocale } from "@/components/runs/format";
import { agoLabel } from "@/components/agentic/sidePanel/git/gitBadges";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { Markdown } from "@/views/codeReview/PullRequest";
import { urlOf, type Detail } from "@/views/codeReview/api";
import {
  canWrite, conversation, groupChecks, ordered, showsItem,
  type CheckStatus, type CommentFilter, type ConversationItem, type PullRequestCheck,
} from "./pullRequestModel";
import { usePrText, type RunDecision } from "./PullRequestActions";

const FILTER_KEY = "dodaios.agenticIde.pullRequest.comments.v1";

function storedFilter(): { filter: CommentFilter; order: "newest" | "oldest" } {
  try {
    const raw = JSON.parse(localStorage.getItem(FILTER_KEY) ?? "null") as Partial<CommentFilter & { order: string }> | null;
    return {
      filter: { bots: raw?.bots !== false, settled: raw?.settled !== false },
      order: raw?.order === "oldest" ? "oldest" : "newest",
    };
  } catch {
    return { filter: { bots: true, settled: true }, order: "newest" };
  }
}

export function useAgo() {
  const lang = useRunLocale();
  const t = useT();
  return (iso: string) => {
    const at = Date.parse(iso);
    return Number.isFinite(at) ? agoLabel(at / 1000, lang, t) : "";
  };
}

function MetaRow({ icon, label, children, action }: { icon: ReactNode; label: string; children: ReactNode; action?: ReactNode }) {
  return <div className="flex min-h-8 items-start gap-3 py-1 text-[12.5px]">
    <span className="flex w-24 shrink-0 items-center gap-1.5 pt-0.5 text-muted-foreground [&>svg]:h-3.5 [&>svg]:w-3.5">{icon}{label}</span>
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 pt-0.5">{children}{action}</div>
  </div>;
}

const ICON_BUTTON = "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function Section({ title, open, toggle, extra, children, testId }: {
  title: ReactNode; open: boolean; toggle: () => void; extra?: ReactNode; children: ReactNode; testId: string;
}) {
  return <section data-testid={testId} className="border-t border-border/70 py-2">
    <div className="flex min-h-8 items-center gap-1">
      <button type="button" aria-expanded={open} onClick={toggle}
        className="flex min-w-0 flex-1 items-center gap-1 text-left text-[12.5px] font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        {open ? <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" /> : <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />}
        {title}
      </button>
      {extra}
    </div>
    {open && <div className="pb-1 pt-1">{children}</div>}
  </section>;
}

const CHECK_LOOK: Record<CheckStatus, { icon: typeof CheckCircle2; tone: string }> = {
  success: { icon: CheckCircle2, tone: "text-success" },
  failure: { icon: XCircle, tone: "text-destructive" },
  action: { icon: CircleDashed, tone: "text-warning" },
  pending: { icon: CircleDashed, tone: "text-warning motion-safe:animate-spin" },
  skipped: { icon: CircleMinus, tone: "text-muted-foreground" },
};

export function CheckIcon({ status, className }: { status: CheckStatus; className?: string }) {
  const look = CHECK_LOOK[status];
  return <look.icon aria-hidden className={cn("h-3.5 w-3.5 shrink-0", look.tone, className)} />;
}

function Checks({ checks }: { checks: PullRequestCheck[] }) {
  const t = usePrText();
  const groups = groupChecks(checks);
  if (checks.length === 0) return <p className="px-1 text-[12px] text-muted-foreground">{t("checks_none")}</p>;
  return <div className="space-y-2">
    {(["attention", "running", "done"] as const).filter((group) => groups[group].length > 0).map((group) =>
      <div key={group}>
        <p className="px-1 pb-0.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{t(`checks_group.${group}`)} · {groups[group].length}</p>
        <ul>
          {groups[group].map((check, index) => <li key={`${check.name}:${index}`}>
            <button type="button" data-testid="pr-check" disabled={!check.url} onClick={() => void openWebLink(check.url)}
              className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-[12px] hover:bg-secondary/60 disabled:hover:bg-transparent">
              <CheckIcon status={check.status} />
              <span className="min-w-0 flex-1 truncate">{check.name}</span>
              <span className="shrink-0 text-muted-foreground">{t(`check.${check.status}`)}</span>
            </button>
          </li>)}
        </ul>
      </div>)}
  </div>;
}

function Comment({ item }: { item: ConversationItem }) {
  const t = usePrText();
  const ago = useAgo();
  const verdict = item.state && item.state !== "COMMENTED" ? t(`review_state.${item.state}`) : "";
  return <article data-testid="pr-comment" className="rounded-lg border border-border/70 bg-background/40 px-3 py-2">
    <header className="mb-1 flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11.5px] text-muted-foreground">
      {item.bot && <Bot className="h-3 w-3" aria-hidden />}
      <strong className="font-medium text-foreground">{item.author || t("ghost")}</strong>
      {verdict && <span className={cn(item.state === "APPROVED" && "text-success", item.state === "CHANGES_REQUESTED" && "text-destructive")}>{verdict}</span>}
      {item.path && <span className="min-w-0 truncate font-mono">{item.path}</span>}
      {item.settled && <span>· {t(item.kind === "review" ? "dismissed" : "resolved")}</span>}
      {item.outdated && <span>· {t("outdated")}</span>}
      <button type="button" className="ml-auto shrink-0 hover:text-foreground hover:underline" disabled={!item.url}
        onClick={() => void openWebLink(item.url)}>{ago(item.createdAt)}</button>
    </header>
    {item.body.trim() ? <div className="text-[12.5px] [&_.cr-prose]:text-[12.5px]"><Markdown text={item.body} /></div> : null}
  </article>;
}

function FilterMenu({ filter, setFilter, hidden }: { filter: CommentFilter; setFilter: (next: CommentFilter) => void; hidden: number }) {
  const t = usePrText();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away, true);
    return () => document.removeEventListener("pointerdown", away, true);
  }, [open]);
  const option = (key: keyof CommentFilter, label: string) =>
    <label className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-[12.5px] hover:bg-secondary">
      <input type="checkbox" checked={filter[key]} data-testid={`pr-filter-${key}`}
        onChange={(event) => setFilter({ ...filter, [key]: event.target.checked })} />
      {label}
    </label>;
  return <div ref={box} className="relative">
    <button type="button" data-testid="pr-comment-filter" aria-expanded={open} onClick={() => setOpen((value) => !value)}
      className="inline-flex h-6 items-center gap-1 rounded px-1.5 text-[11.5px] text-muted-foreground hover:bg-secondary hover:text-foreground">
      <ListFilter className="h-3 w-3" />{hidden > 0 ? t("hidden", { count: hidden }) : t("filter")}
    </button>
    {open && <div className="absolute right-0 top-full z-20 mt-1 w-52 rounded-lg border border-border bg-popover p-1 shadow-float">
      {option("bots", t("filter_bots"))}
      {option("settled", t("filter_settled"))}
    </div>}
  </div>;
}

function Composer({ run, pending }: { run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const [text, setText] = useState("");
  const send = async () => {
    if (!text.trim()) return;
    if (await run({ action: "NOTE", text })) setText("");
  };
  return <form data-testid="pr-composer" className="mt-2 rounded-lg border border-border bg-background/60 p-2 focus-within:border-muted-foreground"
    onSubmit={(event) => { event.preventDefault(); void send(); }}>
    <textarea aria-label={t("comment_placeholder")} placeholder={t("comment_placeholder")} rows={2} value={text}
      onChange={(event) => setText(event.target.value)} maxLength={65536}
      onKeyDown={(event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); void send(); } }}
      className="block w-full resize-y bg-transparent text-[12.5px] outline-none placeholder:text-muted-foreground" />
    <div className="mt-1 flex justify-end">
      <button type="submit" data-testid="pr-comment-send" disabled={!text.trim() || pending !== null}
        className="inline-flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-[12px] font-medium hover:bg-surface-raised disabled:opacity-50">
        <MessageSquare className="h-3.5 w-3.5" />{pending === "NOTE" ? t("sending") : t("comment")}
      </button>
    </div>
  </form>;
}

function Description({ pr, run, pending }: { pr: Detail; run: RunDecision; pending: string | null }) {
  const t = usePrText();
  const [open, setOpen] = useState(true);
  const [editing, setEditing] = useState<string | null>(null);
  const save = async () => {
    if (editing !== null && await run({ action: "BODY", text: editing })) setEditing(null);
  };
  return <Section testId="pr-description" title={t("description")} open={open} toggle={() => setOpen(!open)}
    extra={pr.viewerCanUpdate && pr.state === "OPEN" && editing === null && <button type="button" aria-label={t("edit_description")}
      data-testid="pr-edit-description" className={ICON_BUTTON} onClick={() => { setOpen(true); setEditing(pr.body ?? ""); }}>
      <Pencil className="h-3.5 w-3.5" />
    </button>}>
    {editing !== null ? <div>
      <textarea aria-label={t("description")} rows={8} value={editing} onChange={(event) => setEditing(event.target.value)} maxLength={65536}
        className="block w-full resize-y rounded-md border border-border bg-background p-2 font-mono text-[12px] outline-none focus:border-muted-foreground" />
      <div className="mt-1.5 flex justify-end gap-2">
        <button type="button" className="h-7 rounded-md px-2.5 text-[12px] hover:bg-secondary" onClick={() => setEditing(null)}>{t("cancel")}</button>
        <button type="button" data-testid="pr-save-description" disabled={pending !== null}
          className="h-7 rounded-md bg-accent px-2.5 text-[12px] font-medium text-accent-foreground hover:bg-accent/90 disabled:opacity-50"
          onClick={() => void save()}>{pending === "BODY" ? t("saving") : t("save")}</button>
      </div>
    </div> : <div className="text-[12.5px] [&_.cr-prose]:text-[12.5px]">
      {pr.body?.trim() ? <Markdown text={pr.body} /> : <p className="italic text-muted-foreground">{t("no_description")}</p>}
    </div>}
  </Section>;
}

/** Who reviews it, its labels, its description, its checks and its conversation. */
export function PullRequestSummary({ pr, checks, run, pending, onEdit }: {
  pr: Detail; checks: PullRequestCheck[]; run: RunDecision; pending: string | null; onEdit: (action: string, value?: string) => void;
}) {
  const t = usePrText();
  const [checksOpen, setChecksOpen] = useState(() => checks.some((check) => check.status === "failure"));
  const [commentsOpen, setCommentsOpen] = useState(true);
  const [{ filter, order }, setView] = useState(storedFilter);
  useEffect(() => {
    try {
      localStorage.setItem(FILTER_KEY, JSON.stringify({ ...filter, order }));
    } catch {
      /* a convenience only */
    }
  }, [filter, order]);
  const manage = pr.state === "OPEN" && (canWrite(pr) || pr.repository.viewerPermission === "TRIAGE");
  const requested = pr.reviewRequests.nodes.map((request) => request.requestedReviewer?.login ?? t("team"));
  const items = conversation(pr);
  const shown = ordered(items.filter((item) => showsItem(item, filter)), order);
  const hidden = items.length - shown.length;
  const total = pr.comments.totalCount + pr.reviewThreads.nodes.reduce((sum, thread) => sum + thread.comments.totalCount, 0)
    + pr.reviews.nodes.filter((review) => review.body.trim() || review.state !== "COMMENTED").length;
  return <div className="px-4 pb-6">
    <div className="py-2">
      <MetaRow icon={<Users />} label={t("reviewers")}
        action={pr.state === "OPEN" && (manage || pr.viewerDidAuthor) && <button type="button" data-testid="pr-add-reviewer"
          aria-label={t("add_reviewer")} className={ICON_BUTTON} onClick={() => onEdit("REVIEWER")}><Plus className="h-3.5 w-3.5" /></button>}>
        {requested.length ? requested.map((login) => <span key={login} className="rounded-full bg-secondary px-2 py-0.5 text-[11.5px]">{login}</span>)
          : <span className="text-muted-foreground">{t("none")}</span>}
        {pr.reviewDecision && <span className={cn("text-[11.5px]", pr.reviewDecision === "APPROVED" ? "text-success"
          : pr.reviewDecision === "CHANGES_REQUESTED" ? "text-destructive" : "text-muted-foreground")}>{t(`decision.${pr.reviewDecision}`)}</span>}
      </MetaRow>
      <MetaRow icon={<Tag />} label={t("labels")}
        action={manage && <button type="button" data-testid="pr-add-label" aria-label={t("add_label")} className={ICON_BUTTON}
          onClick={() => onEdit("ADD_LABEL")}><Plus className="h-3.5 w-3.5" /></button>}>
        {pr.labels.nodes.length ? pr.labels.nodes.map((label) => <span key={label.name} data-testid="pr-label"
          className="inline-flex max-w-full items-center gap-1 rounded-full border px-2 py-0.5 text-[11.5px]"
          style={{ borderColor: `#${label.color}66`, backgroundColor: `#${label.color}22` }}>
          <span className="truncate">{label.name}</span>
          {manage && <button type="button" aria-label={`${t("remove_label")} ${label.name}`} className="text-muted-foreground hover:text-foreground"
            onClick={() => onEdit("REMOVE_LABEL", label.name)}><X className="h-3 w-3" /></button>}
        </span>) : <span className="text-muted-foreground">{t("none")}</span>}
      </MetaRow>
      {!!pr.agents?.length && <MetaRow icon={<Bot />} label={t("agent")}>
        {pr.agents.map((agent) => <button key={agent.thread} type="button" data-testid="pr-agent-thread"
          className="max-w-full truncate text-left text-accent hover:underline" onClick={() => openCodingThread(agent.thread)}>
          {agent.name || agent.title}{agent.model ? ` · ${agent.model}` : ""}
        </button>)}
      </MetaRow>}
    </div>
    <Description pr={pr} run={run} pending={pending} />
    <Section testId="pr-checks" title={<>{t("checks")} <span className="font-normal text-muted-foreground">{checks.length}</span></>}
      open={checksOpen} toggle={() => setChecksOpen(!checksOpen)}>
      <Checks checks={checks} />
    </Section>
    <Section testId="pr-comments" title={t("comments", { count: total })} open={commentsOpen} toggle={() => setCommentsOpen(!commentsOpen)}
      extra={<>
        <FilterMenu filter={filter} hidden={hidden} setFilter={(next) => setView({ filter: next, order })} />
        <button type="button" data-testid="pr-comment-order" onClick={() => setView({ filter, order: order === "newest" ? "oldest" : "newest" })}
          className="inline-flex h-6 items-center gap-1 rounded px-1.5 text-[11.5px] text-muted-foreground hover:bg-secondary hover:text-foreground">
          <ArrowDownUp className="h-3 w-3" />{t(order === "newest" ? "newest_first" : "oldest_first")}
        </button>
      </>}>
      {items.length === 0 ? <p className="px-1 text-[12px] text-muted-foreground">{t("no_comments")}</p>
        : shown.length === 0 ? <p className="px-1 text-[12px] text-muted-foreground">{t("all_hidden", { count: hidden })}</p>
          : <div className="space-y-2">{shown.map((item) => <Comment key={item.key} item={item} />)}</div>}
      {total > items.length && <button type="button" className="mt-2 text-[12px] text-accent hover:underline"
        onClick={() => void openWebLink(urlOf(pr))}>{t("more_on_github")}</button>}
      {pr.state === "OPEN" && <Composer run={run} pending={pending} />}
    </Section>
  </div>;
}
