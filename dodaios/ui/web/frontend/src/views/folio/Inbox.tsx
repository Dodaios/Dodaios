/**
 * A project's page as one calm column: a field for an idea, a row of small
 * buttons to pick a kind of work, and below them the sections of the list.
 *
 * Every section is a quiet label and one bordered container; its rows are
 * separated by hairlines. A row is always the same two things: an icon that
 * carries the state (its shape and its colour together), and a title on one
 * line with one quiet line of facts under it. Nothing stands at its right: no
 * mark, no button, no badge and no box sits inside a row. Everything else is
 * in the row's detail, which a click opens over the list.
 *
 * Feature bets add two sections before the ideas (Bets.tsx): "Bets", the bets
 * that have not ended, and "Refused", the candidates the charter stopped,
 * which stands folded until the person opens it, and then shows six rows
 * before "View all" like every other section.
 */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import {
  ArrowUp,
  BookOpen,
  CircleCheck,
  GitMerge,
  GitPullRequest,
  GitPullRequestArrow,
  GitPullRequestClosed,
  GitPullRequestCreate,
  GitPullRequestCreateArrow,
  GitPullRequestDraft,
  LayoutList,
  Lightbulb,
  LightbulbOff,
  Search,
  Shield,
  ShieldCheck,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type FolioProject, type FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { betRowLook } from "./Bets";
import { StateGlyph, cellMeta, cellState, cellTitle } from "./CellRecord";
import { goalCounted, goalIcon, goalRow, sourceIcon, sourceStarted } from "./Learning";
import { ErrorLine, TextLink, joinFacts, tone } from "./parts";
import { KIND_ICON } from "./visual";
import { capital, timeOf, word, type Inbox, type InboxGroup, type InboxItem, type ProjectPage, type Translate } from "./words";

/** Rows a section shows before the person asks for all of them. */
export const SECTION_HEAD = 6;

// ------------------------------------------------------------------ the idea field

/** The longest title an idea gets from its first line; the backend takes no more. */
const IDEA_TITLE_MAX = 160;

/**
 * The first thing on the page: one field for an idea of the person's own. The
 * first line becomes the proposal's title, the whole text the order for the
 * coding agent. Enter sends, Shift+Enter starts a new line. Beside the send
 * button sits the one other thing the person can ask for here: a look for new
 * work now.
 */
export function IdeaField({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const [text, setText] = useState("");
  const [said, setSaid] = useState<"" | "added" | "scout">("");
  const ideaKey = `idea:${project.key}`;
  const scoutKey = `scout:${project.key}`;
  const error = actions.error(ideaKey) || actions.error(scoutKey);

  const send = async () => {
    const whole = text.trim();
    if (!whole || actions.busy(ideaKey)) return;
    const title = whole.split("\n")[0].trim().slice(0, IDEA_TITLE_MAX);
    const done = await actions.run(ideaKey, () => folioApi.propose(project.key, title, whole));
    if (done) {
      setText("");
      setSaid("added");
    }
  };
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    void send();
  };
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    void send();
  };

  return (
    <div className="flex flex-col gap-2">
      <form
        onSubmit={onSubmit}
        data-testid="folio-idea-form"
        className="flex flex-col rounded-2xl border border-border bg-card transition-colors focus-within:border-border-strong"
      >
        <textarea
          value={text}
          rows={2}
          aria-label={t("folio.idea.label")}
          placeholder={t("folio.idea.placeholder")}
          data-testid="folio-idea-text"
          onChange={(event) => {
            setText(event.target.value);
            setSaid("");
          }}
          onKeyDown={onKey}
          className="w-full resize-none bg-transparent px-4 pt-3.5 text-reading text-foreground outline-none placeholder:text-muted-foreground"
        />
        <div className="flex items-center justify-between gap-2 px-2 pb-2">
          <button
            type="button"
            disabled={actions.busy(scoutKey)}
            data-testid="folio-scout"
            onClick={() => void actions.run(scoutKey, () => folioApi.scout(project.key)).then((done) => setSaid(done ? "scout" : ""))}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-body text-muted-foreground transition-colors hover:text-foreground",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 [&>svg]:h-4 [&>svg]:w-4",
            )}
          >
            <Search aria-hidden="true" />
            {t("folio.scout.button")}
          </button>
          <button
            type="submit"
            disabled={!text.trim() || actions.busy(ideaKey)}
            aria-label={t("folio.idea.send")}
            title={t("folio.idea.send")}
            data-testid="folio-idea-send"
            className={cn(
              "inline-flex h-8 w-8 items-center justify-center rounded-full bg-primary text-primary-foreground transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:bg-secondary disabled:text-muted-foreground [&>svg]:h-4 [&>svg]:w-4",
            )}
          >
            <ArrowUp aria-hidden="true" />
          </button>
        </div>
      </form>
      {error ? (
        <ErrorLine className="px-1">{error}</ErrorLine>
      ) : (
        said && (
          <p role="status" className="px-1 text-meta text-muted-foreground" data-testid={said === "added" ? "folio-idea-added" : "folio-scout-sent"}>
            {t(said === "added" ? "folio.idea.added" : "folio.scout.sent")}
          </p>
        )
      )}
    </div>
  );
}

// ------------------------------------------------------------------ the kinds

/** "All", then the kinds of work that occur in the project: one is on at a time and filters every section. */
export function KindPills({ kinds, kind, onKind }: { kinds: string[]; kind: string; onKind: (kind: string) => void }) {
  const t = useT();
  if (kinds.length === 0) return null;
  return (
    <div role="group" aria-label={t("folio.inbox.kinds")} className="flex flex-wrap gap-2" data-testid="folio-kinds">
      {["", ...kinds].map((name) => {
        const on = name === kind;
        return (
          <button
            key={name || "all"}
            type="button"
            aria-pressed={on}
            data-testid="folio-kind"
            data-kind={name || "all"}
            onClick={() => onKind(name)}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-body font-medium transition-colors [&>svg]:h-4 [&>svg]:w-4",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              on ? "border-accent text-accent" : "border-border text-muted-foreground hover:border-border-strong hover:text-foreground",
            )}
          >
            {name ? (KIND_ICON[name] ?? <LayoutList aria-hidden="true" />) : <LayoutList aria-hidden="true" />}
            {name ? word(t, "kind", name) : t("folio.inbox.all_kinds")}
          </button>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------ a row

interface RowLook {
  /** The state as an icon: its shape and its colour together. */
  icon: ReactNode;
  /** The same state in words, for a screen reader. */
  state: string;
  title: string;
  /** The quiet line's facts, joined by " · ". */
  meta: string;
  /** The row's time, which the line ends with; "" when the row has none. It is never cut off. */
  when: string;
}


/** What a run's pull request says, as the row's icon: every state its own glyph and its own tone. */
function runIcon(t: Translate, run: FolioRun): { icon: ReactNode; state: string } {
  const checks = run.pr?.checks ?? "";
  const said = (key: string) => t(`folio.row.state.${key}`);
  if (run.state === "merged") return { icon: tone(<GitMerge aria-hidden="true" />, "text-[hsl(var(--gh-merged))]"), state: said("merged") };
  if (run.state === "failed") return { icon: tone(<GitPullRequestClosed aria-hidden="true" />, "text-destructive"), state: said("failed") };
  if (run.state === "closed" || run.state === "declined" || run.state === "stopped") {
    return { icon: tone(<GitPullRequestClosed aria-hidden="true" />, "text-muted-foreground"), state: word(t, "outcome", run.state) };
  }
  if (run.state === "building") return { icon: tone(<GitPullRequestCreate aria-hidden="true" />, "text-accent"), state: said("building") };
  if (["failing", "failed", "failure"].includes(checks)) {
    return { icon: tone(<GitPullRequestArrow aria-hidden="true" />, "text-destructive"), state: said("failing") };
  }
  if (checks === "running" || checks === "pending") {
    return { icon: tone(<GitPullRequestCreateArrow aria-hidden="true" />, "text-warning"), state: said("pending") };
  }
  if (run.pr?.draft) return { icon: tone(<GitPullRequestDraft aria-hidden="true" />, "text-muted-foreground"), state: t("folio.pr.draft") };
  return { icon: tone(<GitPullRequest aria-hidden="true" />, "text-success"), state: said("open") };
}

function useRowLook(locale: string, page: ProjectPage) {
  const t = useT();
  /** Every line ends with the row's time, in the words of what happened then. */
  const when = (item: InboxItem, key: "created" | "updated") => {
    const at = timeOf(item);
    return at > 0 ? fill(t(`folio.row.${key}`), { when: relativeTime(at, locale) }) : "";
  };
  /** A run's line: its pull request or branch, its kind of work, its time. */
  const runLine = (item: InboxItem, run: FolioRun) => ({
    meta: joinFacts([
      run.pr ? fill(t("folio.row.pr"), { number: run.pr.number }) : t("folio.inbox.local_branch"),
      word(t, "kind", page.kinds.get(run.proposal) ?? ""),
    ]),
    when: when(item, "updated"),
  });
  return (item: InboxItem): RowLook => {
    switch (item.type) {
      case "research":
        return {
          icon: tone(<Search aria-hidden="true" />, "text-accent"),
          state: t("folio.research.title"),
          title: item.investigation.question,
          meta: t(`folio.research.${item.investigation.state}`),
          when: "",
        };
      case "review":
      case "work":
        return { ...runIcon(t, item.run), title: page.titles.get(item.run.proposal) || item.run.branch, ...runLine(item, item.run) };
      case "proposal": {
        const { proposal } = item;
        const queued = proposal.state === "queued";
        return {
          icon: queued ? tone(<CircleCheck aria-hidden="true" />, "text-success") : tone(<Lightbulb aria-hidden="true" />, "text-warning"),
          state: t(queued ? "folio.row.state.queued" : "folio.row.state.idea"),
          title: proposal.title,
          meta: word(t, "kind", proposal.kind),
          when: when(item, "created"),
        };
      }
      case "past": {
        const { run, proposal } = item;
        if (run) return { ...runIcon(t, run), title: page.titles.get(run.proposal) || run.branch, ...runLine(item, run) };
        return {
          icon: tone(<LightbulbOff aria-hidden="true" />, "text-muted-foreground"),
          state: word(t, "outcome", proposal?.state ?? ""),
          title: proposal?.title ?? "",
          meta: word(t, "kind", proposal?.kind ?? ""),
          when: when(item, "updated"),
        };
      }
      case "goal": {
        const { goal } = item;
        const open = goal.state === "open";
        const state = capital(t(`folio.goals.state.${goal.state}`), locale);
        return {
          icon: goalIcon(goal),
          state,
          title: goalRow(t, goal, locale).title,
          // Facts, not the sentence of its detail: how it ended, how far its window is counted.
          meta: joinFacts([!open && state, goalCounted(t, goal)]),
          when: when(item, open ? "created" : "updated"),
        };
      }
      case "cell":
        return {
          icon: <StateGlyph state={cellState(item.cell)} />,
          state: "",
          title: cellTitle(t, item.cell, item.shared),
          meta: cellMeta(t, item.cell),
          when: when(item, "updated"),
        };
      case "source": {
        const { source } = item;
        const resting = source.rest ? t("folio.record.state.resting") : "";
        return {
          icon: sourceIcon(source),
          state: resting || t("folio.record.sources"),
          title: capital(word(t, "source", source.source), locale),
          meta: joinFacts([resting, sourceStarted(t, source)]),
          when: when(item, "updated"),
        };
      }
      case "check": {
        const { check } = item;
        const archived = check.state === "archived";
        return {
          icon: archived ? tone(<Shield aria-hidden="true" />, "text-muted-foreground") : tone(<ShieldCheck aria-hidden="true" />, "text-success"),
          state: t("folio.row.state.check"),
          title: check.title,
          meta: joinFacts([archived && t("folio.checks.archived"), fill(t("folio.checks.tally"), { passes: check.passes, fails: check.fails })]),
          when: "",
        };
      }
      case "lesson":
        return {
          icon: tone(<BookOpen aria-hidden="true" />, "text-muted-foreground"),
          state: t("folio.row.state.lesson"),
          title: item.lesson.text,
          meta: "",
          when: when(item, "created"),
        };
      case "bet":
      case "charter":
      case "refused":
        return betRowLook(t, item, locale);
    }
  };
}

function Row({ item, look, onOpen }: { item: InboxItem; look: RowLook; onOpen: () => void }) {
  return (
    <li>
      <button
        type="button"
        data-testid="folio-row"
        data-key={item.key}
        data-type={item.type}
        onClick={onOpen}
        className={cn(
          "flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-secondary focus-visible:bg-secondary",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        )}
      >
        <span className="mt-1 flex shrink-0" data-testid="folio-row-icon">
          {look.icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="truncate text-title font-semibold text-foreground-strong" data-testid="folio-row-title">
            {look.state && <span className="sr-only">{look.state}: </span>}
            {look.title}
          </span>
          {(look.meta || look.when) && (
            // The facts give way first: the time the line ends with always stands whole.
            <span className="flex min-w-0 text-meta text-muted-foreground" data-testid="folio-row-meta">
              {look.meta && (
                <span className="min-w-0 truncate" data-testid="folio-row-facts">
                  {look.meta}
                </span>
              )}
              {look.when && (
                <span className="shrink-0 whitespace-pre" data-testid="folio-row-when">
                  {look.meta ? ` · ${look.when}` : look.when}
                </span>
              )}
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

// ------------------------------------------------------------------ the sections

const GROUP_LABEL: Record<InboxGroup, string> = {
  needs: "folio.inbox.needs",
  work: "folio.inbox.work",
  bets: "folio.bets.group",
  refused: "folio.bets.refused.group",
  ideas: "folio.inbox.ideas",
  past: "folio.chronicle.title",
  learned: "folio.inbox.learned",
};

/** The one container of the page: a border, a fill, hairlines between its rows. The charter's lists use it too. */
export const CONTAINER = "overflow-hidden rounded-xl border border-border bg-card";

export function InboxList({
  list,
  page,
  kind,
  locale,
  onOpen,
  focusKey,
}: {
  list: Inbox;
  page: ProjectPage;
  /** The kind of work the list is cut down to; "" for all. */
  kind: string;
  locale: string;
  onOpen: (item: InboxItem) => void;
  /** The row the person came back from: it takes the focus again. */
  focusKey?: string | null;
}) {
  const t = useT();
  const look = useRowLook(locale, page);
  // The sections the person asked to see whole, and the folded ones they opened.
  const [whole, setWhole] = useState<ReadonlySet<InboxGroup>>(new Set());
  const [unfolded, setUnfolded] = useState<ReadonlySet<InboxGroup>>(new Set());
  const ref = useRef<HTMLElement>(null);
  const { project } = page;
  // Nothing at all in the project yet: say when the first proposals come.
  const fresh = !kind && list.all.length === 0;

  useEffect(() => {
    if (!focusKey) return;
    const rows = ref.current?.querySelectorAll<HTMLElement>("[data-testid='folio-row']") ?? [];
    [...rows].find((row) => row.dataset.key === focusKey)?.focus();
  }, [focusKey]);

  const flip = (set: typeof setWhole, id: InboxGroup) =>
    set((before) => {
      const next = new Set(before);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  return (
    <nav ref={ref} aria-label={fill(t("folio.inbox.label"), { project: project.name })} className="flex flex-col gap-7" data-testid="folio-inbox">
      {list.groups.map((group) => {
        // "Needs you" always stands, so the person sees at once that nothing waits.
        if (group.items.length === 0 && (group.id !== "needs" || kind)) return null;
        // A row the person came back from is in view again, wherever it stood.
        const behind = (from: number) => group.items.slice(from).some((item) => item.key === focusKey);
        // "Refused" stands folded: its rows show only once the person opens it.
        const foldable = group.id === "refused";
        const shown = !foldable || unfolded.has(group.id) || behind(0);
        const open = whole.has(group.id) || behind(SECTION_HEAD);
        const items = !shown ? [] : open ? group.items : group.items.slice(0, SECTION_HEAD);
        return (
          <section key={group.id} aria-labelledby={`folio-group-${group.id}`} className="flex flex-col gap-2.5" data-testid={`folio-group-${group.id}`}>
            <div className="flex items-baseline justify-between gap-3 px-1">
              <h3 id={`folio-group-${group.id}`} className="text-body font-medium text-muted-foreground">
                {t(GROUP_LABEL[group.id])}
              </h3>
              <span className="flex items-baseline gap-4">
                {shown && group.items.length > SECTION_HEAD && (
                  <TextLink aria-expanded={open} onClick={() => flip(setWhole, group.id)} data-testid="folio-view-all" data-group={group.id}>
                    {t(open ? "folio.inbox.view_fewer" : "folio.inbox.view_all")}
                  </TextLink>
                )}
                {foldable && (
                  <TextLink aria-expanded={shown} onClick={() => flip(setUnfolded, group.id)} data-testid="folio-unfold" data-group={group.id}>
                    {t(shown ? "folio.bets.refused.hide" : "folio.bets.refused.show")}
                  </TextLink>
                )}
              </span>
            </div>
            {group.items.length === 0 ? (
              <p className={cn(CONTAINER, "px-4 py-3.5 text-body text-muted-foreground")} data-testid={fresh ? "folio-proposals-empty" : "folio-needs-empty"}>
                {fresh ? t(project.blocked ? "folio.proposals.empty_blocked" : "folio.proposals.empty") : t("folio.inbox.needs_empty")}
              </p>
            ) : (
              items.length > 0 && (
                <ul className={cn(CONTAINER, "divide-y divide-border")}>
                  {items.map((item) => (
                    <Row key={item.key} item={item} look={look(item)} onOpen={() => onOpen(item)} />
                  ))}
                </ul>
              )
            )}
          </section>
        );
      })}
      {kind && list.all.length === 0 && (
        <p className="px-1 text-body text-muted-foreground" data-testid="folio-kind-empty">
          {t("folio.inbox.kind_empty")}
        </p>
      )}
    </nav>
  );
}
